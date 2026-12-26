"""Exercise the guards on profiled traces with the ROM table fallback."""

import unittest
from collections import Counter

from plcgb import aot, romcode, runtime
from plcgb.ir import Branch
from plcgb.logix import record_video
from plcgb.model import Machine
from plcgb.probe import cartridge
from plcgb.target import Schedule


class TraceTests(unittest.TestCase):
    def test_scan_tail(self):
        # The entry JP consumes one of eight slots. Seven INC instructions
        # fit, and the remainder can start at the next scan boundary.
        rom = cartridge(bytes([0x04] * 10 + [0x76]))
        blocks = aot.profile(rom, Schedule(1), b"", 16, rom_aot=True)
        self.assertEqual(blocks[0x150].size, 7)
        self.assertEqual(blocks[0x157].size, 4)
        self.assertIsNone(blocks[0x150].successor)
        self.assertNotIn(0x150, aot.profile(rom, Schedule(1), b"", 16))

    def test_write_then_read_alias(self):
        # LD (DE),A followed by LD A,(HL). A missed guard must leave the
        # original write for the shared bus, including video and I/O handling.
        rom = cartridge(bytes.fromhex("12 7e 76"))
        blocks = {pc: aot.translate(rom, pc, 12) for pc in (0x150, 0x151)}
        blocks[0x150].successor = 0x151
        head = dict(aot.traces(blocks, 8))[0x150]
        for address in (
            0,
            0x8000,
            0xBFFF,
            0xC000,
            0xDFFF,
            0xE000,
            0xFDFF,
            0xFE00,
            0xFEA0,
            0xFF04,
            0xFF80,
            0xFFFF,
        ):
            for batch in (5, 6):
                with self.subTest(address=address, batch=batch):
                    m = Machine(rom, runtime=True)
                    alias = address & 0xDFFF
                    s = m.state
                    s.update(
                        GbPC=0x150,
                        GbA=123,
                        GbD=address >> 8,
                        GbE=address & 255,
                        GbH=alias >> 8,
                        GbL=alias & 255,
                        GbBatch=batch,
                        GbSpan=1,
                    )
                    original = m.mem.copy()
                    for action in head.actions:
                        action.run(s)
                    if batch == 5 and 0xC000 <= address < 0xFE00:
                        original[alias] = 123
                        self.assertEqual(
                            (s["GbSpan"], s["GbWrite"], s["GbA"]), (3, 0, 123)
                        )
                        self.assertEqual(s["GbTicks"], 20)
                    else:
                        self.assertEqual(
                            (s["GbSpan"], s["GbWrite"], s["GbData"]), (1, address, 123)
                        )
                        self.assertEqual(s["GbTicks"], 8)
                    self.assertEqual(original, m.mem)

    def test_write_link_profile(self):
        # Repeat the same write ten times with different target regions.
        for page in (0x80, 0xC0, 0xE0, 0xFE):
            rom = cartridge(
                bytes([0x11, 0, page, 0x06, 10, 0x18, 0, 0x12, 0x05, 0x20, 0xFC, 0x76])
            )
            blocks = aot.profile(rom, Schedule(), b"", 16, rom_aot=True)
            self.assertEqual(blocks[0x157].successor == 0x158, page in (0xC0, 0xE0))
        self.assertEqual(list(record_video("", aot.WORK_ADDRESS)), [])
        self.assertTrue(list(record_video("", runtime.WRITE)))

    def test_maximum_chain_and_case_size(self):
        blocks = {pc: aot.Block(1, []) for pc in range(11)}
        edges = Counter({(pc, pc + 1): 5 for pc in range(10)})
        aot.link(blocks, {pc: 5 for pc in blocks}, edges, 128, rom_aot=True)
        self.assertEqual(set(dict(aot.traces(blocks, 128))), {0, 8})
        rom = cartridge(bytes(range(256)))
        image = romcode.compile_image(rom)

        def leaf_keys(actions):
            for action in actions:
                if isinstance(action, Branch):
                    yield from leaf_keys(action.yes)
                    yield from leaf_keys(action.no)
                elif isinstance(action, runtime.Case) and action.key == runtime.SEL:
                    self.assertLessEqual(len(action.arms), 4)
                    yield from action.arms

        self.assertGreater(len(image.bodies), 4)
        self.assertCountEqual(leaf_keys(image.step()), image.bodies.keys())
