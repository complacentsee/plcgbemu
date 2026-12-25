"""Play the original cartridge through six rooms when RGBDS is available."""

import shutil
import unittest
from pathlib import Path

from examples.frost.build import build
from plcgb.buttons import masks
from plcgb.display import pixels
from plcgb.model import Machine


@unittest.skipUnless(
    all(shutil.which(t) for t in ("rgbasm", "rgblink", "rgbfix")), "needs RGBDS"
)
class FrostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rom = build()

    def setUp(self):
        self.m = Machine(self.rom)
        self.m.frame()
        self.ram = self.m.mem
        self.initial = pixels(self.ram)

    def play(self, keys):
        for key in masks(keys):
            self.m.frame(key)

    def test_campaign(self):
        replay = Path("examples/frost/solution.txt").read_text().splitlines()
        self.assertEqual(len(replay), 6)
        for n, (line, moves) in enumerate(zip(replay, (4, 6, 8, 0x10, 0x12, 0x15))):
            keys, after = line.split("A")
            self.play(keys)
            self.assertEqual(self.ram[0xC000], 0x20 + n)
            self.assertEqual(self.ram[0xC002:0xC004], bytes([7, moves]))
            self.assertEqual(self.ram[0xC006], 1)
            self.play("A" + after)
        self.assertEqual(pixels(self.ram), self.initial)
        self.assertEqual(self.m.state["GbSP"], 0xFFFE)

    def test_lock_and_retry(self):
        self.play("U.L" + "." * 12)
        # Stop immediately to the right of the locked gate. Bump it again.
        self.play("L.")
        self.assertEqual(self.ram[0xC001:0xC004], bytes([0x13, 0, 1]))
        self.play("B" + "." * 13)
        self.assertEqual(pixels(self.ram), self.initial)
        self.play("D" + "." * 16)
        self.assertEqual(self.ram[0xC002], 1)
        self.play("B" + "." * 13)
        self.assertEqual(pixels(self.ram), self.initial)
