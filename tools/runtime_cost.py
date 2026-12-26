"""Estimate translated instruction coverage on inputs held out of a runtime build."""

import argparse
import json
from pathlib import Path

from plcgb import aot, runtime
from plcgb.buttons import add_inputs, inputs, masks
from plcgb.model import Machine
from plcgb.target import DEFAULT, load


def measure(rom, keys, train, budget, schedule=DEFAULT.schedule):
    """Train on reset and a prefix, then count dispatches in the remaining updates."""
    keys = masks(keys)
    if not 0 <= train < len(keys):
        raise ValueError("leave at least one input after the training prefix")
    blocks = aot.profile(rom, schedule, keys[:train], budget)
    machine = Machine(rom, schedule, runtime=True)
    machine.frame()
    for key in keys[:train]:
        machine.frame(key)

    capacity = schedule.blocks_per_scan * runtime.BATCH
    heads = set(blocks) - {b.successor for b in blocks.values()}
    translated = interpreted = dispatches = links = 0

    def visit(state):
        nonlocal position, remaining, successor
        nonlocal translated, interpreted, dispatches, links
        if remaining:
            remaining -= 1
        else:
            pc = state["GbPC"]
            linked = pc == successor and position % capacity != 0
            block = blocks.get(pc) if linked or pc in heads else None
            if (
                block
                and not state["GbHalted"]
                and position % capacity + block.size <= capacity
            ):
                translated += block.size
                if linked:
                    links += 1
                else:
                    dispatches += 1
                successor = block.successor
                remaining = block.size - 1
            else:
                interpreted += 1
                successor = None
        position += 1

    for key in keys[train:]:
        position = remaining = 0
        successor = None
        machine.frame(key, on_step=visit)
        if remaining:
            raise AssertionError("translated section crossed a frame boundary")
    return {
        "sections": len(blocks),
        "trace_entries": len(heads),
        "chained_sections": links,
        "updates": len(keys) - train,
        "translated_dispatches": dispatches,
        "translated_steps": translated,
        "interpreted_steps": interpreted,
        "coverage_percent": round(100 * translated / (translated + interpreted), 2),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rom", type=Path, required=True)
    cli.add_argument("--profile", type=Path)
    cli.add_argument("--train", type=int, required=True, help="input count after reset")
    cli.add_argument("--hot-blocks", type=int, required=True)
    add_inputs(cli, default="RULDRULD")
    args = cli.parse_args()
    try:
        result = measure(
            args.rom.read_bytes(),
            inputs(args),
            args.train,
            args.hot_blocks,
            load(args.profile).schedule,
        )
    except ValueError as exc:
        cli.error(str(exc))
    print(json.dumps(result))
