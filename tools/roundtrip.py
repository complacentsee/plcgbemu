"""Optional acd_go v20 offline acceptance check for a freshly generated image."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from plcgb.logix import project
from plcgb.probe import pulse


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def validate(source, exported, rom, report):
    require(not report["warnings"], f"mint warnings: {report['warnings']}")
    require(report["counters"]["st-routines-compiled"]["n"] == 3, "missing ST compilation")
    require(not report["gaps_by_class"]["withheld"], "mint withheld content")

    def shape(root):
        return {
            t.get("Name"): (t.get("DataType"), t.get("Dimensions"), t.get("ExternalAccess"))
            for t in root.findall(".//Tag")
            if t.get("Name").startswith("Gb")
        }

    def logic(root):
        return {
            r.get("Name"): (
                r.get("Type"),
                [n.text.strip() for n in r.iter() if n.tag in ("Text", "Line")],
            )
            for r in root.findall(".//Routine")
        }

    require(shape(source) == shape(exported), "tag shape or access changed")
    require(logic(source) == logic(exported), "rung or ST source changed")
    raw = exported.find('.//Tag[@Name="GbRom"]/Data')
    require(raw is not None, "missing cartridge")
    # acd_go v0.7.524 exports the DINT array as raw little-endian bytes.
    require(
        bytes.fromhex(raw.text) == b"".join(b.to_bytes(4, "little") for b in rom),
        "cartridge bytes changed",
    )
    print("Verified tags, cartridge bytes, ladder and all three ST routines")
    print("Mint accounting:", report["gaps_by_class"])


def run(acd, rom):
    with TemporaryDirectory() as folder:
        path = Path(folder)
        src, dst = path / "Source.L5X", path / "Export.L5X"
        image, report = path / "Test.ACD", path / "counts.json"
        src.write_bytes(project(rom))
        subprocess.run([acd, "mint", "--counters-json", report, src, image], check=True)
        subprocess.run([acd, "convert", image, dst], check=True)
        validate(ET.parse(src), ET.parse(dst), rom, json.loads(report.read_text()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--acd", default="acd")
    cli.add_argument("--rom", type=Path)
    args = cli.parse_args()
    run(args.acd, args.rom.read_bytes() if args.rom else pulse())
