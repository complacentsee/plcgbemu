import unittest

from examples.chrono import build
from plcgb import decode as d
from plcgb.compiler import compile_rom
from plcgb.ir import Branch, Expr, Store, mem
from plcgb.logix import dispatch
from plcgb.model import Machine
from plcgb.optimize import simplify
from plcgb.probe import cartridge, pulse
from tools.block_cost import compare


class CompareGroupTests(unittest.TestCase):
    def test_early_matches_and_last_flags(self):
        # CALL compare, then PUSH AF to make N/H visible at return.
        for last in ("c8", "c9"):
            code = "cd 5d 01 f5 c1 f0 44 fe 90 30 fa 18 fe "
            rom = cartridge(
                bytes.fromhex(code + "fe 00 c8 fe 11 c8 fe ff c8 fe 80 " + last + " 00 c9")
            )
            ref, opt = Machine(rom), Machine(rom)
            ref.code = compile_rom(rom, combine=False, optimize=False)
            self.assertEqual(len(ref.code) - len(opt.code), 3)
            for a in range(256):
                for m in (ref, opt):
                    m.state.update(GbPC=0x100, GbA=a, GbB=0, GbCarry=1)
                    m.frame()
                self.assertEqual(ref.state, opt.state)
                self.assertEqual(opt.state["GbSP"], 0xFFFE)
                self.assertLessEqual(opt.blocks, ref.blocks)

    def test_shared_entry_and_group_limit(self):
        # The conditional jump enters the second pair directly.
        rom = cartridge(bytes.fromhex("ca 56 01 " + "fe 08 c8 " * 14 + "fe 02 c9"))
        blocks = d.discover(rom)
        self.assertIn(0x156, blocks)
        self.assertEqual(len(blocks[0x153]), 2)
        self.assertEqual(len(blocks[0x156]), d.MAX_BLOCK)
        self.assertLessEqual(max(map(len, blocks.values())), d.MAX_BLOCK)

    def test_group_stops_at_switchable_window(self):
        rom = bytearray(build())
        rom[0x100:0x103] = bytes.fromhex("c3 fd 3f")
        rom[0x3FFD:0x4000] = bytes.fromhex("fe 00 c8")
        for bank in (1, 2, 3):
            start = bank * d.BANK
            rom[start : start + 3] = bytes([0xFE, bank, 0xC9])
        blocks = d.discover(rom)
        self.assertEqual(len(blocks[0x3FFD]), 2)
        for key in (0x4000, 0x8000, 0xC000):
            self.assertIn(key, blocks)

    def test_stack_underflow_still_faults(self):
        m = Machine(cartridge(bytes.fromhex("fe 01 c8 fe 02 c9")))
        with self.assertRaisesRegex(RuntimeError, "fault 4"):
            m.frame()


class LocalTests(unittest.TestCase):
    def test_aliases_and_conditional_writes(self):
        actions = [
            Store("saved", "src"),
            Store("copy", "saved"),
            Branch(Expr("=", "choice", 1), [Store("src", 9)], []),
            Store("out", "copy"),
            Store("saved", 0),
            Store("other", "src"),
            Store("src", 7),
        ]
        for choice in (0, 1):
            state = {"src": 3, "choice": choice}
            for act in simplify(actions):
                act.run(state)
            self.assertEqual(
                (state["out"], state["other"], state["src"]), (3, 9 if choice else 3, 7)
            )

    def test_ordered_memory_and_live_reads(self):
        actions = [Store("a", mem(0)), Store(mem(0), 1), Store("b", mem(0)), Store(mem(0), 2)]
        state = {"GbMem": bytearray([5])}
        optimized = simplify(actions)
        self.assertEqual(len(optimized), 4)
        for act in optimized:
            act.run(state)
        self.assertEqual((state["a"], state["b"], state["GbMem"][0]), (5, 1, 2))

    def test_guards_and_display_writes(self):
        def emit(code):
            return "\n".join(dispatch(compile_rom(cartridge(bytes.fromhex(code + " 18 fe")))))

        known = emit("21 00 80 36 33")
        self.assertNotIn("GbFault := 2;", known)
        self.assertIn("GbMem[32768] := 51;", known)
        self.assertIn("GbVideo[GbCursor]", known)
        self.assertIn("GbFault := 2;", emit("36 33"))
        self.assertIn("GbFault := 2;", emit("21 00 ff 36 33"))
        self.assertNotIn("GbVideo[GbCursor]", emit("c5"))
        self.assertNotIn("GbVideo[GbCursor]", emit("21 00 e0 36 33"))

    def test_replay(self):
        for rom in (pulse(), build()):
            stats = compare(rom, bytes(range(256)))
            self.assertLess(
                stats["optimized"]["memory_fault_paths"], stats["reference"]["memory_fault_paths"]
            )
