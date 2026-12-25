"""Screen a batch of cartridges offline. A passing sample is not a guarantee."""

import argparse
import json
from pathlib import Path

from plcgb.decode import ENTER_BLANK, LEAVE_BLANK, discover
from plcgb.display import pixels
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load


def screen(rom, keys, target=DEFAULT):
    report = {"stage": "decode"}
    try:
        blocks = discover(rom)
        instructions = [i for block in blocks.values() for i in block]
        report.update(
            sites=len(instructions),
            blocks=len(blocks),
            enter_waits=sum(i.op == ENTER_BLANK for i in instructions),
            yields=sum(i.op == LEAVE_BLANK for i in instructions),
            direct_io=sorted(
                {
                    f"${i.arg:04X}"
                    for i in instructions
                    if i.op in (0xEA, 0xFA, 0xE0, 0xF0) and 0xFF00 <= i.arg < 0xFF80
                }
            ),
            stage="translate",
        )
        machine = Machine(rom, target.schedule)
        if not report["yields"]:
            raise ValueError("no reachable end-of-VBlank wait to publish a frame")
        highest = 0
        for index, buttons in enumerate([0, *keys]):
            report.update(stage="execute", update=index)
            machine.frame(buttons)
            report["stage"] = "display"
            pixels(machine.mem)
            if index == 0:
                report["startup_scans"] = machine.scans
            else:
                highest = max(highest, machine.scans)
        report.update(stage="sampled", max_update_scans=highest)
    except (ValueError, RuntimeError) as error:
        report["reason"] = str(error)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path, nargs="*", help="ROM images (default Pulse)")
    cli.add_argument("--profile", type=Path)
    cli.add_argument(
        "--buttons",
        default="00 01 00 02 00 04 08 10 20 40 80 00",
        help="hex joypad masks, one byte per update",
    )
    args = cli.parse_args()
    try:
        buttons = bytes.fromhex(args.buttons)
        if not buttons:
            cli.error("provide at least one input byte")
        target = load(args.profile)
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    failed = False
    for path in args.images or [None]:
        try:
            report = screen(path.read_bytes() if path else pulse(), buttons, target)
        except OSError as exc:
            report = {"stage": "read", "reason": str(exc)}
        print(json.dumps({"image": str(path) if path else "Pulse", **report}))
        failed |= "reason" in report
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
