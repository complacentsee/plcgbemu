"""Exercise the shared clock with small, original byte sequences. No ROMs needed."""

import base64
import io
import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from plcgb import cycle, display, live, logix
from plcgb.model import Machine
from plcgb.target import Schedule
from tools import idle_cost


def machine(code="", *, linked=False, skip_idle=False):
    rom = bytearray(32768)
    code = bytes.fromhex(code)
    rom[256 : 256 + len(code)] = code
    return Machine(rom, runtime=True, rom_aot=linked, clocked=True, skip_idle=skip_idle)


def advance(m, cycles):
    for _ in range(cycles):
        m.cycle_step(m.state)
    assert not m.state["GbFault"]


class ClockTests(unittest.TestCase):
    def test_fast_evaluator_agrees_with_shared_ir(self):
        # Write timer and LCD ports, CALL, PUSH/POP AF, RET, CB, HALT, timer IRQ.
        for linked in (False, True):
            m = machine(
                "3e 05 e0 07 3e ff e0 05 3e 04 ea ff ff cd 14 01 cb 07 fb 76 00 f5 f1 c9",
                linked=linked,
            )
            ref = deepcopy(m.state)
            for _ in range(210):
                for action in m.actions:
                    action.run(ref)
                advance(m, 1)
                self.assertEqual(ref, m.state)

    def test_irq_priority_delay_and_stack(self):
        m = machine("fb 04 05")
        m.mem[0xFFFF] = 31
        m.mem[0xFF0F] = 0xE6
        advance(m, 2)
        self.assertEqual((m.state["GbB"], m.state["GbPC"]), (1, 258))
        advance(m, 5)
        self.assertEqual(m.state["GbPC"], 0x48)
        self.assertEqual(m.mem[0xFFFC:0xFFFE], b"\x02\x01")
        self.assertEqual(m.mem[0xFF0F], 0xE4)
        self.assertFalse(m.state["GbIME"])

    def test_halt_bug_and_di(self):
        for linked in (False, True):
            m = machine("fb f3 76 3e 42", linked=linked)
            m.mem[0xFFFF] = 1
            advance(m, 5)
            self.assertEqual(m.state["GbA"], 0x3E)
            self.assertEqual(m.state["GbPC"], 0x104)
            self.assertFalse(m.state["GbIME"])

    def test_timer_reload_and_write_collisions(self):
        for addr, value, expected in ((5, 99, 42), (6, 99, 99)):
            m = machine()
            m.state.update(GbHalted=1, GbPhase=12, GbTimerBit=8, GbClockHigh=8)
            m.mem[0xFF05:0xFF07] = bytes([255, 42])
            advance(m, 1)
            self.assertEqual(m.mem[0xFF05], 0)
            self.assertFalse(m.mem[0xFF0F] & 4)
            advance(m, 1)
            self.assertTrue(m.mem[0xFF0F] & 4)
            m.state.update(GbWrite=0xFF00 + addr, GbData=value)
            for action in cycle.write_bus():
                action.run(m.state)
            self.assertEqual(m.mem[0xFF05], expected)

    def test_mapped_word_store_and_dma(self):
        m = machine("31 34 12 08 ff df 76")
        advance(m, 7)
        self.assertEqual(m.mem[0xDFFF], 0x34)
        self.assertEqual(m.mem[0xC000], 0)
        advance(m, 1)
        self.assertEqual(m.mem[0xC000], 0x12)
        m.mem[0xFF46] = 0xC0
        m.mem[0xC09F] = 9
        m.state.update(GbDma=162)
        advance(m, 3)
        self.assertEqual(m.mem[0xFE00], 0x12)
        self.assertTrue(m.state["GbDmaBusy"])
        advance(m, 159)
        self.assertEqual(m.mem[0xFE9F], 9)
        self.assertFalse(m.state["GbDmaBusy"])

    def test_halted_frames_and_request_limit(self):
        m = machine("76")
        m.frame()
        before = m.state["GbPhase"]
        m.frame()
        self.assertEqual((m.state["GbPhase"] - before) & 65535, 70224 & 65535)
        self.assertEqual(m.state["GbLine"], 144)
        self.assertTrue(m.state["GbHalted"])
        m.mem[0xFF40] = 0
        m.frame()
        self.assertFalse(any(m.pixels()))
        short = Machine(bytes(32768), Schedule(1, 1), runtime=True, clocked=True)
        with self.assertRaisesRegex(RuntimeError, "scan limit"):
            short.frame()

    def test_raster_scroll_palette_and_window_pause(self):
        m = machine("76")
        m.mem[0xFF40] = 0xF1
        m.mem[0xFF4B] = 7
        m.mem[0xFF47] = 0xE4
        m.mem[0x8000] = 255
        advance(m, 35)
        m.mem[0xFF4B] = 167
        m.mem[0xFF43] = 4
        m.mem[0xFF47] = 0xFF
        advance(m, 114)
        m.mem[0xFF4B] = 7
        advance(m, 114)
        words = m.state["GbRaster"]
        self.assertEqual([words[288 + i] for i in range(3)], [65543, 0, 65799])
        self.assertEqual(words[1] >> 16, 4)
        self.assertEqual(m.pixels()[0:320:160], bytes([1, 3]))
        with self.assertRaises(ValueError):
            display.scanlines(m.mem, words[:-1])

    def test_idle_cost_counts_guest_time_and_work_separately(self):
        rom = machine("76").state["GbRom"]
        first, steady = idle_cost.measure(rom, b"\x00")
        self.assertEqual(first["update"], 0)
        self.assertEqual(steady["dots"], 70224)
        self.assertEqual(steady["reference_slots"], 17556)
        self.assertLess(steady["scans"], steady["reference_scans"])
        self.assertLess(steady["slots"], steady["reference_slots"])

    def test_idle_row_preserves_loop_phase_window_and_interrupts(self):
        # The interrupt at VBlank releases both HALT and the HRAM wait.
        for code in ("76 18 fd", "f0 80 a7 28 fb 18 f9"):
            for linked in (False, True):
                full = machine(code, linked=linked)
                quick = machine(code, linked=linked, skip_idle=True)
                for m in (full, quick):
                    m.mem[0xFF40] = 0xF3
                    m.mem[0xFF4A] = 27
                    m.mem[0xFF4B] = 12
                    m.mem[0xFF45] = 81
                    m.mem[0xFE00:0xFE08] = bytes((44, 10, 1, 0, 49, 16, 1, 0))
                    m.mem[0xFFFF] = 1
                    m.mem[0xFF0F] = 224
                for i in range(3):
                    for m in (full, quick):
                        m.frame()
                    self.assertEqual(full.mem, quick.mem)
                    for tag in (
                        "GbPC",
                        "GbA",
                        "GbCarry",
                        "GbNZ",
                        "GbNH",
                        "GbTicks",
                        "GbWait",
                        "GbPhase",
                        "GbRaster",
                        "GbWin",
                        "GbLine",
                        "GbDot",
                        "GbHalted",
                        "GbFrameDots",
                    ):
                        self.assertEqual(full.state[tag], quick.state[tag], (code, i, tag))
                    if not i:
                        self.assertLess(quick.scans, full.scans // 4)
                    elif code.startswith("76"):
                        # The HALT bug here leads into single-cycle NOPs.
                        self.assertEqual(quick.scans, full.scans)
                    else:
                        # Pending VBlank prevents whole rows, but the
                        # multi-cycle LDH can still retire in one slot.
                        self.assertLess(quick.scans, full.scans)

    def check_stride(self, code, expected, *, steps=1, **changes):
        quick = machine(code, skip_idle=True)
        full = machine(code)
        for m in (quick, full):
            m.state.update(changes)
            m.mem[0xC000:0xC002] = m.mem[0xFF80:0xFF82] = b"\x34\x12"
        for i in range(steps):
            advance(quick, 1)
            stride = quick.state["GbStride"]
            if not i:
                self.assertEqual(stride, expected)
            self.assertGreaterEqual(stride, 4)
            self.assertEqual(stride % 4, 0)
            advance(full, stride // 4)
            idle_cost.check_boundary(full, quick, i)

    def test_instruction_stride_and_stack_bus(self):
        for base in (0xC000, 0xFF80):
            for code, dots in (("cd 34 12", 24), ("f5", 16), ("c7", 16)):
                self.check_stride(code, dots, GbSP=base + 2)
            for code, dots in (("c1", 12), ("c9", 16), ("d9", 16)):
                self.check_stride(code, dots, GbSP=base)
        # Cross an I/O, echo or IE boundary. Re-evaluate eligibility on
        # every tick, even after the first byte has changed SP.
        for sp in (0xFF7F, 0xDFFF, 0xFFFE, 0xFFFF):
            self.check_stride("c9", 4, steps=4, GbSP=sp)
        self.check_stride("c5", 4, steps=4, GbSP=0xFF81)
        self.check_stride("08 04 ff", 16, steps=2)
        self.check_stride("fa 04 ff", 16, GbPhase=65532)

    def test_instruction_stride_stops_at_device_events(self):
        for changes in (
            {"GbTimerBit": 8},
            {"GbSerial": 1},
            {"GbReload": 1},
            {"GbDma": 2},
            {"GbLine": 32, "GbDot": 72, "GbMode": 2},
            {"GbLine": 32, "GbDot": 244, "GbMode": 3, "GbBlank": 252},
            {"GbDot": 0},
            {"GbDot": 452, "GbLine": 143, "GbMode": 0},
        ):
            with self.subTest(changes=changes):
                self.check_stride("fa 04 ff", 4, **changes)

    def test_timer_guard_stops_before_either_transition(self):
        # The final LD tick can sample TIMA only if the next transition
        # occurs strictly later. Exercise rising and falling edges and
        # divider wrap. TIMA overflow starts the two-tick reload sequence.
        for bit in (8, 32, 128, 512):
            for edge in (bit, 65536):
                for distance in range(4, min(bit, 24) + 1, 4):
                    with self.subTest(bit=bit, edge=edge, distance=distance):
                        full = machine("fa 05 ff")
                        quick = machine("fa 05 ff", skip_idle=True)
                        phase = edge - distance
                        for m in (full, quick):
                            m.state.update(GbTimerBit=bit, GbPhase=phase, GbClockHigh=phase & bit)
                            m.mem[0xFF05:0xFF07] = bytes((255, 42))
                        elapsed = 0
                        while elapsed < 28:
                            advance(quick, 1)
                            stride = quick.state["GbStride"]
                            if elapsed == 0:
                                # An edge on the first tick was already
                                # sampled. A falling edge here starts reload.
                                rising_now = distance == 4 and edge == bit and bit >= 16
                                can_finish = distance > 16 or rising_now
                                self.assertEqual(stride, 16 if can_finish else 4)
                            self.assertGreaterEqual(stride, 4)
                            advance(full, stride // 4)
                            elapsed += stride
                            idle_cost.check_boundary(full, quick, elapsed)

    def test_halted_sprite_batches_cover_every_entry_once(self):
        # Check scratch too. Frame-boundary comparisons deliberately omit
        # this state, which determines when drawing will finish on this line.
        for bit in (0, 8, 32, 128):
            for size in (8, 16):
                full = machine()
                quick = machine(skip_idle=True)
                for m in (full, quick):
                    m.state.update(
                        GbLine=32,
                        GbDot=0,
                        GbMode=2,
                        GbHalted=1,
                        GbTimerBit=bit,
                        GbPhase=12,
                        GbClockHigh=12 & bit,
                    )
                    m.mem[0xFF40] = 0x93 if size == 8 else 0x97
                    m.mem[0xFF43] = 3
                    m.mem[0xFF44] = 32
                    # First and last pairs, a tall sprite, a shared tile,
                    # and a tempting 41st entry outside OAM.
                    for index, y, x in (
                        (0, 48, 4),
                        (2, 36, 25),
                        (17, 48, 4),
                        (38, 48, 168),
                        (39, 48, 86),
                        (40, 48, 55),
                    ):
                        start = 0xFE00 + 4 * index
                        m.mem[start : start + 2] = bytes((y, x))
                strides = []
                while quick.state["GbDot"] < 84:
                    ref = deepcopy(quick.state)
                    for action in quick.actions:
                        action.run(ref)
                    advance(quick, 1)
                    self.assertEqual(quick.state, ref)
                    stride = quick.state["GbStride"]
                    self.assertGreaterEqual(stride, 4)
                    strides.append(stride)
                    advance(full, stride // 4)
                    idle_cost.check_boundary(full, quick, len(strides))
                    for tag in idle_cost.OAM_SCRATCH:
                        self.assertEqual(quick.state[tag], full.state[tag], (bit, size, tag))
                self.assertEqual(quick.state["GbMode"], 3)
                self.assertEqual(quick.state["GbSprites"], 4 if size == 8 else 5)
                if bit in (0, 128):
                    self.assertEqual(strides, [4, 80])

    def test_sprite_limit_counts_offscreen_objects_before_visible_ones(self):
        m = machine(skip_idle=True)
        m.state.update(GbLine=0, GbDot=0, GbMode=2, GbHalted=1)
        m.mem[0xFF40] = 0x93
        m.mem[0xFE00:0xFE28] = bytes((16, 168, 0, 0)) * 10
        m.mem[0xFE28:0xFE2A] = bytes((16, 8))
        advance(m, 2)
        self.assertEqual(m.state["GbSprites"], 10)
        self.assertEqual(m.state["GbPenalty"], 0)
        self.assertEqual(m.state["GbBlank"], 252)

    def test_mode_two_keeps_dma_and_stat_wake_timed(self):
        for changes in ({"GbDma": 80}, {"GbSerial": 1}, {"GbReload": 1}):
            self.check_stride("76", 4, GbLine=5, GbMode=2, GbDot=8, GbHalted=1, **changes)
        # A pending mode-2 interrupt wakes HALT before any search shortcut.
        m = machine("04", skip_idle=True)
        m.state.update(GbLine=5, GbMode=2, GbDot=4, GbHalted=1)
        m.mem[0xFFFF] = m.mem[0xFF0F] = 2
        advance(m, 1)
        self.assertEqual((m.state["GbDot"], m.state["GbB"]), (8, 1))
        self.assertFalse(m.state["GbHalted"])

    def test_sprite_search_precedes_instruction_store(self):
        # LDH (LCDC),A disables sprites at dot 16. Entries 2..7 must
        # still be searched, and entries from then on must be ignored.
        full = machine("e0 40")
        quick = machine("e0 40", skip_idle=True)
        for m in (full, quick):
            m.state.update(GbLine=0, GbDot=4, GbMode=2, GbA=0x91)
            m.mem[0xFF40] = 0x93
            m.mem[0xFE08:0xFE28] = bytes((16, 12, 0, 0)) * 8
        advance(quick, 1)
        advance(full, 3)
        self.assertEqual(quick.state["GbStride"], 12)
        self.assertEqual(quick.state["GbSprites"], 6)
        self.assertEqual(quick.mem[0xFF40], 0x91)
        idle_cost.check_boundary(full, quick, 0)
        for tag in idle_cost.OAM_SCRATCH:
            self.assertEqual(full.state[tag], quick.state[tag], tag)
        self.check_stride("fa 04 ff", 16, GbLine=32, GbMode=2, GbDot=68)

    def test_halt_stops_before_timer_edges_and_at_display_events(self):
        self.check_stride("76", 56, GbHalted=1)
        self.check_stride("76", 4, GbHalted=1, GbDot=0)
        self.check_stride("76", 152, GbHalted=1, GbMode=3, GbLine=3, GbDot=100, GbBlank=252)
        for bit in (8, 32, 128, 512):
            self.check_stride(
                "76", min(bit - 4, 56), steps=50, GbHalted=1, GbPhase=0, GbTimerBit=bit
            )

    def test_halt_row_counts_falling_edges_and_stops_for_wakeups(self):
        for bit in (8, 32, 128, 512):
            for phase in (0, bit - 4, 2 * bit - 4, 65532):
                for tima, lyc, stat in ((22, 37, 64), (255, 37, 64), (22, 33, 64), (22, 37, 8)):
                    full, quick = machine(), machine(skip_idle=True)
                    for m in (full, quick):
                        m.state.update(
                            GbLine=32, GbDot=380, GbMode=0, GbHalted=1,
                            GbTimerBit=bit, GbPhase=phase, GbClockHigh=phase & bit,
                        )
                        m.mem[0xFF44:0xFF46] = bytes((32, lyc))
                        m.mem[0xFF41] = 128 | stat
                        m.mem[0xFF05] = tima
                    advance(quick, 1)
                    stride = quick.state["GbStride"]
                    falls = (phase + 456) // (bit * 2) - phase // (bit * 2)
                    self.assertEqual(stride == 456, lyc != 33 and stat == 64 and tima + falls < 256)
                    advance(full, stride // 4)
                    idle_cost.check_boundary(full, quick, phase)

    def test_coverage_is_conservative_for_both_sprite_sizes(self):
        tables = cycle.coverage_tables()
        self.assertEqual(tables["GbCoverY"][0], 0)
        self.assertEqual(tables["GbCoverY"][160:], [0] * 96)
        for y, mask in enumerate(tables["GbCoverY"]):
            self.assertLess(mask, 2**31)
            for line, bit in enumerate(tables["GbCoverLine"]):
                if 0 <= line + 16 - y < 16:
                    self.assertTrue(mask & bit, (y, line))

    def test_oam_coverage_tracks_writes_and_dma(self):
        m = machine(skip_idle=True)
        m.mem[0xFF40] = 0x97
        s = m.state

        def scan():
            s.update(GbLine=32, GbDot=0, GbMode=2, GbHalted=1)
            advance(m, 2)
            return s["GbSprites"]

        def store(addr, value):
            s.update(GbWrite=addr, GbData=value)
            for action in cycle.write_bus(coverage=True):
                action.run(s)

        self.assertEqual(scan(), 0)
        store(0xFE00, 48)  # mode 3 rejects this write
        self.assertEqual(s["GbCover"], 0)
        s.update(GbMode=0, GbDot=320)
        store(0xFE01, 32)
        self.assertEqual(s["GbCover"], 0)
        store(0xFE00, 33)
        self.assertEqual(s["GbCover"], -1)
        self.assertEqual(scan(), 1)
        m.mem[0xC09C] = 48
        m.mem[0xFF46] = 0xC0
        s.update(GbDma=162)
        for i in range(162):
            for action in cycle.dma_clock(coverage=True):
                action.run(s)
            self.assertEqual(s["GbCover"], -1, i)
            if s["GbDma"]:
                cycle.rebuild_coverage().run(s)
                self.assertEqual(s["GbCover"], -1)
        self.assertEqual(m.mem[0xFE00], 0)
        self.assertEqual(scan(), 1)
        self.assertNotEqual(s["GbCover"], -1)

    def test_prefetch_cannot_observe_a_stale_divider_or_bypass_irq_entry(self):
        for linked in (False, True):
            for irq in (False, True):
                full, quick = (machine(linked=linked, skip_idle=q) for q in (False, True))
                for m in (full, quick):
                    m.state.update(GbLine=7, GbDot=104, GbMode=3, GbBlank=252, GbPhase=252)
                    if irq:
                        # TIMA reload requests an interrupt before this fetch.
                        m.state.update(GbReload=1, GbIME=1)
                        m.mem[0xFFFF] = 4
                    else:
                        # LD BC,d16 with the high byte fetched from DIV.
                        m.state["GbPC"] = 0xFF02
                        m.mem[0xFF02:0xFF05] = bytes((1, 42, 0))
                advance(quick, 1)
                advance(full, quick.state["GbStride"] // 4)
                idle_cost.check_boundary(full, quick, 0)
                if irq:
                    self.assertEqual(quick.state["GbTicks"], 16)
                    self.assertEqual(quick.state["GbPC"], 0x100)
                else:
                    self.assertEqual((quick.state["GbB"], quick.state["GbC"]), (1, 42))

    def test_quiet_fetch_joypad_selection_and_pending_irq(self):
        for linked in (False, True):
            # Keep Right held, deselect both rows, then select directions.
            code = "3e 30 e0 00 3e 20 e0 00 fa 04 ff fb 00 00"
            quick, full = (machine(code, linked=linked, skip_idle=q) for q in (True, False))
            for m in (quick, full):
                m.state.update(GbKeys=1, GbLine=5, GbDot=100, GbMode=3, GbBlank=252)
                m.mem[0xFF00] = 48
                m.mem[0xFFFF] = 16
            for i in range(12):
                advance(quick, 1)
                advance(full, quick.state["GbStride"] // 4)
                idle_cost.check_boundary(full, quick, i)
                if i in (3, 4):
                    self.assertEqual(bool(quick.mem[0xFF0F] & 16), i == 4)
            self.assertEqual(quick.state["GbPC"], 0x60)

    def test_idle_skip_guards_and_last_row(self):
        m = machine("f0 80 a7 28 fb", skip_idle=True)
        state = m.state
        state.update(
            GbOp=0x28, GbDot=384, GbLine=50, GbMode=0, GbA=0, GbNZ=0, GbNH=32, GbCarry=0, GbPC=0x100
        )
        m.mem[0xFF41] = 128
        m.mem[0xFF44] = 50
        for changes in (
            {"GbTimerBit": 8},
            {"GbDma": 100},
            {"GbSerial": 2},
            {"GbWait": 4},
            {"GbReload": 1},
            {"GbEnable": 1},
            {"GbBug": 1},
            {"GbTicks": 4},
            {"GbPC": 65535},
            {"GbDot": 376},
            {"GbLine": 143},
            {"GbA": 1},
        ):
            with self.subTest(changes=changes):
                altered = state | changes
                for action in cycle.idle_stride():
                    action.run(altered)
                self.assertEqual(altered["GbStride"], 4)
        for address, value in ((0xFF41, 136), (0xFF80, 1), (0xFFFF, 1), (0x104, 252), (0x101, 4)):
            old = m.mem[address]
            m.mem[address] = value
            for action in cycle.idle_stride():
                action.run(state)
            self.assertEqual(state["GbStride"], 4)
            m.mem[address] = old
        ref = deepcopy(state)
        for action in m.actions:
            action.run(ref)
        advance(m, 1)
        self.assertEqual(state, ref)
        self.assertEqual(state["GbStride"], 476)
        self.assertEqual(state["GbDot"], 404)
        advance(m, 1)
        self.assertEqual(state["GbStride"], 448)
        self.assertEqual(state["GbDot"], 396)

    def test_skip_requires_clocked_and_v20_compatible_st(self):
        with self.assertRaises(ValueError):
            Machine(bytes(32768), runtime=True, skip_idle=True)
        with self.assertRaises(ValueError):
            logix.project(bytes(32768), runtime=True, skip_idle=True)
        root = ET.fromstring(
            logix.project(bytes(32768), runtime=True, clocked=True, skip_idle=True)
        )
        text = "\n".join(x.text or "" for x in root.iter("Line"))
        self.assertNotIn("FLL(", text)
        self.assertIn("COP(GbZero[0],GbRaster[0],432);", text)
        self.assertGreaterEqual(int(root.find(".//Tag[@Name='GbZero']").attrib["Dimensions"]), 432)
        self.assertIn("GbMem[GbIdleAddr]", text)
        self.assertNotRegex(text, r"GbMem\[[^\]]*GbMem\[")

    def test_project_tags_and_constraints(self):
        rom = bytes(32768)
        with self.assertRaises(ValueError):
            logix.project(rom, clocked=True)
        with self.assertRaises(ValueError):
            logix.project(rom, runtime=True, clocked=True, hot_blocks=1)
        for linked in (False, True):
            root = ET.fromstring(
                logix.project(rom, runtime=True, clocked=True, rom_aot=linked, buffered=True)
            )
            tags = [tag.attrib["Name"] for tag in root.iter("Tag")]
            self.assertEqual(len(set(tags)), len(tags))
            self.assertTrue(set(cycle.TAGS).issubset(tags))
            self.assertEqual("GbEntry" in tags, linked)
            self.assertEqual(root.find(".//Tag[@Name='GbRaster']").attrib["Dimensions"], "432")
            self.assertTrue(
                any("GbRaster[" in line.text for line in root.iter("Line") if line.text)
            )

    @patch("plcgb.live.subprocess.Popen")
    def test_cip_palette_change_without_vram_change(self, popen):
        raw = bytearray(8358)
        raw[-6] = 0x91
        packets = io.BytesIO()
        for shade in (1, 2):
            packet = {
                "Command": 256 * shade,
                "Blocks": 1,
                "Scans": 1,
                "FrameUs": 1,
                "Changes": 0,
                "Requests": 10,
                "Full": False,
                "Video": base64.b64encode(raw).decode(),
                "Raster": [0x91] * 144 + [shade] * 144 + [0] * 144,
            }
            packets.write(json.dumps(packet).encode() + b"\n")
        packets.seek(0)
        popen.return_value.stdout = packets
        bridge = live.Bridge("lab", 0, bytes(32768), Path(__file__), clocked=True)
        try:
            self.assertIn("-clocked", popen.call_args.args[0])
            self.assertEqual(bridge.image[0], 1)
            bridge.exchange(b"0\n")
            self.assertEqual(bridge.image[0], 2)
        finally:
            bridge.close()
