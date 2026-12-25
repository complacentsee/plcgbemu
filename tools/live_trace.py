"""Emit an offline trace for the optional CIP validation client."""

import argparse
import base64
import json
from pathlib import Path

from plcgb.buttons import add_inputs, inputs, masks
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load

# Compare the entire mutable display and work areas at each full checkpoint.
FULL = (
    (0x8000, 0xA000),
    (0xC000, 0xE000),
    (0xFE00, 0xFEA0),
    (0xFF40, 0xFF41),
    (0xFF42, 0xFF44),
    (0xFF47, 0xFF4A),
)
FAST = ((0xFE00, 0xFEA0), (0xC000, 0xC010))


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def trace(rom, keys, full_every, schedule=DEFAULT.schedule, *, runtime=False):
    keys = masks(keys)
    if len(keys) >= (1 << 23) - 1 or full_every < 1:
        raise ValueError("expected a 23-bit sequence and positive checkpoint interval")
    m = Machine(rom, schedule, runtime=runtime)
    yield {"ROM": encoded(rom)}
    for i, buttons in enumerate(bytes(1) + keys):
        m.frame(buttons)
        spans = FULL if i % full_every == 0 or i == len(keys) else FAST
        yield {
            "Command": ((i + 1) << 8) | buttons,
            "PC": m.state["GbPC"],
            "Blocks": m.blocks,
            "Scans": m.scans,
            "Ranges": [{"Start": a, "Data": encoded(m.mem[a:b])} for a, b in spans],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path)
    add_inputs(parser, default="R.L.LRR.")
    parser.add_argument("--full-every", type=int, default=1)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--runtime", action="store_true")
    args = parser.parse_args()
    target = load(args.profile)
    try:
        for row in trace(
            args.rom.read_bytes() if args.rom else pulse(),
            inputs(args),
            args.full_every,
            target.schedule,
            runtime=args.runtime,
        ):
            print(json.dumps(row, separators=(",", ":")))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
