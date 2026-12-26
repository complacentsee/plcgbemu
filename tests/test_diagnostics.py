import unittest
from unittest.mock import patch

from plcgb import aot, logix
from plcgb.model import Machine
from plcgb.probe import cartridge
from tools import mooneye


class DiagnosticTests(unittest.TestCase):
    def test_results_require_breakpoint_and_signature(self):
        for aot_mode in (False, True):
            for value, expected in [
                (mooneye.PASS, "pass"),
                (mooneye.FAIL, "fail"),
                ((0,) * 6, "fault 1"),
            ]:
                loads = bytes(x for pair in zip((6, 14, 22, 30, 38, 46), value) for x in pair)
                for marker in (b"", b"\x40"):
                    rom = cartridge(b"\x40" + loads + marker + b"\xd3")
                    for clocked in (False, True):
                        result, _ = mooneye.run(rom, rom_aot=aot_mode, clocked=clocked)
                        self.assertEqual(result, expected if marker else "fault 1")
        with patch.object(mooneye, "LIMIT", 32):
            self.assertEqual(mooneye.run(cartridge(b"\x18\xfe")), ("timeout", 32))
        self.assertEqual(mooneye.run(bytes(65536)), ("unsupported", 0))

    def test_hardware_filter_and_pins(self):
        for name in ("div_timing.gb", "foo-GS.gb", "boot_regs-dmgABC.gb", "boot_div-dmgABCmgb.gb"):
            self.assertTrue(mooneye.selected(name))
        for name in ("boot_div-dmg0.gb", "boot_div-S.gb", "boot_regs-mgb.gb"):
            self.assertFalse(mooneye.selected(name))
        with self.assertRaises(ValueError):
            list(mooneye.cartridges(b"not pinned"))
        with self.assertRaises(ValueError):
            mooneye.acid2(bytes(32768))

    def test_dmg_entry_flags(self):
        for checksum, flags in ((0, 0x80), (1, 0xB0), (255, 0xB0)):
            rom = bytearray(cartridge(bytes.fromhex("f5 76")))
            rom[0x14D] = checksum
            m = Machine(rom, runtime=True)
            m.frame()
            self.assertEqual(m.mem[0xFFFC], flags)
            init = list(logix.reset_lines(checksum=checksum))
            self.assertIn(f"GbNH := {flags & 32};", init)
            self.assertIn(f"GbCarry := {(flags >> 4) & 1};", init)

    def test_store_sp_writes_both_bytes_in_order(self):
        for address in (0x8000, 0x9FFE, 0xC123, 0xDFFE, 0xFE9E, 0xFF80, 0xFFFD):
            rom = cartridge(b"\x08" + address.to_bytes(2, "little") + b"\x76")
            for mode in (False, True):
                m = Machine(rom, runtime=True, rom_aot=mode)
                m.state.update(GbSP=0xDABC, GbPC=0x150)
                m.frame()
                self.assertEqual(m.mem[address : address + 2], b"\xbc\xda")
                self.assertEqual(m.state["GbTicks"], 24)
                self.assertEqual(m.state["GbSP"], 0xDABC)
        block = aot.translate(cartridge(bytes.fromhex("08 00 80 76")), 0x150, 4)
        code = "\n".join(
            line for action in block.actions for line in action.st("", logix.record_video)
        )
        self.assertLess(
            code.index("GbVideo[GbCursor] := (32768"), code.index("GbVideo[GbCursor] := (32769")
        )

    def test_store_sp_checks_both_addresses_before_writing(self):
        for address in (0x7FFF, 0x9FFF, 0xDFFF, 0xFE9F, 0xFF7F, 0xFFFE, 0xFFFF):
            rom = cartridge(b"\x08" + address.to_bytes(2, "little"))
            for mode in (False, True):
                m = Machine(rom, runtime=True, rom_aot=mode)
                before = m.mem.copy()
                with self.assertRaisesRegex(RuntimeError, "fault 2"):
                    m.frame()
                self.assertEqual(m.mem, before)
