import unittest

from plcgb import decode as d
from plcgb.compiler import compile_rom, lower
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse


class DecodeTests(unittest.TestCase):
    def test_reachable_only(self):
        # Jump over a byte outside our opcode profile. The -2 JR targets itself.
        program = cartridge(bytes.fromhex("18 01 10 18 fe"))
        blocks = d.discover(program)
        self.assertEqual(list(blocks), [0x100, 0x150, 0x153])
        self.assertEqual(blocks[0x153][-1].arg, 0x153)

    def test_restart_vectors(self):
        # Each RST calls a different one-byte INC followed by RET. The
        # program stores B after return, then yields at the polling loop.
        for n in range(8):
            vector = n * 8
            rom = bytearray(
                cartridge(
                    bytes([0xC7 + vector])
                    + bytes.fromhex("78 ea 00 c0 f0 44 fe 90 30 fa 18 f8")
                )
            )
            rom[vector : vector + 2] = bytes.fromhex("04 c9")
            with self.subTest(vector=vector):
                m = Machine(rom)
                m.frame()
                self.assertIn(vector, m.visited)
                self.assertEqual(m.mem[0xC000], 1)
                self.assertEqual(m.mem[0xFFFC:0xFFFE], bytes.fromhex("51 01"))
                self.assertEqual(m.state["GbSP"], 0xFFFE)

    def test_restart_guards(self):
        rom = bytearray(cartridge(bytes.fromhex("31 80 ff ff 18 fe")))
        rom[0x38] = 0xC9
        with self.assertRaisesRegex(RuntimeError, "fault 4"):
            Machine(rom).frame()
        rom[0x38:0x41] = bytes(7) + bytes.fromhex("3e 01")
        with self.assertRaisesRegex(d.Unsupported, "crosses a restart vector"):
            d.discover(rom)

    def test_reject_bad_code(self):
        for code in (
            "c3 51 01",
            "c3 00 80",
            "31 00 c0",  # stack outside HRAM
            "76",
            "fa 44 ff fe 90 da 51 01",
            "ea 00 40",
            "fa 44 ff",
            "fa 04 ff",
            "c3 ff 7f",
        ):
            with self.subTest(code=code), self.assertRaises(d.Unsupported):
                compile_rom(cartridge(bytes.fromhex(code)))

    def test_reject_cartridge_types(self):
        for offset in (0x143, 0x147, 0x148, 0x149):
            image = bytearray(pulse())
            image[offset] = 0xC0 if offset == 0x143 else 1
            with self.assertRaises(d.Unsupported):
                Machine(image)
        with self.assertRaises(d.Unsupported):
            Machine(pulse()[:-1])

    def test_wide_blocks_are_split(self):
        image = cartridge(bytes(100) + bytes.fromhex("18 fe"))
        blocks = d.discover(image)
        self.assertLessEqual(max(map(len, blocks.values())), d.MAX_BLOCK)
        self.assertEqual(sum(map(len, blocks.values())), 102)

    def test_translation_covers_decoder(self):
        for op in d.SIZE:
            arg = 0xC100 if op in (0xEA, 0xFA) else 0
            if op == 0x31:
                arg = 0xFFFE
            if op == 0xCB:
                arg = 0x37
            with self.subTest(op=op):
                encoded = bytes([op]) + arg.to_bytes(d.SIZE[op] - 1, "little")
                lower(d.decode(cartridge(encoded), 0x150))


class CoreTests(unittest.TestCase):
    def execute(self, code, **values):
        s = Machine(pulse()).state
        s.update(values)
        rom = cartridge(bytes.fromhex(code))
        for action in lower(d.decode(rom, 0x150)):
            action.run(s)
        return s

    def test_live_flags_and_wrapping(self):
        for a in (0, 1, 127, 128, 254, 255):
            for b in (0, 1, 128, 255):
                for carry in (0, 1):
                    s = self.execute("8c", GbA=a, GbH=b, GbCarry=carry)
                    result = a + b + carry
                    self.assertEqual(s["GbA"], result % 256)
                    self.assertEqual(s["GbNZ"] == 0, result % 256 == 0)
                    self.assertEqual(s["GbCarry"], int(result >= 256))
                s = self.execute("b8", GbA=a, GbB=b)
                self.assertEqual((s["GbA"], s["GbNZ"] == 0, s["GbCarry"]), (a, a == b, a < b))
                s = self.execute("95", GbA=a, GbL=b)
                self.assertEqual((s["GbA"], s["GbCarry"]), ((a - b) % 256, a < b))

    def test_shift_and_swap(self):
        for x in range(256):
            s = self.execute("cb 3f", GbA=x)
            self.assertEqual((s["GbA"], s["GbCarry"]), (x >> 1, x & 1))
            s = self.execute("cb 37", GbA=x)
            self.assertEqual(s["GbA"], (x >> 4) | ((x & 15) << 4))

    def test_pairs_and_carry(self):
        s = self.execute("29", GbH=0xFF, GbL=255, GbNZ=17)
        self.assertEqual((s["GbH"], s["GbL"], s["GbCarry"], s["GbNZ"]), (255, 254, 1, 17))
        s = self.execute("0b", GbB=0, GbC=0)
        self.assertEqual((s["GbB"], s["GbC"]), (255, 255))

    def test_call_return(self):
        # CALL 015D, then yield. Subroutine sets A and stores to WRAM.
        m = Machine(
            cartridge(bytes.fromhex("cd 5d 01 fa 44 ff fe 90 d2 53 01 18 fe 3e 37 ea 00 c0 c9"))
        )
        m.frame()
        self.assertEqual(m.mem[0xC000], 55)
        self.assertEqual(m.mem[0xFFFC:0xFFFE], bytes.fromhex("53 01"))
        self.assertEqual(m.state["GbSP"], 0xFFFE)

    def test_faults_latch(self):
        cases = (
            (2, "21 00 00 36 99 18 fe"),
            (3, "af ea 40 ff fa 44 ff fe 90 da 54 01 18 fe"),
            (4, "c9"),
            (4, "cd 50 01 18 fe"),
            (5, "18 fe"),
        )
        for fault, code in cases:
            with self.subTest(fault=fault):
                m = Machine(cartridge(bytes.fromhex(code)))
                with self.assertRaises(RuntimeError):
                    m.frame()
                self.assertEqual(m.state["GbFault"], fault)
                with self.assertRaisesRegex(RuntimeError, "latched"):
                    m.frame()

    def test_joypad_rows(self):
        for row, expected in ((0x10, 0xDB), (0x20, 0xEE), (0, 0xCA), (0x30, 0xFF)):
            m = Machine(pulse())
            m.state["GbKeys"] = 0x41
            m.mem[0xFF00] = row
            for action in lower(d.Instruction(0x150, 0xF0, 0xFF00, 2)):
                action.run(m.state)
            self.assertEqual(m.state["GbA"], expected)

    def test_pulse(self):
        m = Machine(pulse())
        m.frame()
        self.assertEqual((m.mem[0xFE01], m.blocks, m.scans), (84, 7, 1))
        for key in [1, 1, 2, 3] + [0] * 252:
            m.frame(key)
        self.assertEqual((m.mem[0xFE01], m.mem[0xC000]), (85, 0))
        self.assertEqual(m.mem[:0x8000], pulse())
