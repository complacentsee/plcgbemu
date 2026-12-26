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


def machine(code="", *, linked=False):
    rom = bytearray(32768)
    code = bytes.fromhex(code)
    rom[256 : 256 + len(code)] = code
    return Machine(rom, runtime=True, rom_aot=linked, clocked=True)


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
