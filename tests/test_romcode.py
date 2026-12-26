"""Whole-cartridge translation. Use synthetic programs with no training inputs."""

import unittest
from xml.etree import ElementTree as ET

from plcgb import romcode, runtime
from plcgb.compiler import SCALARS
from plcgb.logix import project
from plcgb.model import Machine
from plcgb.probe import cartridge
from tests.test_runtime import flag_demo
from tools.runtime_cost import measure


class RomCodeTests(unittest.TestCase):
    def compare(self, direct, reference):
        for key in set(SCALARS + ["GbPhase", "GbTicks"]) - {"GbTmp", "GbAddr"}:
            self.assertEqual(direct[key], reference[key], key)
        self.assertEqual(direct["GbMem"], reference["GbMem"])

    def test_every_opcode_and_prefix(self):
        # Alternate odd and even entries in the packed table.
        rom = bytearray(cartridge(bytes(1)))
        sites = []
        for index in range(512):
            pc = 0x200 + index * 5
            sites.append(pc)
            if index < 256:
                rom[pc : pc + 3] = bytes((index, 0x92, 0xFF))
            else:
                rom[pc : pc + 2] = bytes((0xCB, index - 256))
        rom[-1] = 0x21
        image = romcode.compile_image(rom)
        step = image.step()
        m = Machine(rom, runtime=True)
        for pc in [*sites, 0x7FFF]:
            for nz in range(2):
                with self.subTest(pc=pc, nz=nz):
                    ref = dict(
                        m.state,
                        GbPC=pc,
                        GbH=0xC0,
                        GbL=3,
                        GbCarry=nz,
                        GbNZ=nz,
                        GbTicks=246,
                        GbSP=0xFF94,
                    )
                    ref["GbMem"][0xC003] = 0xA5
                    direct = dict(ref, **image.tables(), GbMem=m.mem.copy())
                    for action in runtime.step():
                        action.run(ref)
                    for action in step:
                        action.run(direct)
                    self.compare(direct, ref)

    def test_computed_entry_and_constant_rom_data(self):
        # JP HL enters the operand of an otherwise valid LD BC,d16.
        rom = cartridge(bytes.fromhex("21 56 01 e9 00 01 fa 50 01 76"))
        image = romcode.compile_image(rom)
        s = Machine(rom, runtime=True).state
        s.update(image.tables(), GbPC=0x150)
        # The prelinked path can execute even without an opcode fetch.
        s["GbMem"][:32768] = bytes(32768)
        for _ in range(4):
            for action in image.step():
                action.run(s)
        self.assertEqual(
            (s["GbPC"], s["GbA"], s["GbYield"], s["GbFault"]), (0x15A, 0x21, 1, 0)
        )

    def test_relative_target_and_wait(self):
        rom = bytearray(flag_demo())
        rom[:2] = bytes.fromhex("18 fd")
        rom[-2:] = bytes.fromhex("18 00")
        image = romcode.compile_image(rom)
        m = Machine(rom, runtime=True)
        m.state.update(image.tables())
        for pc, dest in [(0, 0xFFFF), (0x7FFE, 0x8000)]:
            m.state["GbPC"] = pc
            for action in image.step():
                action.run(m.state)
            self.assertEqual(m.state["GbPC"], dest)

    def test_updates_and_interrupts(self):
        rom = flag_demo()
        compiled = Machine(rom, runtime=True, rom_aot=True)
        reference = Machine(rom, runtime=True)
        for key in (0, 8, 17, 0):
            reference.frame(key)
            compiled.frame(key)
            self.compare(compiled.state, reference.state)
            self.assertEqual(compiled.blocks, reference.blocks)
            self.assertEqual(compiled.scans, reference.scans)

    def test_cold_and_profiled_counts(self):
        for budget in (0, 16):
            result = measure(flag_demo(), "....", 2, budget, rom_aot=True)
            self.assertEqual(result["service_steps"], 2)
            self.assertEqual(result["interpreted_steps"], 0)
            self.assertEqual(result["profiled_steps"] + result["table_steps"], 38)
            self.assertEqual(result["profiled_steps"] > 0, bool(budget))

    def test_per_update_excludes_training_and_reconciles_counts(self):
        for rom_aot, budget in ((False, 16), (True, 0), (True, 16)):
            args = flag_demo(), "RULD", 2, budget
            report = measure(*args, rom_aot=rom_aot, per_update=True)
            rows = report.pop("per_update")
            self.assertEqual(measure(*args, rom_aot=rom_aot), report)
            self.assertEqual([r["update"] for r in rows], [3, 4])
            for key in rows[0].keys() - {"update", "scans"}:
                self.assertEqual(sum(r[key] for r in rows), report[key], key)
            for row in rows:
                self.assertEqual(row["scans"], 1)
                self.assertEqual("table_steps" in row, rom_aot)
                if rom_aot:
                    self.assertEqual(row["service_steps"], 1)

    def test_project_tables_and_dispatch(self):
        rom = flag_demo()
        with self.assertRaises(ValueError):
            project(rom, rom_aot=True)
        image = romcode.compile_image(rom)
        for budget in (0, 24):
            doc = ET.fromstring(
                project(rom, runtime=True, rom_aot=True, hot_blocks=budget)
            )
            self.assertIsNone(doc.find('.//Tag[@Name="GbRom"]'))
            memory = doc.find('.//Tag[@Name="GbMem"]')
            self.assertEqual(memory.get("ExternalAccess"), "Read Only")
            self.assertEqual(
                bytes(int(e.get("Value")) for e in memory.iter("Element")),
                rom + bytes(32768),
            )
            reset = [line.text for line in doc.findall('.//Routine[@Name="BeginRun"]//Line')]
            self.assertIn("GbInit := 32768;", reset)
            for name, expected in image.tables().items():
                tag = doc.find(f'.//Tag[@Name="{name}"]')
                self.assertEqual(tag.get("ExternalAccess"), "None")
                self.assertEqual(
                    [int(e.get("Value")) for e in tag.iter("Element")], expected
                )
            code = "\n".join(
                line.text
                for line in doc.findall('.//Routine[@Name="ExecuteBlock"]//Line')
            )
            self.assertIn("GbEntry[", code)
            self.assertIn("GbPlan[", code)
            self.assertNotIn("GbOp :=", code)
            self.assertNotIn("CASE GbOp OF", code)
            self.assertEqual("GbSpan :=" in code, bool(budget))
