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
    routines = source.findall('.//Routine[@Type="ST"]')
    names = {r.get("Name") for r in routines}
    require({"BeginRun", "StepScan", "ExecuteBlock"} <= names, "missing runtime routine")
    require(report["counters"]["st-routines-compiled"]["n"] == len(routines), "missing ST compilation")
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
    preloaded = source.find('.//Tag[@Name="GbRom"]') is None
    name = "GbMem" if preloaded else "GbRom"
    raw = exported.find(f'.//Tag[@Name="{name}"]/Data')
    expected = bytes(rom) + bytes(32768) if preloaded else rom
    require(raw is not None, "missing cartridge")
    # acd_go v0.7.524 exports the DINT array as raw little-endian bytes.
    require(
        bytes.fromhex(raw.text) == b"".join(b.to_bytes(4, "little") for b in expected),
        "cartridge bytes changed",
    )
    for name in (
        "GbEntry", "GbPlan", "GbTiming", "GbUnused", "GbStackOps", "GbTileBits",
        "GbCoverY", "GbCoverLine",
    ):
        tag = source.find(f'.//Tag[@Name="{name}"]')
        if tag is not None:
            words = [int(x.get("Value")) for x in tag.iter("Element")]
            data = exported.find(f'.//Tag[@Name="{name}"]/Data')
            require(
                len(words) == int(tag.get("Dimensions"))
                and data is not None
                and bytes.fromhex(data.text) == b"".join(w.to_bytes(4, "little") for w in words),
                f"compiled table {name} changed",
            )
    print("Verified tags, cartridge bytes, ladder and all ST routines")
    print("Mint accounting:", report["gaps_by_class"])


def run(
    acd, rom, target=DEFAULT, *, eager_flags=False, runtime=False,
    hot_blocks=0, buttons=b"", rom_aot=False, buffered=False, clocked=False, skip_idle=False,
):
    with TemporaryDirectory() as folder:
        path = Path(folder)
        src, dst = path / "Source.L5X", path / "Export.L5X"
        image, report = path / "Test.ACD", path / "counts.json"
        src.write_bytes(
            project(
                rom,
                target,
                eager_flags=eager_flags,
                runtime=runtime,
                hot_blocks=hot_blocks,
                buttons=buttons,
                rom_aot=rom_aot,
                buffered=buffered,
                clocked=clocked,
                skip_idle=skip_idle,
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
    cli.add_argument(
        "--skip-idle", action="store_true", help="coalesce unobservable clocked idle intervals"
    )
    cli.add_argument("--clocked", action="store_true")
    cli.add_argument("--runtime", action="store_true")
    cli.add_argument("--hot-blocks", type=int, default=0)
    add_inputs(cli, default="..RRRRLL")
    cli.add_argument(
        "--rom-aot", action="store_true",
        help="compile every ROM entry to shared ST bodies, including computed jump targets",
    )
    cli.add_argument("--buffered", action="store_true", help="check alternating packed display pages")
    args = cli.parse_args()
    if args.skip_idle and not args.clocked:
        cli.error("--skip-idle requires offline --clocked")
    if args.clocked and not args.runtime:
        cli.error("--clocked requires --runtime")
    if args.clocked and args.hot_blocks and not (args.rom_aot and args.skip_idle):
        cli.error("clocked hot blocks require --rom-aot and --skip-idle")
    if args.rom_aot and not args.runtime:
        cli.error("--rom-aot requires --runtime")
    if args.hot_blocks and not args.runtime:
        cli.error("--hot-blocks requires --runtime")
    if args.runtime and args.compare_flags:
        cli.error("runtime always computes all flags")
    target = load(args.profile)
    rom = args.rom.read_bytes() if args.rom else pulse()
    result = {
        "runtime" if args.runtime else "default": run(
            args.acd,
            rom,
            target,
            runtime=args.runtime,
            rom_aot=args.rom_aot,
            hot_blocks=args.hot_blocks,
            buffered=args.buffered,
            clocked=args.clocked,
            skip_idle=args.skip_idle,
            buttons=inputs(args) if args.hot_blocks else b"",
        )
    }
    if args.compare_flags:
        result["eager"] = run(args.acd, rom, target, eager_flags=True, buffered=args.buffered)
    print(json.dumps(result, sort_keys=True))
