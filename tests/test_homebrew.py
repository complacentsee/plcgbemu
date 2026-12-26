import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from plcgb import decode, runtime
from plcgb.model import Machine
from plcgb.probe import cartridge
from tools import homebrew


class HomebrewTests(unittest.TestCase):
    def test_manifest_and_hash(self):
        cases = json.loads((homebrew.ROOT / "tools/homebrew.json").read_text())
        self.assertEqual(len(cases), 7)
        for repo, case in cases.items():
            keys = homebrew.sequence(repo.split("/")[1])
            self.assertEqual(len(keys), homebrew.FRAMES + homebrew.WARMUP)
            self.assertGreater(len(set(keys)), 1)
            self.assertEqual(len(bytes.fromhex(case["rom_sha256"])), 32)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "probe.gb"
            path.write_bytes(cartridge(b"\x76"))
            case = {"file": path.name, "rom_sha256": sha256(path.read_bytes()).hexdigest()}
            self.assertEqual(homebrew.read_cart(path.parent, case), path.read_bytes())
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash"):
                homebrew.read_cart(path.parent, case)

    def test_baseline_requires_motion_and_reference_agreement(self):
        case = {"minimum": {"pixels": 600}, "screen_sha256": "a"}
        result = {"samples": 600, "unique": 2, "pixels": 600, "screen_sha256": "a"}
        homebrew.check_baseline(case, result)
        for change in (
            {"samples": 599},
            {"unique": 1},
            {"pixels": 599},
            {"screen_sha256": "b"},
        ):
            with self.assertRaises(AssertionError):
                homebrew.check_baseline(case, result | change)

    def test_selected_falling_edge_precedes_vblank_once(self):
        image = bytearray(cartridge(bytes.fromhex("3e 20 e0 00 3e 11 e0 ff fb 76 18 fd")))
        image[0x40:0x42] = bytes.fromhex("04 d9")
        image[0x60:0x62] = bytes.fromhex("0c d9")
        for aot in (False, True):
            m = Machine(image, runtime=True, rom_aot=aot)
            m.frame()
            for n, (key, edges) in enumerate([(16, 0), (1, 1), (1, 1), (3, 2), (0, 2), (1, 3)], 1):
                m.frame(key)
                self.assertEqual((m.state["GbB"], m.state["GbC"]), (n, 19 + edges))
                self.assertEqual(m.state["GbSP"], 0xFFFE)

    def test_stack_arithmetic_and_guards(self):
        for aot in (False, True):
            rom = cartridge(bytes.fromhex("31 ff ff c5 d1 3b 33 e8 f1 f8 10 76"))
            m = Machine(rom, runtime=True, rom_aot=aot)
            m.frame()
            self.assertEqual(m.mem[0xFFFD:0xFFFF], b"\x13\x00")
            self.assertEqual(m.state["GbSP"], 0xFFF0)
            self.assertEqual((m.state["GbH"], m.state["GbL"]), (0, 0))
            self.assertEqual((m.state["GbNZ"], m.state["GbNH"], m.state["GbCarry"]), (1, 0, 1))
            with self.assertRaisesRegex(RuntimeError, "fault 4"):
                Machine(
                    cartridge(bytes.fromhex("21 00 80 f9 c5")), runtime=True, rom_aot=aot
                ).frame()

    def test_dma_variants_and_invalid_stubs(self):
        stub = decode.DMA_STUB
        conditional = bytes.fromhex("f0 92 b7 c8") + stub
        saved = bytes.fromhex("f5 3e c0") + stub[:-1] + bytes.fromhex("f1 d9")
        for code, page, clocks in (
            (conditional, 0, 36),
            (conditional, 192, 696),
            (saved, 192, 708),
        ):
            m = Machine(cartridge(b"\x76"), runtime=True)
            m.state.update(GbPC=0xFF80, GbSP=0xDFF0, GbA=91)
            m.mem[0xFF80 : 0xFF80 + len(code)] = code
            m.mem[0xFF92] = page
            m.mem[0xC000] = 55
            m.mem[0xDFF0:0xDFF2] = bytes.fromhex("50 01")
            for action in runtime.step():
                action.run(m.state)
            self.assertEqual(
                (m.state["GbPC"], m.state["GbSP"], m.state["GbTicks"]), (0x150, 0xDFF2, clocks)
            )
            self.assertEqual(m.mem[0xFE00], 55 if page else 0)
            if code == saved:
                self.assertEqual((m.state["GbIME"], m.state["GbA"], m.state["GbCarry"]), (1, 91, 1))
            m.state.update(GbPC=0xFF80)
            m.mem[0xFF80 + len(code) - 1] ^= 1
            for action in runtime.step():
                action.run(m.state)
            self.assertEqual(m.state["GbFault"], 7)

    def test_tima_phase_overflow_and_irq_block(self):
        rom = cartridge(
            bytes.fromhex("3e ff e0 05 3e 04 e0 07 3e 01 e0 ff fb 76 f0 05 76"), vblank=0x170
        )
        rom = bytearray(rom)
        rom[0x170] = 0xD9
        for aot in (False, True):
            m = Machine(rom, runtime=True, rom_aot=aot)
            m.frame()
            m.frame()
            self.assertEqual(m.mem[0xFF0F] & 4, 4)
            self.assertEqual(m.state["GbA"], (255 + 70224 // 1024) & 255)

    def test_ie_is_not_plain_ram_in_prelinked_code(self):
        for aot in (False, True):
            for store in ("ea ff ff", "e0 ff"):
                code = bytes.fromhex(f"3e 04 e0 07 {store} 76")
                with self.assertRaisesRegex(RuntimeError, "fault 6"):
                    Machine(cartridge(code), runtime=True, rom_aot=aot).frame()

    def test_single_ram_bank(self):
        # Disabled reads return FF, enabled writes survive closing and reopening the gate.
        code = bytes.fromhex(
            "fa 00 a0 47 3e 0a ea 00 00 3e 41 ea 00 a0 af ea 00 00 ea 00 a0 fa 00 a0 4f 3e 1a ea ff 1f fa 00 a0 76"
        )
        for layout in (0, 2, 3):
            rom = bytearray(cartridge(code))
            rom[0x147], rom[0x149] = layout, 2 if layout else 0
            for aot in (False, True):
                m = Machine(rom, runtime=True, rom_aot=aot)
                m.frame()
                self.assertEqual(m.mem[:32768], rom)
                self.assertEqual((m.state["GbB"], m.state["GbC"]), (255, 255))
                self.assertEqual(m.state["GbA"], 65 if layout else 255)
        rom[0x149] = 3
        with self.assertRaises(decode.Unsupported):
            Machine(rom, runtime=True)
