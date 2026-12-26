import base64
import json
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from plcgb import decode, logix
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from plcgb.target import DEFAULT, Schedule, load
from tools.live_trace import trace


class ProfileTests(unittest.TestCase):
    def test_metadata_and_limits(self):
        for path in Path("profiles").glob("*.json"):
            with self.subTest(path=path):
                target = load(path)
                tree = ET.fromstring(logix.project(pulse(), target))
                self.assertEqual(tree.get("SoftwareRevision"), target.software_revision)
                controller = tree.find("Controller")
                self.assertEqual(controller.get("ProcessorType"), target.processor)
                self.assertEqual(controller.get("MajorRev"), target.major_revision)
                self.assertEqual(controller.get("MinorRev"), str(target.minor_revision))
                self.assertEqual(controller.get("TimeSlice"), str(target.time_slice))
                self.assertEqual(controller.get("ShareUnusedTimeSlice"), "1")
                scheduler = "\n".join(
                    x.text for x in tree.findall('.//Routine[@Name="StepScan"]//Line')
                )
                self.assertIn(f"GbInit := GbInit + {target.schedule.init_words};", scheduler)
                execute = "\n".join(
                    x.text for x in tree.findall('.//Routine[@Name="ExecuteBlock"]//Line')
                )
                self.assertIn(f"GbCount < {target.schedule.blocks_per_scan}", execute)
                self.assertIn(f"GbScans >= {target.schedule.max_scans}", scheduler)

    def test_live_profile_only_changes_overhead(self):
        live = load(Path("profiles/l61-v20-live.json"))
        self.assertEqual(DEFAULT.time_slice, 20)
        self.assertEqual(live.time_slice, 50)
        self.assertEqual(live.schedule, DEFAULT.schedule)
        for runtime in (False, True):
            default = logix.project(pulse(), runtime=runtime)
            self.assertEqual(
                logix.project(pulse(), live, runtime=runtime),
                default.replace(b' TimeSlice="20"', b' TimeSlice="50"'),
            )

    def test_reject_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "p.json"
            for change in (
                {"processor": "!!!"},
                {"software_revision": "19"},
                {"minor_revision": True},
                {"extra": 1},
                {"time_slice": True},
                {"time_slice": "50"},
                {"time_slice": 0},
                {"time_slice": 100},
                {"schedule": {"init_words": 129}},
                {"schedule": {"max_scans": 0}},
                {"schedule": {"blocks_per_scan": 65}},
                {"schedule": {"block_per_scan": 2}},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    file.write_text(
                        json.dumps(
                            {
                                "processor": "1756-L61",
                                "software_revision": "20.01",
                                "minor_revision": 11,
                            }
                            | change
                        )
                    )
                    load(file)

    def test_scan_changes_preserve_results(self):
        a, b = Machine(pulse()), Machine(pulse(), Schedule(blocks_per_scan=1))
        for keys in (0, 1, 0, 2):
            a.frame(keys)
            b.frame(keys)
            self.assertEqual(a.state, b.state)
            self.assertEqual(b.scans, a.blocks)
            self.assertLess(a.scans, b.scans)
        with self.assertRaisesRegex(RuntimeError, "scan limit"):
            Machine(pulse(), Schedule(1, 1)).frame()

    def test_checkpoints(self):
        header, *requests = trace(pulse(), "R.L", 2, Schedule(blocks_per_scan=1))
        self.assertEqual(base64.b64decode(header["ROM"]), pulse())
        self.assertEqual([f["Command"] for f in requests], [256, 513, 768, 1026])
        self.assertEqual(
            [sum(len(base64.b64decode(s["Data"])) for s in f["Ranges"]) for f in requests],
            [16550, 176, 16550, 16550],
        )
        self.assertTrue(all(f["Blocks"] == f["Scans"] for f in requests))

    def test_different_ly_wait_encodings(self):
        for load_op in ("fa 44 ff", "f0 44"):
            prefix = bytes.fromhex(load_op + " fe 90")
            for absolute, relative, expected in [
                (0xDA, 0x38, decode.ENTER_BLANK),
                (0xD2, 0x30, decode.LEAVE_BLANK),
            ]:
                for jump in (bytes([absolute, 0x50, 1]), bytes([relative, 254 - len(prefix)])):
                    op = decode.decode(cartridge(prefix + jump), 0x150)
                    self.assertEqual((op.op, op.size), (expected, len(prefix + jump)))
            op = decode.decode(cartridge(prefix + bytes([0x38, 255 - len(prefix)])), 0x150)
            self.assertNotIn(op.op, (decode.ENTER_BLANK, decode.LEAVE_BLANK))
