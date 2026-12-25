"""Emit an offline trace for the optional CIP validation client."""

import argparse
import base64
import json
from pathlib import Path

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


def trace(rom, keys, full_every, schedule=DEFAULT.schedule):
    m = Machine(rom, schedule)
    yield {"ROM": encoded(rom)}
    for i, key in enumerate("." + keys):
        buttons = {".": 0, "R": 1, "L": 2}[key]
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
    parser.add_argument("--keys", default="R.L.LRR.")
    parser.add_argument("--full-every", type=int, default=1)
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args()
    target = load(args.profile)
    if set(args.keys) - set(".LR") or len(args.keys) >= (1 << 23) - 1 or args.full_every < 1:
        parser.error("use .LR keys, a 23-bit sequence and positive checkpoint interval")
    for row in trace(
        args.rom.read_bytes() if args.rom else pulse(), args.keys, args.full_every, target.schedule
    ):
        print(json.dumps(row, separators=(",", ":")))
