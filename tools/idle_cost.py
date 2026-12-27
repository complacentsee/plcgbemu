"""Compare two clocked replays offline, including exact elapsed guest time."""

import argparse
import json
from pathlib import Path

from plcgb import clockcode, cycle, decode, runtime
from plcgb.buttons import add_inputs, inputs
from plcgb.compiler import SCALARS
from plcgb.cycle_eval import compile_actions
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


def elapsed(machine, key, scan_work=None):
    # on_step runs before dispatch. Count the previous slot on subsequent
    # calls and include the final slot after the request yields.
    dots = slots = 0
    start = machine.state["_ir_count"] if scan_work is not None else 0
    per_scan = machine.schedule.blocks_per_scan * runtime.BATCH

    def observe(state):
        nonlocal dots, slots, start
        if slots:
            dots += state.get("GbStride", 4)
            if scan_work is not None and slots % per_scan == 0:
                scan_work.append(state["_ir_count"] - start)
                start = state["_ir_count"]
        slots += 1

    machine.frame(key, on_step=observe)
    if scan_work is not None:
        # The yielding slot has no next observer, even at a full scan.
        scan_work.append(machine.state["_ir_count"] - start)
    return dots + machine.state.get("GbStride", 4), slots


class DispatchCounts:
    """Count admitted handlers, excluding speculative fetches and fallbacks."""

    def __init__(self, size):
        self.bank_count = size // decode.BANK
        self.reset()

    def reset(self):
        self.banks = [0] * self.bank_count
        self.trained = self.stack = self.ordinary = 0

    def snapshot(self):
        return {
            "banks": self.banks.copy(),
            "trained": self.trained,
            "stack": self.stack,
            "ordinary": self.ordinary,
        }

    def observe(self, state):
        pc = clockcode.dispatch_pc(state)
        self.banks[pc // decode.BANK] += 1
        code = state["GbCode"]
        if code & clockcode.TRAINED:
            self.trained += 1
        elif code & clockcode.STACK:
            self.stack += 1
        else:
            self.ordinary += 1


def measure(
    rom,
    keys,
    schedule=DEFAULT.schedule,
    *,
    rom_aot=False,
    hot_blocks=0,
    train=None,
    count_ir=False,
    scan_ir=False,
    dispatch=False,
    case_cost=False,
):
    count_ir = count_ir or scan_ir
    if case_cost and not hot_blocks:
        raise ValueError("--case-cost requires --hot-blocks")
    if dispatch and not hot_blocks:
        raise ValueError("--dispatch requires --hot-blocks")
    if hot_blocks and not rom_aot:
        raise ValueError("clocked hot blocks require --rom-aot")
    if train is not None and (not hot_blocks or not 0 <= train <= len(keys)):
        raise ValueError(
            "--train requires hot blocks and a valid number of input bytes"
        )
    starts, visits = clockcode.train(rom, schedule, keys[:train], hot_blocks)
    full = Machine(rom, schedule, runtime=True, clocked=True, rom_aot=rom_aot)
    quick = Machine(
        rom,
        schedule,
        runtime=True,
        clocked=True,
        rom_aot=rom_aot,
        skip_idle=True,
        clock_blocks=starts,
        clock_visits=visits,
    )
    probe = None
    if dispatch:
        counts = DispatchCounts(len(rom))
        probe = (clockcode.DISPATCH_KEY, counts.observe)
    if count_ir or dispatch or case_cost:
        labels = (clockcode.DISPATCH_KEY, clockcode.COLUMN_KEY) if case_cost else ()
        quick.cycle_step = compile_actions(
            quick.actions, count=count_ir, case_probe=probe, label_keys=labels
        )
    for index, key in enumerate(bytes(1) + keys):
        if case_cost:
            quick.state["_case_labels"] = [0, 0]
        if count_ir:
            quick.state["_ir_count"] = 0
        dots, slots = elapsed(full, key)
        work = [] if scan_ir else None
        actual, used = elapsed(quick, key, work)
        check_boundary(full, quick, index)
        if dots != actual:
            raise AssertionError(
                f"boundary {index} elapsed {actual} dots, expected {dots}"
            )
        row = {
            "update": index,
            "dots": dots,
            "reference_slots": slots,
            "slots": used,
            "reference_scans": full.scans,
            "scans": quick.scans,
        }
        if count_ir:
            row["ir_statements"] = quick.state["_ir_count"]
        if work is not None:
            if len(work) != quick.scans:
                raise AssertionError(
                    f"boundary {index} counted {len(work)} of {quick.scans} scans"
                )
            row["scan_ir"] = work
        if case_cost:
            outer, inner = quick.state["_case_labels"]
            row["case_labels"] = {"row": outer, "column": inner}
        if dispatch:
            row["dispatch"] = counts.snapshot()
            counts.reset()
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--rom-aot", action="store_true")
    parser.add_argument("--hot-blocks", type=int, default=0)
    parser.add_argument(
        "--train",
        type=int,
        help="use only this many input bytes after reset for profiling",
    )
    parser.add_argument(
        "--count-ir",
        action="store_true",
        help="count executed IR statements in the optimized model",
    )
    parser.add_argument(
        "--scan-ir",
        action="store_true",
        help="include executed IR statements for each scan and the update total",
    )
    parser.add_argument(
        "--dispatch",
        action="store_true",
        help="count admitted ROM handlers by kind and physical bank in each update",
    )
    parser.add_argument(
        "--case-cost",
        action="store_true",
        help="estimate ROM dispatcher row and column comparisons under linear CASE search",
    )
    add_inputs(parser, default="." * 51)
    args = parser.parse_args()
    try:
        for row in measure(
            args.rom.read_bytes(),
            inputs(args),
            load(args.profile).schedule,
            rom_aot=args.rom_aot,
            hot_blocks=args.hot_blocks,
            train=args.train,
            count_ir=args.count_ir,
            scan_ir=args.scan_ir,
            dispatch=args.dispatch,
            case_cost=args.case_cost,
        ):
            print(json.dumps(row))
    except (OSError, RuntimeError, ValueError, AssertionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
