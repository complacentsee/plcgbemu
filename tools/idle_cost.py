"""Compare two clocked replays offline, including exact elapsed guest time."""

import argparse
import json
from pathlib import Path

from plcgb import cycle, runtime
from plcgb.buttons import add_inputs, inputs
from plcgb.compiler import SCALARS
from plcgb.model import Machine
from plcgb.target import DEFAULT, load

# At a request boundary the LCD is disabled or in VBlank. Mode 2
# starts a new OAM search before the next visible line. These scratch
# values from the previous search are overwritten before their next use.
OAM_SCRATCH = {"GbSprites", "GbObjTiles", "GbPenalty", "GbObjX", "GbObjY", "GbTileMask", "GbBlank"}
CHECK = sorted(
    (set(cycle.TAGS) | set(runtime.TAGS) | set(SCALARS) | {"GbRaster", "GbMem", "GbOffset"}) - OAM_SCRATCH
)


def check_boundary(reference, quick, index):
    """Both machines must use the same decoder to compare operand latches."""
    for tag in CHECK:
        if quick.state[tag] != reference.state[tag]:
            raise AssertionError(f"boundary {index} idle skipping mismatch in {tag}")


def elapsed(machine, key):
    # on_step runs before dispatch. Count the previous slot on subsequent
    # calls and include the final slot after the request yields.
    dots = slots = 0

    def observe(state):
        nonlocal dots, slots
        if slots:
            dots += state.get("GbStride", 4)
        slots += 1

    machine.frame(key, on_step=observe)
    return dots + machine.state.get("GbStride", 4), slots


def measure(rom, keys, schedule=DEFAULT.schedule, *, rom_aot=False):
    full = Machine(rom, schedule, runtime=True, clocked=True, rom_aot=rom_aot)
    quick = Machine(rom, schedule, runtime=True, clocked=True, rom_aot=rom_aot, skip_idle=True)
    for index, key in enumerate(bytes(1) + keys):
        dots, slots = elapsed(full, key)
        actual, used = elapsed(quick, key)
        check_boundary(full, quick, index)
        if dots != actual:
            raise AssertionError(f"boundary {index} elapsed {actual} dots, expected {dots}")
        yield {
            "update": index,
            "dots": dots,
            "reference_slots": slots,
            "slots": used,
            "reference_scans": full.scans,
            "scans": quick.scans,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--rom-aot", action="store_true")
    add_inputs(parser, default="." * 51)
    args = parser.parse_args()
    try:
        for row in measure(
            args.rom.read_bytes(), inputs(args), load(args.profile).schedule, rom_aot=args.rom_aot
        ):
            print(json.dumps(row))
    except (OSError, RuntimeError, ValueError, AssertionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
