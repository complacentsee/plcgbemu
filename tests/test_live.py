import base64
import io
import json
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from xml.etree import ElementTree as ET

from plcgb import display, live, logix, viewer
from plcgb.probe import pulse


class PacketTests(unittest.TestCase):
    @patch("plcgb.live.Bridge.exchange")
    @patch("plcgb.live.subprocess.Popen")
    def test_fast_cip_is_opt_in(self, popen, exchange):
        for fast, table in ((False, False), (True, False), (False, True), (True, True)):
            rom = bytes(65536)
            bridge = live.Bridge(
                "lab", 0, rom, Path(__file__), fast_cip=fast, data_table=table
            )
            argv = popen.call_args.args[0]
            self.assertEqual("-fast-cip" in argv, fast)
            self.assertEqual("-data-table" in argv, table)
            self.assertEqual(popen.call_args.kwargs["start_new_session"], table)
            self.assertIn("-stream", argv)
            self.assertIn("-mbc1", argv)
            exchange.assert_called_with(rom)
            bridge.close()

    @patch("plcgb.live.Bridge.exchange")
    @patch("plcgb.live.subprocess.Popen")
    def test_buffered_bridge(self, popen, exchange):
        rom = bytes(32768)
        bridge = live.Bridge("lab", 0, rom, Path(__file__), buffered=True)
        self.assertIn("-buffered", popen.call_args.args[0])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        exchange.assert_called_with(rom)
        bridge.close()

    @patch("plcgb.live.pixels", wraps=display.pixels)
    @patch("plcgb.live.subprocess.Popen")
    def test_reuse_only_exact_display(self, popen, render):
        data = bytearray(8358)
        replies = io.BytesIO()
        for i in range(1, 4):
            if i == 3:
                data[0] = 1
            frame = {
                "Command": 256 * i, "Blocks": i, "Scans": 1, "FrameUs": 1,
                "Changes": 0, "Requests": 2, "Full": i == 1,
                "Video": base64.b64encode(data).decode(),
            }
            replies.write(json.dumps(frame).encode() + b"\n")
        replies.seek(0)
        popen.return_value.stdout = replies
        bridge = live.Bridge("lab", 0, bytes(32768), Path(__file__), buffered=True)
        try:
            bridge.exchange(b"0\n")
            self.assertEqual(render.call_count, 1)
            self.assertEqual(bridge.headers["Command"], 512)
            bridge.exchange(b"0\n")
            self.assertEqual(render.call_count, 2)
            self.assertEqual(bridge.headers["Blocks"], 3)
        finally:
            bridge.close()

    def test_display_memory(self):
        video = bytes(range(256)) * 32 + bytes([9]) * 160 + bytes([0x93, 1, 2, 3, 4, 5])
        ram = live.unpack(base64.b64encode(video))
        self.assertEqual(ram[0x8000:0xA000], video[:8192])
        self.assertEqual(ram[0xFE00:0xFEA0], bytes([9]) * 160)
        self.assertEqual(ram[0xFF40:0xFF4A], bytes([0x93, 0, 1, 2, 0, 0, 0, 3, 4, 5]))
        self.assertEqual(ram[:0x8000], bytes(32768))
        with self.assertRaises(ValueError):
            live.unpack(base64.b64encode(video[:-1]))

    def test_window_extension_requires_both_coordinates(self):
        raw = bytearray(8358)
        raw[-6] = 0xE1
        with self.assertRaises(ValueError):
            live.unpack(base64.b64encode(raw))
        mem = live.unpack(base64.b64encode(raw + bytes([100,4])))
        self.assertEqual(mem[0xFF4A:0xFF4C], bytes([100,4]))
        raw[-6] = 0x81
        with self.assertRaises(ValueError):
            live.unpack(base64.b64encode(raw + bytes(2)))

    def test_video_output(self):
        project = ET.fromstring(logix.project(pulse()))
        video = project.find('.//Tag[@Name="GbVideo"]')
        self.assertEqual(video.get("ExternalAccess"), "Read Only")
        self.assertEqual(video.get("Dimensions"), "105")
        scheduler = logix.main()
        self.assertLess(scheduler.index("GbVideo[0] := 0;"), scheduler.index("JSR(ExecuteBlock"))
        self.assertLess(
            scheduler.index("GbVideo[104] := GbRequest;"),
            scheduler.index("GbVideo[0] := GbRequest;"),
        )
        self.assertIn("GbNext = -1", scheduler)
        code = "\n".join(l.text for l in project.findall('.//Routine[@Name="ExecuteBlock"]//Line'))
        self.assertIn("(GbAddr * 256) + GbMem[GbAddr]", code)
        self.assertIn("(65025 * 256) + GbMem[65025]", code)
        self.assertNotIn("(49152 * 256)", code)
        self.assertIn("IF GbCursor < 104 THEN", code)

    def test_cache_tracks_display_changes(self):
        ram = bytearray(65536)
        ram[0xFF40] = 0x91
        ram[0xFF47] = 0xE4
        self.assertEqual(display.pixels(ram)[0], 0)
        ram[0x8000] = 128
        self.assertEqual(display.pixels(ram)[0], 1)
        ram[0xFF47] = 0xFC
        self.assertEqual(display.pixels(ram)[0], 3)
        ram[0xFF43] = 1
        self.assertEqual(display.pixels(ram)[0], 0)


