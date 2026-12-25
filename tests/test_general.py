import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from plcgb import decode
from plcgb.buttons import masks
from plcgb.compiler import lower
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from plcgb.target import DEFAULT, load
from tools.compat import prepare
from tools.live_trace import trace


class OpcodeFamilies(unittest.TestCase):
    def test_cb_decode_and_memory(self):
        for op in range(256):
            ins = decode.decode(cartridge(bytes([0xCB, op])), 0x150)
            self.assertEqual((ins.op, ins.end), (0xCB00 + op, 0x152))
            self.assertTrue(lower(ins))
        # BIT preserves the tested byte and carry. RES/SET preserve Z and C.
        m = Machine(pulse())
        state = m.state
        state.update(GbH=0xC0, GbL=0, GbCarry=1)
        for op, want in ((0x7E, 0), (0xFE, 128), (0x86, 128), (0xBE, 0)):
            for action in lower(decode.Instruction(0x150, 0xCB00 | op, op, 2)):
                action.run(state)
            self.assertEqual((m.mem[0xC000], state["GbCarry"], state["GbNZ"]), (want, 1, 0))

    def test_conditional_calls_and_pairs(self):
        # LD SP, DI, XOR A (Z), CALL NZ skipped, CALL Z taken. The two
        # calls share a routine and return to different continuations.
        code = bytes.fromhex("31 fe ff f3 af c4 63 01 cc 63 01 f0 44 fe 90 30 fa 18 fe")
        fn = bytes.fromhex("01 34 12 c5 d1 d5 e1 03 1b 2b 19 c9")
        m = Machine(cartridge(code + fn))
        m.frame()
        self.assertEqual(m.state["GbSP"], 0xFFFE)
        for name, want in (("BC", 0x1235), ("DE", 0x1233), ("HL", 0x2466)):
            self.assertEqual(256 * m.state["Gb" + name[0]] + m.state["Gb" + name[1]], want)
        self.assertEqual(m.mem[0xFFFC:0xFFFE], bytes([0x5B, 1]))

    def test_stack_guards_and_rom_writes(self):
        for code, fault in [("31 80 ff c5", 4), ("e1", 4), ("21 00 01 cb c6", 2)]:
            m = Machine(cartridge(bytes.fromhex(code + " 18 fe")))
            before = m.mem[:0x8000]
            with self.assertRaisesRegex(RuntimeError, f"fault {fault}"):
                m.frame()
            self.assertEqual(m.mem[:0x8000], before)

    def test_pair_indirect_wrap(self):
        code = bytes.fromhex(
            "21 01 c0 3e 09 32 3e 04 22 3a 2a 01 ff ff 03 11 00 00 1b f0 44 fe 90 30 fa 18 fe"
        )
        m = Machine(cartridge(code))
        m.frame()
        self.assertEqual(m.mem[0xC000:0xC002], bytes([4, 9]))
        self.assertEqual([m.state["Gb" + n] for n in "BCDEHL"], [0, 0, 255, 255, 192, 1])

    def test_accumulator_rotations_clear_zero(self):
        for op in (0x07, 0x0F, 0x17, 0x1F):
            state = {"GbA": 0, "GbCarry": 0}
            for action in lower(decode.Instruction(0x150, op, 0, 1)):
                action.run(state)
            self.assertNotEqual(state["GbNZ"], 0)


class CartridgeWorkflow(unittest.TestCase):
    def test_all_buttons_and_combinations(self):
        self.assertEqual(masks(".RLUDABST"), bytes([0, 1, 2, 4, 8, 16, 32, 64, 128]))
        with self.assertRaises(ValueError):
            masks("!")
        self.assertEqual(
            [f["Command"] for f in list(trace(pulse(), bytes([17, 130]), 1))[1:]], [256, 529, 898]
        )

    def test_independent_output_and_validation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rejected = prepare(cartridge(bytes([0x76])), b"\0", DEFAULT, root)
            self.assertIn("reason", rejected)
            self.assertFalse(list(root.iterdir()))
            target = load(Path("profiles/l62-v20.json"))
            report = prepare(pulse(), "R.A", target, root)
            dest = Path(report["output"])
            manifest = json.loads((dest / "manifest.json").read_text())
            self.assertEqual(manifest["target"]["processor"], "1756-L62")
            self.assertEqual(manifest["buttons"], "01 00 10")
            self.assertEqual(manifest["rom_sha256"], sha256(pulse()).hexdigest())
            for filename, key in (
                ("trace.jsonl", "trace_sha256"),
                ("PlcGbEmu.L5X", "project_sha256"),
            ):
                self.assertEqual(manifest[key], sha256((dest / filename).read_bytes()).hexdigest())
            self.assertEqual(report["blocks"], report["visited_blocks"] + len(report["unvisited"]))
            self.assertEqual(report, prepare(pulse(), "R.A", target, root))
            self.assertNotEqual(prepare(pulse(), "R.A", DEFAULT, root)["output"], str(dest))
            (dest / "trace.jsonl").write_bytes(b"edited")
            with self.assertRaises(ValueError):
                prepare(pulse(), "R.A", target, root)
            self.assertEqual((dest / "trace.jsonl").read_bytes(), b"edited")


class LampbankTests(unittest.TestCase):
    @unittest.skipUnless(
        Path("build/lampbank.gb").is_file(), "build the optional RGBDS example first"
    )
    def test_solution(self):
        m = Machine(Path("build/lampbank.gb").read_bytes())
        m.frame()
        stages = []
        for key in masks(Path("examples/lampbank/solve.txt").read_text().strip()):
            m.frame(key)
            if m.mem[0xC003] and key:
                self.assertEqual(m.mem[0xC004:0xC006], b"\xff\x01")
                stages.append(m.mem[0xC002])
        self.assertEqual(stages, [0, 1, 2, 3])
        self.assertEqual(m.mem[0xC002], 0)
        self.assertEqual(m.visited, set(m.code))
