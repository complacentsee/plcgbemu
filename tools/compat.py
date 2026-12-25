"""Screen a batch of cartridges offline. A passing sample is not a guarantee."""

import argparse
import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from plcgb.buttons import add_inputs, inputs, masks
from plcgb.decode import BANK, ENTER_BLANK, HALT, LEAVE_BLANK, TIMER, discover
from plcgb.display import pixels
from plcgb.logix import project
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load
from tools.live_trace import trace


def screen(rom, keys, target=DEFAULT, *, runtime=False):
    report = {"stage": "decode"}
    try:
        if runtime:
            report.update(runtime=True, rom_banks=len(rom) // BANK)
        else:
            blocks = discover(rom)
            instructions = [i for block in blocks.values() for i in block]
            report.update(
                rom_banks=len(rom) // BANK,
                timer=TIMER in blocks,
                sites=len(instructions),
                blocks=len(blocks),
                enter_waits=sum(i.op == ENTER_BLANK for i in instructions),
                yields=sum(i.op in (LEAVE_BLANK, HALT) for i in instructions),
                halts=sum(i.op == HALT for i in instructions),
                hram_dma_calls=sum(i.dma_call for i in instructions),
                direct_io=sorted(
                    {
                        f"${i.arg:04X}"
                        for i in instructions
                        if i.op in (0xEA, 0xFA, 0xE0, 0xF0)
                        and (0xFF00 <= i.arg < 0xFF80 or i.arg == 0xFFFF)
                    }
                ),
                stage="translate",
            )
        machine = Machine(rom, target.schedule, runtime=runtime)
        if not runtime and not report["yields"]:
            raise ValueError("no reachable end-of-VBlank wait or HALT to publish a frame")
        highest = 0
        for index, buttons in enumerate(bytes(1) + masks(keys)):
            report.update(stage="execute", update=index)
            machine.frame(buttons)
            report["stage"] = "display"
            pixels(machine.mem)
            if index == 0:
                report["startup_scans"] = machine.scans
            else:
                highest = max(highest, machine.scans)
        report.update(stage="sampled", max_update_scans=highest)
        if runtime:
            report["visited_addresses"] = len(machine.visited)
        else:
            report.update(
                visited_blocks=len(machine.visited),
                unvisited=[f"${pc:04X}" for pc in blocks if pc not in machine.visited],
            )
    except (ValueError, RuntimeError) as error:
        report["reason"] = str(error)
    return report


def prepare(rom, buttons, target, directory, *, runtime=False):
    """Only publish complete artifacts, one folder per unique result."""
    buttons = masks(buttons)
    report = screen(rom, buttons, target, runtime=runtime)
    if "reason" in report:
        return report
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as tmp:
        stage = Path(tmp)
        source = project(rom, target, runtime=runtime)
        (stage / "PlcGbEmu.L5X").write_bytes(source)
        digest = sha256()
        with (stage / "trace.jsonl").open("wb") as output:
            for record in trace(rom, buttons, 1, target.schedule, runtime=runtime):
                line = (json.dumps(record, separators=(",", ":")) + "\n").encode()
                output.write(line)
                digest.update(line)
        manifest = {
            "target": asdict(target),
            "sample": report,
            "rom_sha256": sha256(rom).hexdigest(),
            "project_sha256": sha256(source).hexdigest(),
            "trace_sha256": digest.hexdigest(),
            "buttons": buttons.hex(" "),
        }
        data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        (stage / "manifest.json").write_bytes(data)
        dest = directory / sha256(data).hexdigest()[:20]
        if dest.exists():
            # Reuse identical bundles without overwriting a user's edited output.
            for name in ("manifest.json", "PlcGbEmu.L5X", "trace.jsonl"):
                if (dest / name).read_bytes() != (stage / name).read_bytes():
                    raise ValueError(f"existing output differs: {dest / name}")
        else:
            stage.rename(dest)
    return {**report, "output": str(dest)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path, nargs="*", help="ROM images (default Pulse)")
    cli.add_argument("--profile", type=Path)
    add_inputs(cli, default=".R.L.UDABST.")
    cli.add_argument(
        "--emit",
        type=Path,
        help="write a project, manifest and full validation trace per passing sample",
    )
    cli.add_argument("--runtime", action="store_true")
    args = cli.parse_args()
    try:
        buttons = inputs(args)
        if not buttons:
            cli.error("provide at least one input byte")
        target = load(args.profile)
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    failed = False
    for path in args.images or [None]:
        try:
            rom = path.read_bytes() if path else pulse()
        except OSError as exc:
            report = {"stage": "read", "reason": str(exc)}
        else:
            try:
                report = (
                    prepare(rom, buttons, target, args.emit, runtime=args.runtime)
                    if args.emit
                    else screen(rom, buttons, target, runtime=args.runtime)
                )
            except (OSError, ValueError, RuntimeError) as exc:
                report = {"stage": "emit", "reason": str(exc)}
        print(json.dumps({"image": str(path) if path else "Pulse", **report}))
        failed |= "reason" in report
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
