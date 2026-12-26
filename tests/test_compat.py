import unittest

from plcgb import decode
from plcgb.compiler import lower
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from tools.compat import screen
from tools.timing import summarize


class CompatibilityTests(unittest.TestCase):
    def test_screen(self):
        self.assertEqual(screen(pulse(), [1, 2])["stage"], "sampled")
        # A second, short-form poll, no standard header or title required.
        short = cartridge(bytes.fromhex("f0 44 fe 90 30 fa 18 f8"))
        self.assertEqual(screen(short, [0])["stage"], "sampled")
        window = cartridge(bytes.fromhex("3e a1 e0 40 e0 4a e0 4b f0 44 fe 90 30 fa 18 f8"))
        self.assertEqual(screen(window, [0])["stage"], "sampled")
        for code, stage, why in [
            ("76", "decode", "$76"),
            ("18 fe", "translate", "no reachable"),
            ("fa 04 ff 18 fe", "translate", "$FF04"),
            ("21 00 00 36 01 f0 44 fe 90 30 fa 18 f8", "execute", "fault 2"),
        ]:
            with self.subTest(code=code):
                report = screen(cartridge(bytes.fromhex(code)), [0])
                self.assertEqual(report["stage"], stage)
                self.assertIn(why, report["reason"])

    def test_alu_families(self):
        state = Machine(pulse()).state
        for operation in range(8):
            for src in range(9):
                opcode = 0x80 + 8 * operation + src if src < 8 else 0xC6 + 8 * operation
                for a, b, c in ((0, 255, 1), (255, 1, 0), (128, 128, 1), (0, 0, 0), (65, 64, 1)):
                    state.update(
                        GbA=a, GbCarry=c, GbFault=0, GbH=0xC0, GbL=0, GbB=b, GbC=b, GbD=b, GbE=b
                    )
                    state["GbMem"][0xC000] = b
                    rhs = [b, b, b, b, 0xC0, 0, b, a, b][src]
                    ins = decode.decode(cartridge(bytes([opcode, b])), 0x150)
                    for action in lower(ins):
                        action.run(state)
                    value = [
                        a + rhs,
                        a + rhs + c,
                        a - rhs,
                        a - rhs - c,
                        a & rhs,
                        a ^ rhs,
                        a | rhs,
                        a - rhs,
                    ][operation]
                    self.assertEqual(
                        (state["GbA"], state["GbNZ"] == 0, state["GbCarry"], state["GbFault"]),
                        (
                            a if operation == 7 else value & 255,
                            value % 256 == 0,
                            int(not 0 <= value <= 255),
                            0,
                        ),
                        (opcode, a, rhs, c),
                    )

    def test_inc_dec_preserve_carry(self):
        state = Machine(pulse()).state
        state.update(GbCarry=1, GbH=0xC0, GbL=0)
        for opcode in (0x34, 0x35):
            for action in lower(decode.decode(cartridge(bytes([opcode])), 0x150)):
                action.run(state)
            self.assertEqual(state["GbMem"][0xC000], 0x35 - opcode)
            self.assertEqual(state["GbCarry"], 1)
        self.assertEqual(state["GbNZ"], 0)

    def test_summary_excludes_startup(self):
        records = [
            {
                "Command": i * 256,
                "Scans": 1,
                "Blocks": 2,
                "FrameUs": t,
                "RoundTripUs": t + 100,
                "Bytes": 176,
            }
            for i, t in enumerate([700, 2, 3, 1, 4], 1)
        ]
        self.assertIn("FrameUs min 1, median 2.5, p95 4, max 4", list(summarize(records)))
        with self.assertRaises(ValueError):
            list(summarize(records[1:]))
