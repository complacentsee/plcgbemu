"""Check translated blocks against individual SM83 instructions."""

import unittest
from xml.etree import ElementTree as ET

from plcgb import aot, runtime
from plcgb.compiler import SCALARS
from plcgb.logix import project
from plcgb.model import Machine
from plcgb.probe import cartridge
from plcgb.target import DEFAULT, Schedule, Target
from tests.test_runtime import flag_demo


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
        for name in set(SCALARS + ["GbPhase"]) - {"GbTmp", "GbAddr"}:
            self.assertEqual(direct.state[name], interpreted.state[name], name)
        self.assertEqual(direct.mem, interpreted.mem)
        if direct.state["GbFault"]:
            self.assertEqual(direct.state["GbFaultPC"], pc)
        return direct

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
        for n in (-1, 257):
            with self.assertRaises(ValueError):
                aot.profile(rom, DEFAULT.schedule, b"", n)
        self.assertLessEqual(len(aot.profile(rom, DEFAULT.schedule, b"\0", 2)), 2)
        self.assertEqual(aot.translate(rom, 32768, 12).size, 0)
        self.assertEqual(aot.translate(rom[:-1] + b"\x21", 32767, 12).size, 0)

    def test_scan_boundary_and_fallback(self):
        rom = flag_demo()
        target = Target("1756-L61", "20.01", 12, Schedule(1, 128))
        blocks = aot.profile(rom, target.schedule, b"\0", 16)
        limit = runtime.BATCH - max(b.size for b in blocks.values())
        root = ET.fromstring(project(rom, target, runtime=True, hot_blocks=16, buttons=b"\0"))
        code = "\n".join(x.text for x in root.findall('.//Routine[@Name="ExecuteBlock"]//Line'))
        self.assertIn(f"(GbHalted = 0) AND (GbBatch <= {limit})", code)
        self.assertIn("GbBatch := GbBatch + GbSpan;", code)
        self.assertIn("CASE GbPC OF", code)
        self.assertIn("CASE GbOp OF", code)
        self.assertEqual(root.find('.//Tag[@Name="GbSpan"]').get("ExternalAccess"), "None")
        self.assertEqual(
            [tag.get("Name") for tag in root.findall('.//Tag[@ExternalAccess="Read/Write"]')],
            ["GbCommand"],
        )
