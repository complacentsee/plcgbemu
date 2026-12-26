"""Check clocked ROM blocks against the four-dot scheduler on synthetic programs."""

import unittest
from xml.etree import ElementTree as ET

from plcgb import clockcode, logix
from plcgb.model import Machine
from plcgb.target import Schedule
from tests.test_clocked_banks import cartridge
from tools.idle_cost import OAM_SCRATCH, check_boundary, measure


def model(rom, starts=()):
    return Machine(
        rom,
        runtime=True,
        clocked=True,
        rom_aot=True,
        skip_idle=bool(starts),
        clock_blocks=starts,
    )


class ClockCodeTests(unittest.TestCase):
    def compare(self, rom, start=256, *, pc=256, setup=None, compiled=True, **initial):
        full, fast = model(rom), model(rom, (start,))
        for m in (full, fast):
            m.state.update(GbPC=pc, GbLine=5, GbMode=3, GbDot=104, GbBlank=252)
            m.state.update(initial)
            if setup:
                setup(m)
        fast.cycle_step(fast.state)
        self.assertEqual(fast.state["GbRetire"] == 2, compiled)
        for _ in range(fast.state["GbStride"] // 4):
            full.cycle_step(full.state)
        check_boundary(full, fast, pc)
        for tag in OAM_SCRATCH:
            self.assertEqual(full.state[tag], fast.state[tag], tag)
        return fast

    def test_branch_latency_and_condition_flags(self):
        rom = cartridge("05 20 fd")
        for b, dots, pc in ((2, 16, 256), (1, 12, 259)):
            m = self.compare(rom, GbB=b)
            self.assertEqual((m.state["GbStride"], m.state["GbPC"]), (dots, pc))
        # A possible taken jump would reach HBlank. Keep even an untaken
        # branch on the normal path until its outcome is known.
        self.compare(rom, GbB=1, GbDot=236, compiled=False)

    def test_bank_identity_and_lower_bank_alias(self):
        rom = cartridge("3e 11 76")
        rom[0x8100:0x8103] = bytes.fromhex("3e 22 76")
        m = self.compare(rom, start=0x8100, pc=0x4100, GbOffset=16384)
        self.assertEqual(m.state["GbA"], 34)
        self.assertEqual(m.state["GbPC"], 0x4102)
        self.compare(rom, start=0x8100, pc=0x4100, GbOffset=0, compiled=False)
        m = self.compare(rom, pc=0x4100, GbOffset=-16384, compiled=False)
        self.assertEqual((m.state["GbA"], m.state["GbPC"]), (17, 0x4102))
        for edge in (0x3FFE, 0x3FFF, 0x7FFE, 0x7FFF, 0xFFFE):
            self.assertFalse(tuple(clockcode.decode(rom, edge)))

    def test_bank_write_ends_block_before_fetch_in_new_bank(self):
        rom = cartridge()
        rom[0x4000:0x4006] = bytes.fromhex("3e 03 ea 00 20 d3")
        rom[0xC005:0xC008] = bytes.fromhex("3e 17 76")
        m = self.compare(rom, start=0x4000, pc=0x4000)
        self.assertEqual((m.state["GbPC"], m.state["GbOffset"]), (0x4005, 32768))
        m.cycle_step(m.state)
        self.assertEqual(m.state["GbA"], 23)

    def test_divider_reads_use_each_bus_cycle(self):
        rom = cartridge("f0 04 47 f0 04 76")
        m = self.compare(rom, GbPhase=65516)
        self.assertEqual((m.state["GbB"], m.state["GbA"]), (255, 0))
        # Reading through a dynamic address must see the same divider.
        self.compare(cartridge("7e 47 7e 76"), GbPhase=65524, GbH=255, GbL=4)

    def test_interrupt_and_device_guards(self):
        rom = cartridge("06 07 05 20 fd")
        for changes in (
            {"GbLate": 1},
            {"GbReload": 1},
            {"GbSerial": 1},
            {"GbDma": 2},
            {"GbEnable": 1},
            {"GbBug": 1},
            {"GbTimerBit": 8},
            {"GbDot": 0},
            {"GbDot": 60, "GbMode": 2},
            {"GbDot": 440, "GbMode": 0},
        ):
            with self.subTest(changes=changes):
                self.compare(rom, compiled=False, **changes)

        def irq(m):
            m.mem[0xFFFF] = 1

        self.compare(rom, setup=irq, GbIME=1, compiled=False)

    def test_mode_two_search_precedes_store(self):
        def setup(m):
            m.mem[0xFF40] = 0x93
            m.mem[0xFE08:0xFE0A] = bytes([21, 28])

        rom = cartridge("3e 00 ea 08 fe")
        m = self.compare(rom, setup=setup, GbDot=4, GbMode=2)
        self.assertEqual(m.state["GbSprites"], 1)
        self.assertEqual(m.mem[0xFE08], 21)

    def test_profile_round_trip_and_held_out_replay(self):
        rom = cartridge("04 18 fd")
        starts = clockcode.profile(rom, Schedule(), b"", 4)
        self.assertIn(256, starts)
        entries = model(rom, starts).state["GbEntry"]
        self.assertTrue(all(0 <= x < 2**31 for x in entries))
        self.assertEqual(len(entries), 65536)
        root = ET.fromstring(
            logix.project(
                rom,
                runtime=True,
                clocked=True,
                rom_aot=True,
                skip_idle=True,
                hot_blocks=4,
            )
        )
        table = root.find('.//Tag[@Name="GbEntry"]')
        self.assertEqual(int(table.get("Dimensions")), len(entries))
        self.assertEqual(
            int(table.find('.//Element[@Index="[256]"]').get("Value")), entries[256]
        )
        rows = list(measure(rom, b"\x01\x11", rom_aot=True, hot_blocks=4, train=0))
        self.assertEqual(rows[-1]["dots"], 70224)
        self.assertLess(rows[-1]["slots"], rows[-1]["reference_slots"])

    def test_optional_work_count_leaves_execution_unchanged(self):
        rom = cartridge("04 18 fd")
        options = {"rom_aot": True, "hot_blocks": 4, "train": 0}
        plain = list(measure(rom, bytes(2), **options))
        counted = list(measure(rom, bytes(2), count_ir=True, **options))
        work = [row.pop("ir_statements") for row in counted]
        self.assertEqual(plain, counted)
        self.assertGreater(work[1], plain[1]["slots"])
        self.assertEqual(work[1], work[2])

    def test_bad_selections_and_ineligible_instructions(self):
        rom = cartridge("cd 34 12")
        for starts in ((256,), (0, 0), (-1,), (65536,), (0x3FFF,), (1.5,)):
            with self.assertRaises(ValueError):
                model(rom, starts)
        with self.assertRaises(ValueError):
            clockcode.profile(rom, Schedule(), b"", clockcode.MAX_BLOCKS + 1)
        with self.assertRaises(ValueError):
            Machine(rom, runtime=True, clocked=True, clock_blocks=(0,))
        with self.assertRaises(ValueError):
            logix.project(rom, runtime=True, clocked=True, hot_blocks=4, skip_idle=True)
