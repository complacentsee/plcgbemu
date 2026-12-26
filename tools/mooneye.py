"""Run the DMG A/B/C subset of a pinned Mooneye archive without modifying the ROMs."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from plcgb.clockcode import train
from plcgb.decode import Unsupported
from plcgb.model import Machine
from plcgb.target import Schedule

ARCHIVE = "mts-20240926-1737-443f6e1"
DIGEST = "5cf50314cd3d42ec8f423b0a71b9ab6dbfad2386d8d88f03687af1b5b5baba71"
BASELINE = Path(__file__).with_name("mooneye.json")
LIMIT = 262144
PASS = (3, 5, 8, 13, 21, 34)
FAIL = (66,) * 6


def selected(name):
    # Unqualified acceptance tests apply to all models. In this release
    # G includes the DMG family. Exclude DMG0 and other hardware revisions.
    suffix = Path(name).stem.partition("-")[2]
    return suffix in ("", "GS", "dmgABC", "dmgABCmgb")


def cartridges(data):
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError(f"expected unmodified {ARCHIVE}.zip")
    prefix = ARCHIVE + "/acceptance/"
    with ZipFile(BytesIO(data)) as archive:
        for path in sorted(archive.namelist()):
            if path.startswith(prefix) and path.endswith(".gb") and selected(path):
                yield path[len(prefix) : -3], archive.read(path)


class Result(Exception):
    """Stop at a test ROM breakpoint before the serial transfer begins."""


def run(rom, *, rom_aot=False, clocked=False, skip_idle=False, hot_blocks=0):
    count = 0

    def observe(state):
        nonlocal count
        if count >= LIMIT * (32 if clocked else 1):
            raise Result("timeout")
        count += 1
        if clocked and (state["GbWait"] or state["GbTicks"]):
            return
        pc = state["GbPC"]
        if not state["GbHalted"] and pc < len(rom) and rom[pc] == 0x40:
            signature = tuple(state["Gb" + r] for r in "BCDEHL")
            if signature in (PASS, FAIL):
                raise Result("pass" if signature == PASS else "fail")

    try:
        schedule = Schedule(16, 2048)
        starts, visits = train(rom, schedule, bytes(7), hot_blocks)
        machine = Machine(
            rom,
            schedule,
            clock_blocks=starts,
            clock_visits=visits,
            runtime=True,
            rom_aot=rom_aot,
            clocked=clocked,
            skip_idle=skip_idle,
        )
    except Unsupported:
        return "unsupported", 0
    try:
        for _ in range(512 if clocked else 64):
            machine.frame(on_step=observe)
        return "timeout", count
    except Result as result:
        return str(result), count
    except RuntimeError:
        fault = machine.state["GbFault"]
        if not fault:
            raise
        return ("timeout" if fault == 5 else f"fault {fault}"), count


# dmg-acid2 v1.0 and the official reference-dmg.png decoded to 160x144
# row-major shade indices (0 = white). This is separate from Mooneye.
ACID_ROM = "464e14b7d42e7feea0b7ede42be7071dc88913f75b9ffa444299424b63d1dff1"
ACID_FRAME = "f844ea760a6f1fe137f7f992c7ab1c72d34c7fcd3a807b4174a78eb04a32a458"


def acid2(rom, *, rom_aot=False, clocked=False, skip_idle=False, hot_blocks=0):
    if sha256(rom).hexdigest() != ACID_ROM:
        raise ValueError("expected dmg-acid2 v1.0")
    starts, visits = train(rom, Schedule(), bytes(7), hot_blocks)
    machine = Machine(
        rom,
        runtime=True,
        rom_aot=rom_aot,
        clocked=clocked,
        skip_idle=skip_idle,
        clock_blocks=starts,
        clock_visits=visits,
    )
    for _ in range(64):
        try:
            machine.frame()
        except RuntimeError as error:
            return str(error)
        if sha256(machine.pixels()).hexdigest() == ACID_FRAME:
            return "pass"
    return "no matching snapshot"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "--skip-idle", action="store_true", help="coalesce unobservable clocked idle intervals"
    )
    parser.add_argument("--clocked", action="store_true", help="test the M-cycle execution path")
    parser.add_argument(
        "--hot-blocks",
        type=int,
        default=0,
        help="also test clocked blocks trained on eight updates",
    )
    parser.add_argument("--report", type=Path, help="write the observed results to JSON")
    parser.add_argument("--strict", action="store_true", help="require every ROM to pass")
    parser.add_argument(
        "--acid2", type=Path, help="also compare a local dmg-acid2 v1.0 with the DMG reference"
    )
    args = parser.parse_args()
    if args.skip_idle and not args.clocked:
        parser.error("--skip-idle requires offline --clocked")
    if args.hot_blocks and not args.skip_idle:
        parser.error("--hot-blocks requires --clocked --skip-idle")
    result = {}
    mismatch = []
    for name, rom in cartridges(args.archive.read_bytes()):
        runtime = run(rom, clocked=args.clocked, skip_idle=args.skip_idle)
        compiled = run(rom, rom_aot=True, clocked=args.clocked, skip_idle=args.skip_idle)
        # Ordinary dispatch counts must agree. A block can dispatch several
        # instructions, so compare its acceptance signature independently.
        if args.hot_blocks:
            hot, _ = run(
                rom, rom_aot=True, clocked=True, skip_idle=True, hot_blocks=args.hot_blocks
            )
            if hot != runtime[0]:
                raise SystemExit(f"{name} clocked hot blocks returned {hot}, expected {runtime[0]}")
        if runtime != compiled:
            mismatch.append(name)
        result[name] = runtime[0]
        print(f"{name:40} {runtime[0]:12} {runtime[1]:6} iterations", flush=True)
    if not result or mismatch:
        raise SystemExit(f"missing tests or runtime/AOT disagreement {mismatch}")
    print(len(result), "DMG acceptance tests", dict(Counter(result.values())))
    if args.report:
        args.report.write_text(json.dumps(result, indent=2) + "\n")
    baseline = BASELINE.with_name("mooneye-clocked.json") if args.clocked else BASELINE
    expected = json.loads(baseline.read_text())
    changes = sorted(k for k in result.keys() | expected.keys() if result.get(k) != expected.get(k))
    if changes:
        raise SystemExit("Review changed results for " + ", ".join(changes))
    display = "pass"
    if args.acid2:
        rom = args.acid2.read_bytes()
        display = acid2(rom, clocked=args.clocked, skip_idle=args.skip_idle)
        if display != acid2(rom, rom_aot=True, clocked=args.clocked, skip_idle=args.skip_idle):
            raise SystemExit("dmg-acid2 runtime/AOT mismatch")
        if args.hot_blocks and display != acid2(
            rom, rom_aot=True, clocked=True, skip_idle=True, hot_blocks=args.hot_blocks
        ):
            raise SystemExit("dmg-acid2 clocked hot-block mismatch")
        print("dmg-acid2", display)
        if display != "pass" and (args.clocked or display != "fault 6 at $021D"):
            raise SystemExit("Review changed display result")
    if args.strict and (set(result.values()) != {"pass"} or display != "pass"):
        raise SystemExit("Some tests did not pass")


if __name__ == "__main__":
    main()
