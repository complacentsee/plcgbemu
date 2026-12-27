"""Check translated blocks against individual SM83 instructions."""

import unittest
from collections import Counter
from xml.etree import ElementTree as ET

from plcgb import aot, runtime
from plcgb.compiler import SCALARS
from plcgb.logix import project, record_video
from plcgb.model import Machine
from plcgb.probe import cartridge
from plcgb.target import DEFAULT, Schedule, Target
from tests.test_runtime import flag_demo
from tools.runtime_cost import measure


class SpecializationTests(unittest.TestCase):
    def equivalent(self, program, expected_size, **registers):
        rom = cartridge(bytes.fromhex(program))
        block = aot.translate(rom, 0x150, 12)
        self.assertEqual(block.size, expected_size)
        direct, interpreted = (Machine(rom, runtime=True) for _ in range(2))
        for machine in (direct, interpreted):
            machine.state.update(GbPC=0x150, **registers)
        for i in range(block.size):
            self.assertEqual(interpreted.state["GbFault"], 0)
            pc = interpreted.state["GbPC"]
            for action in runtime.step():
                action.run(interpreted.state)
        for action in block.actions:
            action.run(direct.state)
        if direct.state["GbWrite"]:
            for action in runtime.write_bus():
                action.run(direct.state)
        for name in set(SCALARS + ["GbPhase", "GbTicks"]) - {"GbTmp", "GbAddr"}:
            self.assertEqual(direct.state[name], interpreted.state[name], name)
        self.assertEqual(direct.mem, interpreted.mem)
        self.assertEqual(direct.state["GbFaultPC"], pc)
        return direct

    def test_shared_port_observes_timer_edge_and_preserves_plain_reads(self):
        # The two TIMA reads straddle the first 4096 Hz edge. The third
        # read has no special behavior and must keep the incoming bus byte.
        rom = cartridge(bytes.fromhex("f0 05 47 f0 05 4f f0 42 76"))
        machine = Machine(rom, runtime=True)
        machine.state.update(GbTicks=1008, GbPC=0x150)
        machine.mem[0xFF05] = 255
        machine.mem[0xFF07] = 4
        machine.mem[0xFF42] = 77
        block = aot.translate(rom, 0x150, 12)
        for action in block.actions:
            action.run(machine.state)
        self.assertEqual(tuple(machine.state["Gb" + r] for r in "BCA"), (255, 0, 77))
        self.assertEqual(machine.state["GbTimer"], 1)
        self.assertEqual(machine.mem[0xFF05], 0)
        self.assertEqual(machine.mem[0xFF0F] & 4, 4)

    def test_divider_read_offsets_within_one_section(self):
        # Read just before and just after the 256-clock edge.
        m = self.equivalent("f0 04 47 f0 04 76", 4, GbTicks=240)
        self.assertEqual((m.state["GbB"], m.state["GbA"]), (0, 1))
        for op, clocks in [("f2", 8), ("f0 04", 12), ("fa 04 ff", 16), ("7e", 8)]:
            for diff in (-4, 0):
                m = self.equivalent(
                    "00 " + op + " 76",
                    3,
                    GbC=4,
                    GbH=255,
                    GbL=4,
                    GbTicks=256 - clocks - 4 + diff,
                )
                self.assertEqual(m.state["GbA"], int(diff == 0))
        self.equivalent("cb 46 cb 06", 2, GbH=255, GbL=4, GbTicks=244)
        self.equivalent("3e ab e0 04", 2, GbTicks=12345, GbPhase=54321)
        self.equivalent("f0 04 76", 2, GbTicks=65528)

    def test_conditional_clock_costs(self):
        for op, no, yes in [
            ("20 02", 8, 12),
            ("c2 50 01", 12, 16),
            ("c4 50 01", 12, 24),
            ("c0", 8, 20),
        ]:
            for nz, clocks in enumerate((no, yes)):
                m = self.equivalent(op, 1, GbNZ=nz, GbSP=0xFF90)
                self.assertEqual(m.state["GbTicks"], clocks)

    def test_side_effects_and_terminators(self):
        # LDH to high RAM can stay inline. Joypad I/O must commit before the next read.
        m = self.equivalent("3e 55 e0 80 f0 80 e0 00 f0 00", 4)
        self.assertEqual(m.mem[0xFF80], 0x55)
        self.assertEqual(m.mem[0xFF00], 0x10)
        self.equivalent("21 00 c0 cb c6 00", 2)
        self.equivalent("21 ff 02 e9 00", 2)
        self.equivalent("3e 06 cd 70 01 00", 2)
        self.equivalent("3e 06 cd 70 01 00", 2, GbSP=0xC000)
        self.equivalent("3e 04 e0 07 00", 2)
        self.equivalent("3e 01 e0 46 00", 2)
        self.equivalent("f0 92 a7 28 fb 00", 3)
        self.equivalent("f0 44 3c cb 37 76 00", 4)
        self.equivalent("3e 01 d3", 1)

    def test_translation_is_independent_of_observed_flags(self):
        for a in (0, 3, 255):
            with self.subTest(a=a):
                self.equivalent("fe 03 28 02 00", 2, GbA=a)

    def test_eligibility_and_limits(self):
        rom = flag_demo()
        with self.assertRaises(ValueError):
            project(rom, hot_blocks=1)
        for n in (-1, 385):
            with self.assertRaises(ValueError):
                aot.profile(rom, DEFAULT.schedule, b"", n)
        self.assertLessEqual(len(aot.profile(rom, DEFAULT.schedule, b"\0", 2)), 2)
        self.assertEqual(aot.translate(rom, 32768, 12).size, 0)
        self.assertEqual(aot.translate(rom[:-1] + b"\x21", 32767, 12).size, 0)

    def test_single_instruction_specialization(self):
        rom = cartridge(bytes.fromhex("cd 55 01 76 00 c9"))
        blocks = aot.profile(rom, DEFAULT.schedule, b"", 384)
        self.assertEqual(blocks[0x150].size, 1)
        self.assertEqual(blocks[0x155].size, 1)
        self.equivalent("cd 55 01", 1)
        self.equivalent("cd 55 01", 1, GbSP=0xC000)
        self.equivalent("c9", 1, GbSP=0xFFFE)

    def test_fixed_memory_and_ordered_display_writes(self):
        program = "3e 05 ea 00 80 3c ea 00 80 fa 00 80 ea 00 fe 76"
        m = self.equivalent(program, 7)
        self.assertEqual((m.mem[0x8000], m.mem[0xFE00]), (6, 6))
        rom = cartridge(bytes.fromhex(program))
        block = aot.translate(rom, 0x150, 12)
        lines = "\n".join(line for a in block.actions for line in a.st("", record_video))
        self.assertEqual(lines.count("GbVideo[GbCursor] := (32768 * 256)"), 2)
        self.assertIn("GbVideo[GbCursor] := (65024 * 256)", lines)
        self.assertNotIn("GbData", lines)
        self.assertEqual(lines.count("GbFaultPC :="), 1)
        self.equivalent("fa 50 01 76", 2)
        # IE writes end the section to check the timer IRQ mask.
        self.equivalent("3e 01 ea ff ff fa ff ff 76", 2)
        self.equivalent("fa ff ff 76", 2)
        self.equivalent("3e 01 ea fe ff fa fe ff 76", 4)
        self.equivalent("3e 01 ea 00 e0 76", 2)
        self.equivalent("3e 04 ea 07 ff 76", 2)
        self.equivalent("fa 00 a0 fa a0 fe 76", 3)
        self.equivalent("fa 44 ff fa 41 ff 76", 3)

    def test_flag_consumers_and_overwrites(self):
        # PUSH AF and DAA must see half-carry before a subsequent flag change.
        self.equivalent("3e 0f c6 01 f5", 3)
        self.equivalent("3e 09 c6 01 27 2f 76", 5)
        self.equivalent("3c af 76", 3, GbA=15)
        rom = cartridge(bytes.fromhex("3c af 76"))
        block = aot.translate(rom, 0x150, 12)
        lines = [line for action in block.actions for line in action.st("")]
        self.assertEqual([line for line in lines if "GbNH :=" in line], ["GbNH := 0;"])

    def test_coverage_excludes_training_and_respects_scan_capacity(self):
        rom = flag_demo()
        with self.assertRaises(ValueError):
            measure(rom, "..", 2, 384)
        default = measure(rom, "....", 2, 384)
        small = measure(rom, "....", 2, 384, Schedule(1, 128))
        for result in (default, small):
            self.assertEqual(result["updates"], 2)
            self.assertEqual(result["translated_steps"] + result["interpreted_steps"], 40)
        # Interrupt entry stays interpreted. Short scans also force partial blocks.
        self.assertEqual(default["interpreted_steps"], 2)
        self.assertGreater(small["interpreted_steps"], default["interpreted_steps"])
        # Training preserves the entry that starts on the next scan.
        self.assertEqual(small["coverage_percent"], 85.0)
        # The guarded IE write adds a separate section during startup.
        self.assertEqual(small["trace_entries"], 10)
        self.assertEqual(default["chained_sections"], 6)
        self.assertEqual(small["chained_sections"], 4)

    def test_scan_boundary_and_fallback(self):
        rom = flag_demo()
        target = Target("1756-L61", "20.01", 12, Schedule(1, 128))
        blocks = aot.profile(rom, target.schedule, b"\0", 16)
        lengths = {b.size for b in blocks.values()}
        self.assertGreater(len(lengths), 1)
        root = ET.fromstring(project(rom, target, runtime=True, hot_blocks=16, buttons=b"\0"))
        code = "\n".join(x.text for x in root.findall('.//Routine[@Name="ExecuteBlock"]//Line'))
        self.assertIn("IF GbHalted = 0 THEN", code)
        for size in lengths:
            if size > 1:
                self.assertIn(f"IF GbBatch <= {runtime.BATCH - size} THEN", code)
        self.assertNotIn(f"IF GbBatch <= {runtime.BATCH - 1} THEN", code)
        self.assertIn("GbBatch := GbBatch + GbSpan;", code)
        self.assertIn("CASE GbPC OF", code)
        self.assertIn("CASE GbOp OF", code)
        self.assertEqual(root.find('.//Tag[@Name="GbSpan"]').get("ExternalAccess"), "None")
        self.assertEqual(
            [tag.get("Name") for tag in root.findall('.//Tag[@ExternalAccess="Read/Write"]')],
            ["GbCommand"],
        )

    def test_pair_run_wrap_and_divider(self):
        for op, pair, initial, result in [
            ("03", "BC", 65534, 1),
            ("1b", "DE", 2, 65535),
            ("23", "HL", 254, 257),
        ]:
            registers = {"Gb" + pair[0]: initial >> 8, "Gb" + pair[1]: initial & 255}
            m = self.equivalent(
                (op + " ") * 3 + "f0 04 76", 5, GbTicks=220, **registers
            )
            self.assertEqual(
                [m.state["Gb" + r] for r in pair], [result >> 8, result & 255]
            )
            self.assertEqual(m.state["GbA"], 1)
        block = aot.translate(cartridge(bytes.fromhex("13 13 13 13")), 0x150, 3)
        self.assertEqual(block.size, 3)
        lines = [line for action in block.actions for line in action.st("")]
        self.assertEqual(sum("GbTmp :=" in line for line in lines), 1)
        self.assertIn("GbPC := 339;", lines)

    def test_trace_guards_and_span(self):
        # JR NZ skips a HALT to INC B. A stack failure leaves PC pointing
        # at the next instruction, so checking the PC alone is insufficient.
        for program, target, cases in [
            ("20 01 76 04 76", 0x153, [({"GbNZ": 1}, 3), ({"GbNZ": 0}, 1)]),
            ("e5 04 76", 0x151, [({"GbSP": 0xD000}, 3), ({"GbSP": 0xC000}, 1)]),
        ]:
            rom = cartridge(bytes.fromhex(program))
            blocks = {pc: aot.translate(rom, pc, 12) for pc in (0x150, target)}
            aot.link(blocks, {0x150: 9, target: 9}, Counter({(0x150, target): 9}), 8)
            heads = dict(aot.traces(blocks, 8))
            self.assertEqual(list(heads), [0x150])
            for regs, expected in cases:
                for batch in (5, 6):
                    m = Machine(rom, runtime=True)
                    m.state.update(GbPC=0x150, GbBatch=batch, GbSpan=1, **regs)
                    for action in heads[0x150].actions:
                        action.run(m.state)
                    span = expected if batch == 5 else 1
                    self.assertEqual(m.state["GbSpan"], span)
                    self.assertEqual(m.state["GbB"], int(span == 3))
                    self.assertEqual(
                        m.state["GbFaultPC"], target + 1 if span == 3 else 0x150
                    )
                    self.assertEqual(
                        m.state["GbFault"], 4 if regs.get("GbSP") == 0xC000 else 0
                    )

    def test_link_limits(self):
        for op, incoming, capacity in [
            ("12", 10, 8),
            ("76", 10, 8),
            ("00", 12, 8),
            ("00", 10, 1),
        ]:
            rom = cartridge(bytes.fromhex(op + " 76"))
            blocks = {pc: aot.translate(rom, pc, 1) for pc in (0x150, 0x151)}
            aot.link(
                blocks,
                {0x150: 10, 0x151: incoming},
                Counter({(0x150, 0x151): 10}),
                capacity,
            )
            self.assertIsNone(blocks[0x150].successor)

    def test_profile_breaks_cycles(self):
        # A conditional jump followed by a second jump on each loop.
        rom = cartridge(bytes.fromhex("06 08 05 20 01 76 18 fa"))
        blocks = aot.profile(rom, DEFAULT.schedule, b"", 16)
        self.assertTrue(any(b.successor is not None for b in blocks.values()))
        heads = dict(aot.traces(blocks, 128))
        visited = set()
        for pc in heads:
            while pc is not None:
                self.assertNotIn(pc, visited)
                visited.add(pc)
                pc = blocks[pc].successor
        self.assertEqual(visited, set(blocks))

    def test_chained_execution_matches_interpreter_across_scans(self):
        rom = flag_demo()
        for schedule in (DEFAULT.schedule, Schedule(1, 128)):
            for rom_aot in (False, True):
                with self.subTest(schedule=schedule, rom_aot=rom_aot):
                    self.check_chained_execution(rom, schedule, rom_aot)

    def check_chained_execution(self, rom, schedule, rom_aot):
        blocks = aot.profile(rom, schedule, bytes(3), 16, rom_aot=rom_aot)
        capacity = schedule.blocks_per_scan * runtime.BATCH
        heads = dict(aot.traces(blocks, capacity, rom_aot=rom_aot))
        direct = Machine(rom, schedule, runtime=True, rom_aot=rom_aot)
        reference = Machine(rom, schedule, runtime=True)
        state = direct.state
        for key in (0, 1, 8, 2, 0):
            reference.frame(key)
            state.update(GbKeys=key, GbYield=0)
            count = 0
            while not state["GbYield"]:
                used = count % capacity
                block = heads.get(state["GbPC"])
                if block and not state["GbHalted"] and used + block.size <= capacity:
                    state.update(GbSpan=0, GbBatch=used, GbWrite=0)
                    for action in block.actions:
                        action.run(state)
                    if state["GbWrite"]:
                        for action in runtime.write_bus():
                            action.run(state)
                    self.assertGreaterEqual(state["GbSpan"], block.size)
                    self.assertLessEqual(used + state["GbSpan"], capacity)
                    count += state["GbSpan"]
                else:
                    for action in direct.actions:
                        action.run(state)
                    count += 1
                self.assertEqual(state["GbFault"], 0)
                self.assertLessEqual(count, reference.blocks * runtime.BATCH)
            self.assertEqual((count + capacity - 1) // capacity, reference.scans)
            self.assertEqual(direct.mem, reference.mem)
            for name in set(SCALARS + ["GbTicks", "GbPhase"]) - {"GbTmp", "GbAddr"}:
                self.assertEqual(state[name], reference.state[name], name)
