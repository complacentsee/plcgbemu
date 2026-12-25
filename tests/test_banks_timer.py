import unittest
from xml.etree import ElementTree as ET

from examples.chrono import build
from plcgb import decode, timer
from plcgb.compiler import bus, lower
from plcgb.logix import project
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from tools.compat import screen
from tools.flag_cost import compare


class FlagTests(unittest.TestCase):
    def test_count_executed_flag_writes(self):
        for rom in [pulse(), build()]:
            counts = compare(rom, "RULD")["update_writes"]
            self.assertLess(counts["default"], counts["eager"])
        self.assertEqual(compare(pulse(), "RULD")["update_writes"]["default"], 0)

    def test_half_carry_and_subtraction(self):
        state = Machine(pulse()).state
        for op, registers, nh in (
            (0x3C, {"GbA": 15}, 32),
            (0x3D, {"GbA": 0}, 96),
            (0x3D, {"GbA": 15}, 64),
            (0x29, {"GbH": 8, "GbL": 1}, 32),
            (0x2F, {}, 96),
            (0x37, {}, 0),
            (0xCB47, {}, 32),
        ):
            state.update(registers)
            for act in lower(decode.Instruction(0x150, op, 0, 1)):
                act.run(state)
            self.assertEqual(state["GbNH"], nh)

    def test_flag_liveness_across_calls(self):
        # ADD sets H, CALL and RET preserve it, DAA consumes it. PUSH AF
        # exports the resulting flags to BC with the unused bits cleared.
        rom = cartridge(bytes.fromhex("3e 09 c6 09 cd 62 01 27 f5 c1 f0 44 fe 90 30 fa 18 fe c9"))
        for eager in (False, True):
            m = Machine(rom, eager_flags=eager)
            m.frame()
            self.assertEqual((m.state["GbB"], m.state["GbC"]), (0x18, 0))


class BankTests(unittest.TestCase):
    def test_mbc1_execution_and_timer(self):
        rom = build()
        report = screen(rom, "RULD")
        self.assertEqual(report["unvisited"], [])
        self.assertEqual(report["rom_banks"], 4)
        self.assertTrue(report["timer"])
        m = Machine(rom)
        eager = Machine(rom, eager_flags=True)
        for n in range(301):
            m.frame(n % 16)
            eager.frame(n % 16)
            self.assertEqual(m.mem, eager.mem)
            self.assertEqual(m.state["GbSP"], 0xFFFE)
            self.assertEqual(m.mem[0xC003], (max(n - 1, 0) * 4) & 255)
            self.assertEqual(m.mem[0xC004], (n // 10 % 10) * 16 + n % 10)
            if n:
                bank = ((n - 1) % 4) or 1
                self.assertEqual(m.mem[0xC005:0xC008], bytes((bank, bank * 11, bank * 23)))

    def test_restart_from_switchable_bank(self):
        # Select bank 3, jump to $4000 and call the fixed $18 vector.
        # RET must land at logical $4001 in the same bank.
        image = bytearray(65536)
        image[:32768] = cartridge(bytes.fromhex("3e 03 ea 00 20 c3 00 40"))
        image[0x147:0x149] = bytes((1, 1))
        image[0x18:0x1A] = bytes.fromhex("04 c9")
        for bank in range(1, 4):
            start = bank * 0x4000
            code = bytes([0xDF, 0x0E, bank]) + bytes.fromhex("f0 44 fe 90 30 fa 18 f8")
            image[start : start + len(code)] = code
        m = Machine(image)
        m.frame()
        self.assertEqual((m.state["GbB"], m.state["GbC"]), (1, 3))
        self.assertEqual(m.mem[0xFFFC:0xFFFE], bytes.fromhex("01 40"))

    def test_header_bank_and_vector_guards(self):
        for pos, val in ((0x147, 0), (0x148, 2), (0x149, 1), (0xC000, 0xD3)):
            rom = bytearray(build())
            rom[pos] = val
            with self.assertRaises(decode.Unsupported):
                Machine(rom)
        with self.assertRaises(decode.Unsupported):
            Machine(build()[:32768])
        with self.assertRaises(decode.Unsupported):
            Machine(cartridge(bytes.fromhex("3e 07 e0 07 18 fe")))

    def test_bank_boundary_and_timer_vector(self):
        rom = bytearray(build())
        rom[0x100:0x103] = bytes.fromhex("c3 ff 3f")
        rom[0x3FFF] = 0x3E
        with self.assertRaisesRegex(decode.Unsupported, "bank boundary"):
            Machine(rom)
        rom = bytearray(build())
        rom[0x50] = 0x76
        with self.assertRaisesRegex(decode.Unsupported, "outside interrupt vectors"):
            Machine(rom)

    def test_indirect_bank_selection_and_rom_dma(self):
        m = Machine(build())
        s = m.state
        for bank in (0, 1, 2, 3, 4):
            s.update(GbA=bank, GbTmp=0x3FFF)
            for action in bus("GbTmp", "GbA", banked=True):
                action.run(s)
            if bank == 4:
                self.assertEqual(s["GbFault"], 8)
                break
            self.assertEqual(s["GbFault"], 0)
            s["GbA"] = 0x40
            for action in bus(0xFF46, "GbA", banked=True):
                action.run(s)
            start = (bank or 1) * 0x4000
            self.assertEqual(m.mem[0xFE00:0xFEA0], s["GbRom"][start : start + 160])
        s.update(GbA=1, GbPC=0x4000, GbFault=0)
        for action in bus(0x2000, "GbA", banked=True):
            action.run(s)
        self.assertEqual(s["GbFault"], 8)

    def test_controller_image_contract(self):
        doc = ET.fromstring(project(build()))
        rom = doc.find('Controller/Tags/Tag[@Name="GbRom"]')
        self.assertEqual((rom.get("Dimensions"), rom.get("ExternalAccess")), ("65536", "Read Only"))
        self.assertEqual(
            [e.get("Name") for e in doc.findall('.//Tag[@ExternalAccess="Read/Write"]')],
            ["GbCommand"],
        )


class TimerTests(unittest.TestCase):
    def test_periods_and_fractional_ticks(self):
        for tac, period in enumerate((1024, 16, 64, 256), 4):
            m = Machine(pulse())
            s = m.state
            for action in timer.write(0xFF07, tac):
                action.run(s)
            self.assertEqual(s["GbPeriod"], period)
            s["GbRemain"] = period * 3 - 1
            for action in timer.advance():
                action.run(s)
            self.assertEqual((s["GbPC"], m.mem[0xFF05], s["GbPhase"]), (0x40, 2, period - 1))
            s["GbRemain"] = 2
            for action in timer.advance():
                action.run(s)
            self.assertEqual((m.mem[0xFF05], s["GbPhase"]), (3, 1))

    def test_overflow_tie_and_disabled_timer(self):
        m = Machine(pulse())
        s = m.state
        m.mem[0xFF05:0xFF07] = bytes([254, 123])
        s.update(GbRemain=32, GbPeriod=16)
        for want in [(0x40, 1, 0), (0x50, 0, timer.FRAME)]:
            for action in timer.advance():
                action.run(s)
            self.assertEqual((s["GbPC"], s["GbPending"], s["GbRemain"]), want)
            self.assertEqual(m.mem[0xFF05], 123)
        for action in timer.write(0xFF04, 0):
            action.run(s)
        self.assertEqual(s["GbFault"], 9)
        for action in timer.write(0xFF07, 0) + timer.advance():
            action.run(s)
        self.assertEqual((s["GbPC"], s["GbRemain"]), (0x40, 0))
