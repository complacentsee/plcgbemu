"""Offline command line entry point."""

import argparse
from pathlib import Path

from .decode import discover
from .display import pgm
from .logix import project
from .model import Machine
from .probe import pulse
from .target import load


def main():
    parser = argparse.ArgumentParser(description="Translate a ROM-only DMG test program for Logix")
    parser.add_argument("command", choices=["inspect", "build", "trace", "play"])
    parser.add_argument("--rom", type=Path, help="32 KiB ROM-only image (default: built-in Pulse)")
    parser.add_argument("--out", type=Path, default=Path("build"))
    parser.add_argument(
        "--keys", default="..RRRRLL", help="one per update: L, R, or . for released"
    )
    parser.add_argument("--port", type=int, default=8861, help="loopback preview port")
    parser.add_argument("--profile", type=Path, help="controller and scan limits JSON")
    args = parser.parse_args()
    try:
        rom = args.rom.read_bytes() if args.rom else pulse()
        target = load(args.profile)
        blocks = discover(rom)
        machine = Machine(rom, target.schedule)
        print(f"{sum(map(len, blocks.values()))} reachable sites, {len(blocks)} blocks")
        if args.command == "inspect":
            return
        if args.command == "play":
            from .viewer import serve

            if not 0 <= args.port <= 65535:
                parser.error("port must be between 0 and 65535")
            return serve(rom, args.port, target.schedule)
        args.out.mkdir(parents=True, exist_ok=True)
        if args.command == "build":
            dest = args.out / "PlcGbEmu.L5X"
            dest.write_bytes(project(rom, target))
            print(f"Wrote {dest} (includes cartridge data)")
            return
        if set(args.keys) - set(".LR"):
            parser.error("--keys accepts only L, R and .")
        print("update   keys  PC    blocks scans  C000  object0(x,y)")
        for step, key in enumerate("-" + args.keys):
            machine.frame({"R": 1, "L": 2}.get(key, 0))
            m = machine.mem
            print(
                f"{step:6}   {key:4}  {machine.state['GbPC']:04X} {machine.blocks:6}"
                f" {machine.scans:5}   {m[0xC000]:02X}   ({m[0xFE01] - 8},{m[0xFE00] - 16})"
            )
        dest = args.out / "frame.pgm"
        dest.write_bytes(pgm(machine.mem))
        print(f"Wrote {dest}")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
