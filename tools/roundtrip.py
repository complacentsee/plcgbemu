"""Optional acd_go offline acceptance check for a freshly generated image."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from plcgb.buttons import add_inputs, inputs
from plcgb.logix import project
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def validate(source, exported, rom, report):
    require(not report["warnings"], f"mint warnings: {report['warnings']}")
    require(report["counters"]["st-routines-compiled"]["n"] == 3, "missing ST compilation")
    require(not report["gaps_by_class"]["withheld"], "mint withheld content")

    for attr in ("ProcessorType", "MajorRev", "MinorRev", "TimeSlice", "ShareUnusedTimeSlice"):
        require(
            source.find("Controller").get(attr) == exported.find("Controller").get(attr),
            f"controller {attr} changed",
        )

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


def run(acd, rom, target=DEFAULT, *, eager_flags=False, runtime=False, hot_blocks=0, buttons=b""):
    with TemporaryDirectory() as folder:
        path = Path(folder)
        src, dst = path / "Source.L5X", path / "Export.L5X"
        image, report = path / "Test.ACD", path / "counts.json"
        src.write_bytes(
            project(
                rom, target, eager_flags=eager_flags, runtime=runtime,
                hot_blocks=hot_blocks, buttons=buttons,
            )
        )
        subprocess.run([acd, "mint", "--counters-json", report, src, image], check=True)
        subprocess.run([acd, "convert", image, dst], check=True)
        counts = json.loads(report.read_text())
        validate(ET.parse(src), ET.parse(dst), rom, counts)
        refs = json.loads(subprocess.check_output([acd, "refcheck", image, "--json"]))
        require(refs["dangling_refs"] == 0, "dangling ACD references")
        fields = (
            "st-instructions-compiled",
            "st-operands-mangled",
            "st-expression-bitwise-short-family",
        )
        return {
            "acd_bytes": image.stat().st_size,
            "dangling_refs": refs["dangling_refs"],
            **{name: counts["counters"][name]["n"] for name in fields},
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--acd", default="acd")
    cli.add_argument("--rom", type=Path)
    cli.add_argument("--profile", type=Path)
    cli.add_argument(
        "--compare-flags",
        action="store_true",
        help="also compile all N/H writes and compare acd_go counters",
    )
    cli.add_argument("--runtime", action="store_true")
    cli.add_argument("--hot-blocks", type=int, default=0)
    add_inputs(cli, default="..RRRRLL")
    args = cli.parse_args()
    if args.hot_blocks and not args.runtime:
        cli.error("--hot-blocks requires --runtime")
    if args.runtime and args.compare_flags:
        cli.error("runtime always computes all flags")
    target = load(args.profile)
    rom = args.rom.read_bytes() if args.rom else pulse()
    result = {
        "runtime" if args.runtime else "default": run(
            args.acd, rom, target, runtime=args.runtime,
            hot_blocks=args.hot_blocks, buttons=inputs(args) if args.hot_blocks else b"",
        )
    }
    if args.compare_flags:
        result["eager"] = run(args.acd, rom, target, eager_flags=True)
    print(json.dumps(result, sort_keys=True))
