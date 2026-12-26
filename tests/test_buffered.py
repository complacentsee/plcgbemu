import unittest
from xml.etree import ElementTree as ET

from plcgb import buffered, logix
from plcgb.ir import CopyOam
from plcgb.probe import pulse


class BufferedTests(unittest.TestCase):
    def test_revisions(self):
        for address, name in (
            (0x8000, "GbTiles"), (0x97FF, "GbTiles"), (0x9800, "GbMapA"),
            (0x9BFF, "GbMapA"), (0x9C00, "GbMapB"), (0x9FFF, "GbMapB")
        ):
            self.assertEqual(list(buffered.record("", address)), [f"{name} := GbRequest;"])
        for address in (0x7FFF, 0xA000, 0xFE01, 0xFF40, "GbSP"):
            self.assertEqual(list(buffered.record("", address)), [])
        self.assertIn("IF (GbWrite AND 57344) = 32768 THEN", list(buffered.record("", "GbWrite")))

    def test_dma(self):
        for banked in (False, True):
            dma = CopyOam("GbA", banked)
            lines = list(dma.st("", buffered.record, bulk_dma=True))
            source = "GbRom[(GbAddr + GbOffset)]" if banked else "GbMem[GbAddr]"
            self.assertEqual(lines, ["GbAddr := GbA * 256;", f"COP({source},GbMem[65024],160);"])
            self.assertIn("WHILE GbTmp < 65184 DO", list(dma.st("", logix.record_video)))

    def test_signed_word_packing(self):
        # 0x80 in the high byte produced a minor arithmetic event on an L61.
        code = buffered.pack("GbVideo", 65024, 10, 40)
        self.assertIn("(GbMem[GbSource + 3] AND 127) * 16777216", code)
        self.assertIn("IF GbMem[GbSource + 3] >= 128 THEN", code)
        self.assertIn("GbVideo[GbDest] := GbVideo[GbDest] OR 16#80000000;", code)
        for high in range(256):
            for low in (0, 0x010203, 0xFFFFFF):
                arithmetic = low + (high & 127) * 16777216
                self.assertLess(arithmetic, 1 << 31)
                word = arithmetic | (0x80000000 if high >= 128 else 0)
                self.assertEqual(word.to_bytes(4, "little"), low.to_bytes(3, "little") + bytes([high]))

    def test_project(self):
        for runtime in (True, False):
            tree = ET.fromstring(logix.project(pulse(), runtime=runtime, buffered=True))
            tags = {t.get("Name"): t for t in tree.findall("Controller/Tags/Tag")}
            for name, size in (("GbMaps", "512"), ("GbVideo", "210")):
                self.assertEqual(tags[name].get("Dimensions"), size)
                self.assertEqual(tags[name].get("ExternalAccess"), "Read Only")
            code = "\n".join(line.text for line in tree.iter("Line"))
            self.assertNotIn("GbCursor := GbCursor + 1", code)
            for i in (1, 106):
                self.assertIn(f"GbVideo[{i}] := 47002;", code)
            self.assertIn("GbCursor := 105;", code)
            self.assertIn("GbStop := 65184;", code)
            self.assertIn("GbStop := 40960;", code)
            self.assertLess(code.index("GbVideo[GbCursor + 104] := 0;"), code.index("JSR(ExecuteBlock"))
            self.assertLess(code.index("GbVideo[GbDest] :="), code.index("GbFrameUs := ("))
            self.assertLess(code.index("GbVideo[GbCursor + 104] := GbRequest;"),
                            code.index("GbVideo[GbCursor] := GbRequest;"))
            if runtime:
                self.assertIn("COP(GbMem[GbAddr],GbMem[65024],160);", code)
                self.assertNotIn("WHILE GbTmp < 65184", code)

    def test_clocked_raster_bands(self):
        # Reuse the same storage across commands. Include the final row,
        # a window that stops and resumes and independent palette changes.
        state = dict.fromkeys(buffered.BAND_LOCALS, 0)
        state.update(GbMem=bytearray(65536), GbRaster=[0] * 432, GbBands=[-1] * buffered.BAND_WORDS)
        state["GbMem"][0xFF4A:0xFF4C] = bytes((145, 255))
        actions = buffered.bands()

        def publish(cmd, rows, count):
            state.update(GbRequest=cmd, GbRaster=[n for plane in zip(*rows) for n in plane])
            for action in actions:
                action.run(state)
            words = state["GbBands"]
            self.assertEqual(words[:4], [cmd, count, 145, 255])
            self.assertEqual(words[-1], cmd)
            decoded = []
            for i in range(count):
                start, scroll, palette, window = words[4 + 4 * i : 8 + 4 * i]
                self.assertEqual(start, len(decoded))
                end = words[8 + 4 * i] if i + 1 < count else 144
                for y in range(start, end):
                    decoded.append((scroll, palette, window + (y - start) * 256 if window else 0))
            if count:
                self.assertEqual(decoded, rows)

        base = [(0, 0, 0)] * 144
        publish(256, base, 1)
        rows = [(1, 0xFFFFFF, 0x10007 + y * 256) for y in range(144)]
        publish(512, rows, 1)
        rows[78] = (1, 0xFFFFFF, 0)
        rows[143] = (1, 2, 0x18F07)
        publish(768, rows, 4)
        for n in (buffered.MAX_BANDS, buffered.MAX_BANDS + 1):
            rows = [(min(y, n - 1), 2, 0) for y in range(144)]
            publish(256 * n, rows, n if n <= buffered.MAX_BANDS else 0)
        publish(4096, base, 1)

    def test_band_publication_order(self):
        root = ET.fromstring(logix.project(pulse(), runtime=True, buffered=True, clocked=True))
        tag = root.find(".//Tag[@Name='GbBands']")
        self.assertEqual(tag.get("ExternalAccess"), "Read Only")
        self.assertEqual(int(tag.get("Dimensions")), buffered.BAND_WORDS)
        text = "\n".join(line.text for line in root.iter("Line"))
        for index in (1, 106):
            self.assertIn(f"GbVideo[{index}] := 47003;", text)
        self.assertLess(text.index("GbBands[0] := 0;"), text.index("GbBands[0] := GbRequest;"))
        self.assertLess(text.index("GbBands[0] := GbRequest;"), text.index("GbFrameUs := ("))
        self.assertLess(text.index("GbBands[0] := GbRequest;"), text.index("GbDone := GbRequest;"))
