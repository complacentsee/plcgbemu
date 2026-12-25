import unittest

from examples.orbit import build
from plcgb.compiler import bus
from plcgb.decode import DMA_STUB, Unsupported
from plcgb.model import Machine
from plcgb.probe import cartridge
from tools.compat import screen


def interrupt_rom(before="3e 01 ea ff ff fb", handler="d9"):
    main = bytes.fromhex(before + " 76 04 18 fc")  # resume with INC B, loop back to HALT
    return cartridge(main + bytes.fromhex(handler), vblank=0x150 + len(main))


class InterruptTests(unittest.TestCase):
    def test_halt_is_a_boundary_and_reti_restores_stack(self):
        m = Machine(interrupt_rom("3e 01 ea ff ff fb 0c", "14 d9"))
        m.frame()
        pc = m.state["GbPC"]
        self.assertEqual(m.mem[pc], 0x76)
        for n in range(1, 5):
            m.frame()
            s = m.state
            self.assertEqual((s["GbB"], s["GbC"], s["GbD"]), (n, 20, n))
            self.assertEqual((s["GbPC"], s["GbSP"], s["GbIME"], s["GbHalted"]), (pc, 65534, 1, 1))
            self.assertEqual(m.mem[0xFFFC:0xFFFE], (pc + 1).to_bytes(2, "little"))

    def test_inline_vector_and_incompatible_boundaries(self):
        rom = bytearray(interrupt_rom())
        rom[0x40:0x43] = bytes.fromhex("1c d9 00")
        m = Machine(rom)
        m.frame()
        m.frame()
        self.assertEqual(m.state["GbE"], 217)
        with self.assertRaisesRegex(Unsupported, "mix HALT"):
            Machine(interrupt_rom("f0 44 fe 90 30 fa 3e 01 ea ff ff fb"))
        with self.assertRaisesRegex(Unsupported, "require a reachable HALT"):
            Machine(cartridge(bytes.fromhex("fb 18 fe")))

    def test_interrupt_failures(self):
        for setup, fault in (
            ("fb", 6),
            ("3e 01 ea ff ff fb f3", 6),
            ("3e 05 ea ff ff fb", 6),
            ("3e 01 e0 0f ea ff ff fb", 6),
            ("af e0 40 3e 01 ea ff ff fb", 3),
        ):
            with self.subTest(setup=setup), self.assertRaisesRegex(RuntimeError, f"fault {fault}"):
                Machine(interrupt_rom(setup)).frame()
        m = Machine(interrupt_rom("31 80 ff 3e 01 ea ff ff fb"))
        m.frame()
        with self.assertRaisesRegex(RuntimeError, "fault 4"):
            m.frame()
        with self.assertRaises(Unsupported):
            Machine(interrupt_rom("f0 0f"))
        with self.assertRaisesRegex(RuntimeError, "fault 6"):
            m = Machine(interrupt_rom(handler="c9"))
            m.frame()
            m.frame()

    def test_echo_both_directions_and_limits(self):
        m = Machine(
            interrupt_rom("3e 32 ea ff fd fa ff dd 47 21 00 e0 36 64 fa 00 c0 4f 3e 01 ea ff ff fb")
        )
        m.frame()
        self.assertEqual((m.state["GbB"], m.state["GbC"]), (50, 100))
        self.assertEqual((m.mem[0xDDFF], m.mem[0xC000]), (50, 100))
        m.mem[0xDDFF] = 7
        m.state["GbAddr"] = 0xFDFF
        for action in bus("GbAddr"):
            action.run(m.state)
        self.assertEqual(m.state["GbA"], 7)
        with self.assertRaises(Unsupported):
            bus(0xFEA0)

    def test_dma_source_pages_and_bounds(self):
        m = Machine(interrupt_rom())
        for page in (0, 0x7F, 0x80, 0x9F, 0xA0, 0xBF, 0xC0, 0xDF, 0xE0, 0xFF):
            with self.subTest(page=page):
                start = page << 8
                m.mem[start : start + 160] = bytes(range(160))
                m.mem[0xFDFF:0xFEA1] = bytes([191]) * 162
                m.state.update(GbA=page, GbFault=0)
                for action in bus(0xFF46, "GbA"):
                    action.run(m.state)
                valid = page < 0xA0 or 0xC0 <= page < 0xE0
                self.assertEqual(m.state["GbFault"], 0 if valid else 7)
                expected = bytes(range(160)) if valid else bytes([191]) * 160
                self.assertEqual(m.mem[0xFDFF:0xFEA1], b"\xbf" + expected + b"\xbf")

    def test_hram_calls_verify_bytes_at_execution(self):
        m = Machine(interrupt_rom(handler="3e c1 cd a0 ff d9"))
        m.frame()
        m.mem[0xFFA0:0xFFA8] = DMA_STUB
        m.mem[0xC19F] = 51
        m.frame()
        self.assertEqual(m.mem[0xFE9F], 51)
        self.assertEqual((m.state["GbA"], m.state["GbNZ"], m.state["GbCarry"]), (0, 1, 1))
        m.mem[0xFFA3] ^= 1
        with self.assertRaisesRegex(RuntimeError, "fault 7"):
            m.frame()

    def test_orbit(self):
        rom = build()
        self.assertEqual(screen(rom, "RULD")["unvisited"], [])
        m = Machine(rom)
        m.frame()
        for key, coords in [(1, (84, 85)), (4, (83, 85)), (2, (83, 84)), (8, (84, 84))]:
            m.frame(key)
            self.assertEqual(m.scans, 1)
            self.assertEqual(m.mem[0xFE00:0xFE02], bytes(coords))
            self.assertEqual(m.mem[0xFE00:0xFEA0], m.mem[0xC100:0xC1A0])
