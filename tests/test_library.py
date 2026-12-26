import unittest
from http.client import HTTPConnection
from threading import Thread

from plcgb import viewer
from plcgb.probe import cartridge
from plcgb.target import Schedule
from tools.homebrew import schedule_for


class LibraryTests(unittest.TestCase):
    def test_picker_uses_only_registered_routes_and_per_game_reset(self):
        # Show a dark screen only when Start is set on the reset request.
        rom = cartridge(bytes.fromhex("3e 10 e0 00 f0 00 cb 5f 20 04 3e ff e0 47 76"))
        games = {
            "first": viewer.Cartridge("Game <one>", "test & hint", rom, Schedule()),
            "other": viewer.Cartridge("Game two", "test", rom, Schedule(), 128),
        }
        with viewer.server(None, 0, games=games) as srv:
            worker = Thread(target=srv.serve_forever, daemon=True)
            worker.start()
            try:

                def request(path, method="POST", status=200):
                    c = HTTPConnection(srv.host, timeout=4)
                    try:
                        c.request(
                            method,
                            path,
                            b"\x00" if method == "POST" else None,
                            {"Origin": "http://" + srv.host},
                        )
                        res = c.getresponse()
                        self.assertEqual(res.status, status)
                        return res.read()
                    finally:
                        c.close()

                page = request("/", "GET")
                self.assertIn(b"Game &lt;one&gt;", page)
                self.assertIn(b"test &amp; hint", page)
                self.assertNotIn(rom, page)
                request("/game/missing", "GET", 404)
                request("/game/first/snapshot", status=400)
                request("/game/first/step", status=409)
                self.assertEqual(request("/game/first/reset"), bytes(160 * 144))
                self.assertEqual(request("/game/other/reset"), bytes([3]) * (160 * 144))
                self.assertEqual(request("/game/first/reset"), bytes(160 * 144))
            finally:
                srv.shutdown()
                worker.join()

    def test_library_is_offline_only(self):
        for kwargs in ({"games": {}}, {"games": {"x": None}, "bridge": object()}):
            with self.assertRaises(ValueError):
                viewer.server(None, 0, **kwargs)
        self.assertEqual(schedule_for("GB-BUGS").max_scans, 1280)
        self.assertEqual(schedule_for("gb-pong"), Schedule())
