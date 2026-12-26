"""Exercise the guards on profiled traces with the ROM table fallback."""

import unittest
from collections import Counter

from plcgb import aot, romcode, runtime
from plcgb.ir import Branch, CopyOam, Expr, Store, mem
from plcgb.logix import record_video
from plcgb.model import Machine
from plcgb.probe import cartridge
from plcgb.target import Schedule
from tools.runtime_cost import measure


class TraceTests(unittest.TestCase):
    def test_large_profile_is_rom_only(self):
        # Each JR +0 ends a distinct section. A single visit cannot link
        # two of them, so the selected entries can be counted directly.
        rom = cartridge(b"\x18\x00" * 600 + b"\x76")
        schedule = Schedule()
        for budget in (384, 385, 576):
            blocks = aot.profile(rom, schedule, b"", budget, rom_aot=True)
            self.assertEqual(len(blocks), budget)
            self.assertTrue(all(b.direct_hits == 1 for b in blocks.values()))
        with self.assertRaisesRegex(ValueError, "1–576"):
            aot.profile(rom, schedule, b"", 577, rom_aot=True)
        with self.assertRaisesRegex(ValueError, "1–384"):
            aot.profile(rom, schedule, b"", 385)

    def test_large_dispatch_orders_only_within_each_leaf(self):
        blocks = {pc: aot.Block(1, [], direct_hits=pc) for pc in range(576)}
        lines = aot.dispatch(blocks, "", record_video, 128, rom_aot=True)
        leaves = []
        for line in lines:
            token = line.strip()
            if token == "CASE GbPC OF":
                leaves.append([])
            elif token.endswith(":"):
                leaves[-1].append(int(token[:-1]))
        self.assertEqual(max(map(len, leaves)), 5)
        for leaf in leaves:
            self.assertEqual(leaf, sorted(leaf, reverse=True))
        # A PC may only move within its range of the comparison tree.
        self.assertEqual([pc for leaf in leaves for pc in sorted(leaf)], list(blocks))

    def test_scan_tail(self):
        # The entry JP consumes one of eight slots. Seven INC instructions
        # fit, and the remainder can start at the next scan boundary.
        rom = cartridge(bytes([0x04] * 10 + [0x76]))
        blocks = aot.profile(rom, Schedule(1), b"", 16, rom_aot=True)
        self.assertEqual(blocks[0x150].size, 7)
        self.assertEqual(blocks[0x157].size, 4)
        self.assertIsNone(blocks[0x150].successor)
        self.assertNotIn(0x150, aot.profile(rom, Schedule(1), b"", 16))

    def test_write_then_read_alias(self):
        # LD (DE),A followed by LD A,(HL). A missed guard must leave the
        # original write for the shared bus, including video and I/O handling.
        rom = cartridge(bytes.fromhex("12 7e 76"))
        blocks = {pc: aot.translate(rom, pc, 12) for pc in (0x150, 0x151)}
        blocks[0x150].successor = 0x151
        head = dict(aot.traces(blocks, 8))[0x150]
        for address in (
            0,
            0x8000,
            0xBFFF,
            0xC000,
            0xDFFF,
            0xE000,
            0xFDFF,
            0xFE00,
            0xFEA0,
            0xFF04,
            0xFF80,
            0xFFFF,
        ):
            for batch in (5, 6):
                with self.subTest(address=address, batch=batch):
                    m = Machine(rom, runtime=True)
                    alias = address & 0xDFFF
                    s = m.state
                    s.update(
                        GbPC=0x150,
                        GbA=123,
                        GbD=address >> 8,
                        GbE=address & 255,
                        GbH=alias >> 8,
                        GbL=alias & 255,
                        GbBatch=batch,
                        GbSpan=1,
                    )
                    original = m.mem.copy()
                    for action in head.actions:
                        action.run(s)
                    if batch == 5 and 0xC000 <= address < 0xFE00:
                        original[alias] = 123
                        self.assertEqual(
                            (s["GbSpan"], s["GbWrite"], s["GbA"]), (3, 0, 123)
                        )
                        self.assertEqual(s["GbTicks"], 20)
                    else:
                        self.assertEqual(
                            (s["GbSpan"], s["GbWrite"], s["GbData"]), (1, address, 123)
                        )
                        self.assertEqual(s["GbTicks"], 8)
                    self.assertEqual(original, m.mem)

    def test_write_link_profile(self):
        # Repeat the same write ten times with different target regions.
        for page in (0x80, 0xC0, 0xE0, 0xFE):
            rom = cartridge(
                bytes([0x11, 0, page, 0x06, 10, 0x18, 0, 0x12, 0x05, 0x20, 0xFC, 0x76])
            )
            blocks = aot.profile(rom, Schedule(), b"", 16, rom_aot=True)
            self.assertEqual(blocks[0x157].successor == 0x158, page in (0xC0, 0xE0))
        self.assertEqual(list(record_video("", aot.WORK_ADDRESS)), [])
        self.assertTrue(list(record_video("", runtime.WRITE)))

    def test_secondary_entry_runs_one_section(self):
        # Alternate two short sections. On some iterations the second starts
        # a new scan, so entering it through the first guard is impossible.
        code = (
            [0x06, 180] + [0x18, 0] * 7 + [0x0C, 0x18, 0, 0x0C, 0x05, 0x20, 0xF9, 0x76]
        )
        rom = cartridge(bytes(code))
        blocks = aot.profile(rom, Schedule(3), b"", 32, rom_aot=True)
        sides = {pc for pc, b in blocks.items() if b.side_entry}
        self.assertEqual(sides, {0x163})
        self.assertLess(blocks[0x163].direct_hits, blocks[0x160].direct_hits)
        self.assertLessEqual(len(sides), len(blocks) // 8)
        heads = dict(aot.traces(blocks, 24, rom_aot=True))
        self.assertIn(0x163, heads)
        for pc, span, c in [(0x160, 5, 2), (0x163, 3, 1)]:
            s = Machine(rom, runtime=True).state
            s.update(GbPC=pc, GbB=42, GbC=0, GbSpan=0, GbBatch=0)
            for op in heads[pc].actions:
                op.run(s)
            self.assertEqual((s["GbSpan"], s["GbC"], s["GbB"]), (span, c, 41))
            self.assertEqual((s["GbPC"], s["GbFaultPC"]), (0x160, 0x165))

        # Repeat the loop in a VBlank handler. One held-out update enters
        # the secondary section directly 14 times and via the link 150 times.
        setup = bytes.fromhex("31 ff cf 3e 01 ea ff ff fb 76 18 fd")
        handler = bytes(code[:-1]) + b"\xd9"
        rom = cartridge(setup + handler, vblank=0x150 + len(setup))
        result = measure(rom, "..", 1, 32, Schedule(3), rom_aot=True)
        self.assertEqual(result["side_entries"], 1)
        self.assertEqual(result["side_dispatches"], 14)
        self.assertEqual(result["chained_sections"], 150)
        self.assertEqual(result["translated_steps"], 912)

    def test_direct_entry_does_not_copy_the_rest_of_the_chain(self):
        rom = cartridge(bytes.fromhex("04 04 04 04 76"))
        blocks = {
            0x150: aot.translate(rom, 0x150, 1),
            0x151: aot.translate(rom, 0x151, 2),
            0x153: aot.translate(rom, 0x153, 1),
        }
        blocks[0x150].successor = 0x151
        blocks[0x151].successor = 0x153
        blocks[0x151].side_entry = True
        heads = dict(aot.traces(blocks, 8, rom_aot=True))
        self.assertEqual(set(heads), {0x150, 0x151})
        for pc, count in ((0x150, 4), (0x151, 2)):
            state = Machine(rom, runtime=True).state
            state.update(GbPC=pc, GbBatch=0, GbSpan=0, GbB=0)
            for op in heads[pc].actions:
                op.run(state)
            self.assertEqual(state["GbB"], count)
            self.assertEqual(state["GbSpan"], count)
            self.assertEqual(state["GbPC"], pc + count)

    def test_exit_respects_dependencies(self):
        # A comparison may depend on a register changed before the link,
        # a mutable byte, or a flag needed to decide whether to link.
        for source, change, guard in (
            ("GbA", Store("GbA", 0), "GbBatch"),
            (mem(0xC000), Store(mem(0xC000), 0), "GbBatch"),
            ("GbA", Store("GbH", 0), "GbCarry"),
        ):
            flag = Branch(
                Expr("=", source, 1), [Store("GbCarry", 1)], [Store("GbCarry", 0)]
            )
            test = Expr("AND", Expr("<", "GbBatch", 7), Expr("=", guard, 1))
            link = Branch(test, [Store("GbCarry", 0)], [])
            self.assertEqual(
                aot.defer_exits([flag, change, link]), [flag, change, link]
            )

    def test_defer_register_expression_with_shared_inputs(self):
        # A CP writes NZ, then reads it to determine carry. The register
        # copy also reads A. It can stay before the guard while the flags
        # move together, in order, to the exit.
        diff = Store("GbNZ", Expr("-", "GbA", 3))
        carry = Branch(
            Expr("<", "GbNZ", 0), [Store("GbCarry", 1)], [Store("GbCarry", 0)]
        )
        copy = Store("GbB", "GbA")
        test = Expr("<", "GbBatch", 7)
        more = [Store("GbCarry", 0), Store("GbNZ", 1)]
        original = [diff, carry, copy, Branch(test, more, [])]
        optimized = aot.defer_exits(original)
        self.assertEqual(optimized, [copy, Branch(test, more, [diff, carry])])
        for batch in (6, 7):
            for value in range(256):
                state = {"GbBatch": batch, "GbA": value}
                ref = state.copy()
                for op in original:
                    op.run(ref)
                for op in optimized:
                    op.run(state)
                self.assertEqual(state, ref)

    def test_defer_register_barriers(self):
        test = Expr("<", "GbBatch", 7)
        link = Branch(test, [Store("GbNZ", 1)], [])
        save = Store("GbNZ", "GbA")
        for first, middle in (
            (save, Store(mem("GbNZ"), 0)),
            (save, Store("GbA", 2)),
            (save, Branch(test, [Store("GbA", 2)], [])),
            (save, Store("GbNZ", mem(0xC000))),
            (Store("GbNZ", "GbTmp"), CopyOam("GbA")),
            (Store("GbNZ", mem(0xC000)), Store("GbB", 3)),
        ):
            actions = [first, middle, link]
            optimized = aot.defer_exits(actions)
            self.assertEqual(optimized[0], first)
            self.assertNotIn(first, optimized[-1].no)

    def test_deferred_flags_and_exit_state(self):
        # CP 3, CP 5. The second compare overwrites the flags unless
        # the scan is full. The first comparison must survive a guard miss.
        rom = cartridge(bytes.fromhex("fe 03 fe 05 76"))
        blocks = {pc: aot.translate(rom, pc, 1) for pc in (0x150, 0x152)}
        blocks[0x150].successor = 0x152
        optimized = dict(aot.traces(blocks, 8, rom_aot=True))[0x150]
        self.assertIsInstance(optimized.actions[-1], Branch)
        miss = optimized.actions[-1].no
        for tag in ("GbSpan", "GbFaultPC", "GbPC", "GbCarry"):
            self.assertTrue(aot.writes(miss, tag), tag)
        for batch in (6, 7):
            for a in range(256):
                state = dict(
                    Machine(rom, runtime=True).state,
                    GbPC=0x150,
                    GbA=a,
                    GbSpan=0,
                    GbBatch=batch,
                )
                ref = state.copy()
                for op in optimized.actions:
                    op.run(state)
                for _ in range(8 - batch):
                    for op in runtime.step():
                        op.run(ref)
                for tag in ("GbPC", "GbNZ", "GbNH", "GbCarry", "GbTicks"):
                    self.assertEqual(state[tag], ref[tag], (a, batch, tag))
                self.assertEqual(state["GbSpan"], 8 - batch)
                self.assertEqual(state["GbFaultPC"], ref["GbPC"] - 2)

    def test_maximum_chain_and_case_size(self):
        blocks = {pc: aot.Block(1, []) for pc in range(11)}
        edges = Counter({(pc, pc + 1): 5 for pc in range(10)})
        aot.link(blocks, {pc: 5 for pc in blocks}, edges, 128, rom_aot=True)
        self.assertEqual(set(dict(aot.traces(blocks, 128))), {0, 8})
        rom = cartridge(bytes(range(256)))
        image = romcode.compile_image(rom)

        def leaf_keys(actions):
            for action in actions:
                if isinstance(action, Branch):
                    yield from leaf_keys(action.yes)
                    yield from leaf_keys(action.no)
                elif isinstance(action, runtime.Case) and action.key == runtime.SEL:
                    self.assertLessEqual(len(action.arms), 4)
                    yield from action.arms

        self.assertGreater(len(image.bodies), 4)
        self.assertCountEqual(leaf_keys(image.step()), image.bodies.keys())
