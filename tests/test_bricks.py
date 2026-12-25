"""Cartridge-level checks. Run after python3 -m tools.build_bricks."""

import unittest

from plcgb.model import Machine
from tools.build_bricks import OUTPUT


@unittest.skipUnless(OUTPUT.exists(), "assemble the optional playable Bricks cartridge first")
class BricksTests(unittest.TestCase):
    def approach(self, right_frames, contact_key=0):
        m = Machine(OUTPUT.read_bytes())
        m.frame()
        for i in range(1, 110):
            m.frame(int(i <= right_frames))
        self.assertEqual(m.mem[0xFE04:0xFE06], bytes([121 + 16, 65 + 8]))
        m.frame(contact_key)
        self.assertEqual(m.mem[0xFE04:0xFE06], bytes([122 + 16, 64 + 8]))
        return m

    def test_center_and_one_pixel_overlaps(self):
        # Ball X spans 64..69. Paddle starts at 16 and is eight pixels wide.
        for steps in (48, 41, 53):
            with self.subTest(steps=steps):
                m = self.approach(steps)
                m.frame()
                self.assertEqual(m.mem[0xFE04] - 16, 121)

    def test_paddle_moves_before_contact(self):
        for steps, key in ((40, 1), (54, 2)):
            with self.subTest(steps=steps):
                m = self.approach(steps, key)
                m.frame()
                self.assertEqual(m.mem[0xFE04] - 16, 121)

    def test_miss_serves_without_restoring_bricks(self):
        m = self.approach(54)
        before = bytes(m.mem[0x9800:0x9C00])
        for y in range(123, 132):
            m.frame()
            self.assertEqual(m.mem[0xFE04] - 16, y)
        m.frame()
        self.assertEqual(m.mem[0xFE04:0xFE06], bytes([100 + 16, 32 + 8]))
        self.assertEqual(m.mem[0xFE01] - 8, 70)
        self.assertEqual(m.mem[0x9800:0x9C00], before)
        m.frame()
        self.assertEqual(m.mem[0xFE04:0xFE06], bytes([99 + 16, 33 + 8]))
