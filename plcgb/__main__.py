"""Command line for offline tools and the opt-in CIP viewer."""

import argparse
from pathlib import Path

from .aot import MAX_BLOCKS, MAX_ROM_BLOCKS
from .buttons import add_inputs, inputs
from .decode import discover
from .display import pgm
from .logix import project
from .model import Machine
from .probe import pulse
from .target import load


def main():
    parser = argparse.ArgumentParser(description="Translate a DMG test program for Logix")
    parser.add_argument("command", choices=["inspect", "build", "trace", "play", "live"])
    parser.add_argument(
        "--rom",
        type=Path,
        help="32 KiB ROM-only or 64 KiB MBC1 image (default: built-in Pulse)",
    )
    parser.add_argument("--out", type=Path, default=Path("build"))
    parser.add_argument(
        "--skip-idle", action="store_true", help="coalesce unobservable clocked idle intervals"
    )
    parser.add_argument("--clocked", action="store_true", help="advance devices every four LCD dots")
    add_inputs(parser, default="..RRRRLL")
    parser.add_argument("--port", type=int, help="loopback port (8861 offline, 8862 live)")
    parser.add_argument("--profile", type=Path, help="controller and scan limits JSON")
    parser.add_argument("--controller", help="dedicated PLC address for live mode")
    parser.add_argument("--slot", type=int, default=0)
    parser.add_argument("--bridge", type=Path, default=Path("build/live"))
    parser.add_argument(
        "--eager-flags",
        action="store_true",
        help="build comparison ST with all N/H calculations",
    )
    parser.add_argument(
        "--runtime",
        action="store_true",
        help="instruction dispatcher (64 KiB MBC1 requires --clocked)",
    )
    parser.add_argument(
        "--hot-blocks",
        type=int,
        default=0,
        help=(
            f"specialize up to {MAX_BLOCKS} runtime blocks "
            f"({MAX_ROM_BLOCKS} with --rom-aot, 256 with --clocked --rom-aot --skip-idle) "
            "using --keys or --buttons during build"
        ),
    )
    parser.add_argument(
        "--fast-cip",
        action="store_true",
        help="exclusive live session with combined video polls and up to four connections",
    )
    parser.add_argument(
        "--data-table",
        action="store_true",
        help="exclusive live session using a registered CIP data table and fast polling",
    )
    parser.add_argument(
        "--rom-aot", action="store_true",
        help="compile every ROM entry to shared ST bodies, including computed jump targets",
    )
    parser.add_argument(
        "--buffered", action="store_true",
        help="build or connect to a project with alternating packed display pages",
    )
    args = parser.parse_args()
    if args.skip_idle and (not args.clocked or args.command == "live"):
        parser.error("--skip-idle requires offline --clocked")
    if args.buffered and args.command not in ("build", "live"):
        parser.error("--buffered requires build or live")
    if args.clocked and not args.runtime and args.command != "live":
        parser.error("--clocked requires --runtime or live")
    if args.clocked and args.hot_blocks and not (args.rom_aot and args.skip_idle):
        parser.error("clocked hot blocks require --rom-aot and --skip-idle")
    if args.rom_aot and (not args.runtime or args.command == "live"):
        parser.error("--rom-aot requires --runtime and an offline command")
    if args.data_table and args.command != "live":
        parser.error("--data-table requires live")
    if args.fast_cip and args.command != "live":
        parser.error("--fast-cip requires live")
    if args.hot_blocks and (not args.runtime or args.command != "build"):
        parser.error("--hot-blocks requires build --runtime")
    if args.runtime and args.eager_flags:
        parser.error("--eager-flags is only available for static builds")
    if args.eager_flags and args.command != "build":
        parser.error("--eager-flags applies only to build")
    if args.port is None:
        args.port = 8862 if args.command == "live" else 8861
    try:
        rom = args.rom.read_bytes() if args.rom else pulse()
        if args.command == "live":
            from contextlib import closing

            from .live import Bridge
            from .viewer import serve

            if not 0 <= args.port <= 65535:
                parser.error("port must be between 0 and 65535")
            with closing(
                Bridge(
                    args.controller, args.slot, rom, args.bridge,
                    fast_cip=args.fast_cip, clocked=args.clocked, data_table=args.data_table, buffered=args.buffered,
                )
            ) as bridge:
                return serve(rom, args.port, bridge=bridge)
        target = load(args.profile)
        machine = Machine(
            rom,
            target.schedule,
            runtime=args.runtime,
            clocked=args.clocked,
            skip_idle=args.skip_idle,
            rom_aot=args.rom_aot and args.command in ("trace", "inspect"),
        )
        if args.rom_aot:
            print("ROM translation enabled. Unsupported entries fault when executed.")
            if args.command == "inspect":
                entries, plans = machine.state["GbEntry"], machine.state["GbPlan"]
                print(f"{len(entries)*2} entry points, {len(plans)} distinct plans, "
                      f"{4*(len(entries)+len(plans))} table bytes")
        elif args.runtime:
            print("Runtime mode. Instruction coverage is checked during execution.")
        else:
            blocks = discover(rom)
            print(f"{sum(map(len, blocks.values()))} reachable sites, {len(blocks)} blocks")
        if args.command == "inspect":
            return
        if args.command == "play":
            from .viewer import serve

            if not 0 <= args.port <= 65535:
                parser.error("port must be between 0 and 65535")
            return serve(
                rom,
                args.port,
                target.schedule,
                runtime=args.runtime,
                rom_aot=args.rom_aot,
                clocked=args.clocked,
                skip_idle=args.skip_idle,
            )
        args.out.mkdir(parents=True, exist_ok=True)
        if args.command == "build":
            dest = args.out / "PlcGbEmu.L5X"
            dest.write_bytes(
                project(
                    rom,
                    target,
                    eager_flags=args.eager_flags,
                    runtime=args.runtime, clocked=args.clocked, skip_idle=args.skip_idle,
                    hot_blocks=args.hot_blocks,
                    rom_aot=args.rom_aot,
                    buffered=args.buffered,
                    buttons=inputs(args) if args.hot_blocks else b"",
                )
            )
            print(f"Wrote {dest} (includes cartridge data)")
            return
        sequence = inputs(args)
        print("update   keys  PC    blocks scans  C000  object0(x,y)")
        for step, buttons in enumerate(bytes(1) + sequence):
            key = (
                "-"
                if not step
                else (args.keys[step - 1] if args.buttons is None else f"{buttons:02x}")
            )
            machine.frame(buttons)
            m = machine.mem
            print(
                f"{step:6}   {key:4}  {machine.state['GbPC']:04X} {machine.blocks:6}"
                f" {machine.scans:5}   {m[0xC000]:02X}   ({m[0xFE01] - 8},{m[0xFE00] - 16})"
            )
        dest = args.out / "frame.pgm"
        dest.write_bytes(pgm(machine.mem, machine.state.get("GbRaster")))
        print(f"Wrote {dest}")
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
