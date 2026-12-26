"""Four-bank MBC1 checks with synthetic instructions and no cartridge dependency."""

import unittest
from xml.etree import ElementTree as ET

from plcgb import cycle, decode, logix
from plcgb.model import Machine


def cartridge(code=""):
    rom = bytearray(65536)
    rom[0x147:0x14A] = bytes((1, 1, 0))
    data = bytes.fromhex(code)
    rom[256 : 256 + len(data)] = data
    return rom


def machines(rom):
    for linked in (False, True):
        yield Machine(rom, runtime=True, clocked=True, rom_aot=linked, skip_idle=True)


class ClockedBankTests(unittest.TestCase):
    def test_switch_inside_window_and_return_to_fixed_bank(self):
        # CALL $4000. Bank 1 selects bank 3, which immediately supplies
        # the next instruction. Read the chosen bank through HL and RET.
        rom = cartridge("cd 00 40 76")
        rom[0x4000:0x4006] = bytes.fromhex("3e 03 ea ff 3f d3")
        rom[0xC005:0xC00A] = bytes.fromhex("21 00 41 7e c9")
        rom[0xC100] = 91
        for m in machines(rom):
            m.frame()
            self.assertEqual(m.state["GbOffset"], 32768)
            self.assertEqual(m.state["GbPC"], 0x104)
            self.assertEqual(m.state["GbA"], 91)
            self.assertEqual(m.mem[0xFFFC:0xFFFE], bytes((3, 1)))

    def test_fetch_across_both_window_edges(self):
        for pc in (0x3FFE, 0x3FFF, 0x7FFE, 0x7FFF):
            rom = cartridge()
            ram = {}
            for i, byte in enumerate(bytes.fromhex("01 34 12 76")):
                address = pc + i
                if address >= 0x8000:
                    ram[address] = byte
                else:
                    rom[address + (16384 if address >= 0x4000 else 0)] = byte
            for m in machines(rom):
                m.state.update(GbOffset=16384, GbPC=pc)
                for address, byte in ram.items():
                    m.mem[address] = byte
                m.frame()
                self.assertEqual((m.state["GbB"], m.state["GbC"]), (18, 52))
                self.assertEqual(m.state["GbPC"], pc + 4)

    def test_bank_aliases_and_no_external_ram(self):
        m = next(machines(cartridge()))
        for value, bank in ((3, 3), (0, 1), (4, 0), (32, 1), (0xFE, 2)):
            for addr, data in ((0x2000, value), (0x4000, 3), (0x6000, 1), (1, 10), (0xA000, 42)):
                m.state.update(GbWrite=addr, GbData=data)
                for action in cycle.write_bus(banked=True):
                    action.run(m.state)
            self.assertEqual(m.state["GbOffset"], (bank - 1) * 16384)
            self.assertEqual(m.mem[0xA000], 0)
            self.assertEqual(m.state["GbRam"], 0)

    def test_dma_and_stack_reads_use_selected_bank(self):
        rom = cartridge("31 00 40 c1 3e 40 e0 46 76")
        rom[0x8000:0x80A0] = bytes(range(160))
        for m in machines(rom):
            m.state["GbOffset"] = 16384
            m.frame()
            self.assertEqual((m.state["GbB"], m.state["GbC"]), (1, 0))
            self.assertEqual(m.mem[0xFE00:0xFEA0], bytes(range(160)))

    def test_clocked_project_uses_physical_rom_and_resets_bank(self):
        rom = cartridge("76")
        with self.assertRaises(decode.Unsupported):
            Machine(rom, runtime=True)
        root = ET.fromstring(logix.project(rom, runtime=True, clocked=True, rom_aot=True))
        tags = {x.get("Name"): x for x in root.iter("Tag")}
        self.assertEqual(tags["GbRom"].get("Dimensions"), "65536")
        self.assertEqual(tags["GbEntry"].get("Dimensions"), "32768")
        st = "\n".join(x.text or "" for x in root.iter("Line"))
        self.assertIn("GbOffset := 0;", st)
        self.assertIn("COP(GbRom[GbInit],GbMem[GbInit]", st)
        self.assertIn("GbDispatch := (GbDispatch + GbOffset);", st)
        for address in (0x147, 0x148, 0x149, 0x143):
            bad = rom.copy()
            bad[address] = 0xC0
            with self.assertRaises(decode.Unsupported):
                Machine(bad, runtime=True, clocked=True)
