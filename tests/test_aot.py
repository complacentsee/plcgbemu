"""Check translated blocks against individual SM83 instructions."""

import unittest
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
        self.equivalent("3e 01 ea ff ff fa ff ff 76", 4)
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
        self.assertEqual(small["coverage_percent"], 80.0)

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
