import unittest
from http.client import HTTPConnection
from threading import Thread
from xml.etree import ElementTree as ET

from plcgb import display, logix, viewer
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT


class LogixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.xml = ET.fromstring(logix.project(pulse()))

    def test_memory_layout_and_access(self):
        tags = {t.get("Name"): t for t in self.xml.findall(".//Tag")}
        self.assertEqual(
            [k for k, v in tags.items() if v.get("ExternalAccess") == "Read/Write"], ["GbCommand"]
        )
        self.assertEqual(tags["GbMem"].get("Dimensions"), "65536")
        self.assertEqual(tags["GbMem"].get("ExternalAccess"), "Read Only")
        self.assertEqual(tags["GbRom"].get("Dimensions"), "32768")
        self.assertEqual(tags["GbRom"].get("ExternalAccess"), "None")
        self.assertEqual(bytes(int(e.get("Value")) for e in tags["GbRom"].iter("Element")), pulse())

    def test_controller_shape(self):
        self.assertEqual(self.xml.find("Controller").get("ProcessorType"), "1756-L61")
        self.assertEqual(self.xml.find(".//Task").get("Watchdog"), "500")
        self.assertEqual(
            [e.text for e in self.xml.iter("Text")],
            ["XIC(S:FS)JSR(BeginRun,0);", "JSR(StepScan,0);"],
        )
        self.assertEqual(self.xml.findall(".//Module"), [])
        execute = "\n".join(
            line.text for line in self.xml.findall('.//Routine[@Name="ExecuteBlock"]//Line')
        )
        self.assertIn(f"GbCount < {DEFAULT.schedule.blocks_per_scan}", execute)
        self.assertIn("(GbYield = 0) AND (GbFault = 0)", execute)
        self.assertLess(execute.index("GbFaultPC := GbPC"), execute.index("CASE GbPC"))
        self.assertLess(execute.index("END_CASE;"), execute.index("GbCount := GbCount + 1;"))
        self.assertLess(execute.index("GbCount := GbCount + 1;"), execute.index("END_WHILE;"))
        self.assertNotIn("JSR(", execute)
        self.assertEqual(logix.main().count("JSR(ExecuteBlock"), 1)
        self.assertIn(f"GbScans >= {DEFAULT.schedule.max_scans}", logix.main())
        self.assertLess(logix.main().index("GbDone := 0;"), logix.main().index("JSR(ExecuteBlock"))
        self.assertLess(
            logix.main().index("JSR(ExecuteBlock"), logix.main().index("GbDone := GbRequest;")
        )

    def test_one_dispatch_label_per_block(self):
        labels = [
            int(line.text.strip()[:-1])
            for line in self.xml.findall('.//Routine[@Name="ExecuteBlock"]//Line')
            if line.text.strip().endswith(":")
        ]
        self.assertEqual(labels, list(Machine(pulse()).code))


class DisplayTests(unittest.TestCase):
    def test_signed_background_and_object_priority(self):
        m = bytearray(65536)
        m[0xFF40], m[0xFF47], m[0xFF48] = 0x83, 0xE4, 0xE4
        m[0x9000] = 0x80
        m[0x8001] = 0xC0
        m[0xFE00:0xFE04] = bytes([16, 8, 0, 128])
        self.assertEqual(display.pixels(m)[:3], bytes([1, 2, 0]))
        m[0xFE03] = 32
        self.assertEqual(display.pixels(m)[:8], bytes([1, 0, 0, 0, 0, 0, 2, 2]))

    def test_scroll_wrap_and_tile_changes(self):
        m = bytearray(65536)
        m[0xFF40], m[0xFF47] = 0x99, 0xE4
        m[0xFF42] = m[0xFF43] = 255
        m[0x9FFF], m[0x9FE0], m[0x9C1F], m[0x9C00] = 1, 2, 3, 4
        m[0x801E], m[0x802F] = 1, 128
        m[0x8030], m[0x8031] = 1, 1
        frame = display.pixels(m)
        self.assertEqual(frame[:2], bytes([1, 2]))
        self.assertEqual(frame[160:162], bytes([3, 0]))
        m[0x8040] = 128
        self.assertEqual(display.pixels(m)[161], 1)

    def test_clipped_objects_still_use_line_slots(self):
        m = bytearray(65536)
        m[0xFF40], m[0xFF48] = 0x82, 0xE4
        m[0x8000] = 128
        for i in range(11):
            m[0xFE00 + i * 4] = 16
        m[0xFE00 + 10 * 4 + 1] = 8
        self.assertEqual(display.pixels(m)[0], 0)
        m[0xFE00] = 0
        self.assertEqual(display.pixels(m)[0], 1)

    def test_window_map_coordinates_clipping_and_priority(self):
        m = bytearray(65536)
        m[0xFF40], m[0xFF47], m[0xFF48] = 0xF3, 0xE4, 0xE4
        m[0xFF42], m[0xFF43] = 31, 15
        m[0xFF4A], m[0xFF4B] = 1, 8
        m[0x9C00], m[0x8010] = 1, 0x81
        self.assertEqual(display.pixels(m)[160:169], bytes([0,1,0,0,0,0,0,0,1]))
        m[0xFF4B] = 0
        self.assertEqual(display.pixels(m)[160], 1)
        m[0xFF4B] = 166
        self.assertEqual(display.pixels(m)[319], 1)
        m[0xFF4B] = 167
        self.assertFalse(any(display.pixels(m)))
        m[0xFF4B] = 7
        m[0x8021] = 0xC0
        m[0xFE00:0xFE04] = bytes([17,8,2,128])
        self.assertEqual(display.pixels(m)[160:162], bytes([1,2]))
        m[0xFF40] &= ~1
        self.assertEqual(display.pixels(m)[160:162], bytes([2,2]))

    def test_tall_objects_even_tile_flip_and_clipping(self):
        m = bytearray(65536)
        m[0xFF40], m[0xFF48] = 0x86, 0xE4
        m[0x8FE0], m[0x8FFF] = 0x80, 0x80
        m[0xFE00:0xFE04] = bytes([16, 8, 255, 0])
        frame = display.pixels(m)
        self.assertEqual((frame[0], frame[15 * 160]), (1, 2))
        m[0xFE03] = 0x60
        frame = display.pixels(m)
        self.assertEqual((frame[7], frame[15 * 160 + 7]), (2, 1))
        m[0xFE00] = 1
        self.assertEqual(display.pixels(m)[7], 1)


class ViewerTests(unittest.TestCase):
    def test_local_preview(self):
        with viewer.server(pulse(), 0) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = HTTPConnection(server.host, timeout=3)
            try:
                client.request("GET", "/")
                page = client.getresponse()
                self.assertEqual(page.status, 200)
                self.assertIn(b"OFFLINE MODEL", page.read())
                client.request("POST", "/step", b"\x01")
                reply = client.getresponse()
                self.assertEqual(reply.status, 403)
                reply.read()
                frames = []
                for path, key in [("/reset", 0), ("/step", 1), ("/step", 2)]:
                    client.request("POST", path, bytes([key]), {"Origin": "http://" + server.host})
                    reply = client.getresponse()
                    self.assertEqual(reply.status, 200)
                    self.assertEqual(reply.getheader("Scans"), "1")
                    frames.append(reply.read())
                self.assertEqual(len(frames[0]), 160 * 144)
                self.assertNotEqual(frames[0], frames[1])
                self.assertEqual(frames[0], frames[2])
            finally:
                client.close()
                server.shutdown()
                thread.join()