class LocalBridge:
    def __init__(self):
        self.headers = {"Command": 513}
        self.inputs = []

    def snapshot(self, key=None):
        if key is not None:
            self.inputs.append(key)
            self.headers["Command"] = 256 if key == -1 else 768 + key
        return bytes(160 * 144), self.headers


class ViewerTests(unittest.TestCase):
    def test_live_requests_reuse_connection_and_check_each_command(self):
        bridge = LocalBridge()
        with viewer.server(None, 0, bridge=bridge) as srv:
            thread = Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            client = HTTPConnection(srv.host, timeout=3)
            try:
                client.connect()
                sock = client.sock
                headers = {"Origin": "http://" + srv.host, "If-Match": "513"}
                for path in ("/snapshot", "/step"):
                    client.request("POST", path, b"\x02", headers)
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(len(response.read()), 160 * 144)
                    self.assertIs(client.sock, sock)
                client.request("POST", "/step", b"\x01", headers)
                response = client.getresponse()
                self.assertEqual(response.status, 409)
                response.read()
                self.assertEqual(bridge.inputs, [2])
            finally:
                client.close()
                srv.shutdown()
                thread.join()

    @patch("plcgb.viewer.Machine", side_effect=AssertionError("live mode ran the model"))
    def test_authorized_single_step(self, _machine):
        bridge = LocalBridge()
        with viewer.server(None, 0, bridge=bridge) as srv:
            thread = Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:

                def request(path, match=None, local=True):
                    c = HTTPConnection(srv.host, timeout=3)
                    headers = {"Origin": "http://" + srv.host} if local else {}
                    if match is not None:
                        headers["If-Match"] = str(match)
                    c.request("POST", path, b"\x02", headers)
                    response = c.getresponse()
                    data = response.read()
                    c.close()
                    if response.status == 200:
                        self.assertEqual(len(data), 160 * 144)
                        self.assertEqual(
                            response.getheader("Command"), str(bridge.headers["Command"])
                        )
                    return response.status

                self.assertEqual(request("/snapshot"), 200)
                self.assertEqual(request("/step", 513, False), 403)
                self.assertEqual(request("/reset"), 409)
                self.assertEqual(bridge.inputs, [])
                self.assertEqual(request("/step", 513), 200)
                self.assertEqual(request("/step", 513), 409)
                self.assertEqual(request("/reset", 770), 200)
                self.assertEqual(bridge.inputs, [2, -1])
            finally:
                srv.shutdown()
                thread.join()
