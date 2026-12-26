"""Estimate translated instruction coverage on inputs held out of a runtime build."""

import argparse
import json
from pathlib import Path

from plcgb import aot, runtime
from plcgb.buttons import add_inputs, inputs, masks
from plcgb.model import Machine
from plcgb.target import DEFAULT, load


def measure(
    rom, keys, train, budget, schedule=DEFAULT.schedule, *, rom_aot=False, per_update=False
):
    """Train on reset and a prefix, then count dispatches in the remaining updates."""
    keys = masks(keys)
    if not 0 <= train < len(keys):
        raise ValueError("leave at least one input after the training prefix")
    blocks = {}
    if budget or not rom_aot:
        blocks = aot.profile(rom, schedule, keys[:train], budget, rom_aot=rom_aot)
    machine = Machine(rom, schedule, runtime=True, rom_aot=rom_aot)
    machine.frame()
    for key in keys[:train]:
        machine.frame(key)

    capacity = schedule.blocks_per_scan * runtime.BATCH
    needs_commit = {pc for pc, b in blocks.items() if aot.writes(b.actions, runtime.WRITE)}
    heads = set(blocks) - {b.successor for b in blocks.values()}
    heads.update(pc for pc, block in blocks.items() if block.side_entry)
    translated = interpreted = dispatches = links = 0
    entries = services = side_dispatches = 0

    def visit(state):
        nonlocal position, remaining, successor, entries, services, pending
        nonlocal translated, interpreted, dispatches, links, side_dispatches
        if remaining:
            remaining -= 1
        else:
            pc = state["GbPC"]
            linked = (
                pc == successor and position % capacity != 0
                and (not pending or aot.work_ram(state))
            )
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
                    if block.side_entry:
                        side_dispatches += 1
                pending = pc in needs_commit
                # A standalone copy ends after one section. Only the original
                # copy inside a trace can continue through a second link.
                successor = block.successor if linked or not block.side_entry else None
                remaining = block.size - 1
            else:
                if not rom_aot:
                    interpreted += 1
                elif state["GbHalted"] or pc >= len(rom):
                    services += 1
                else:
                    entries += 1
                successor = None
        position += 1

    rows = []
    for update, key in enumerate(keys[train:], start=train + 1):
        if per_update:
            old_dispatches = dispatches + entries
            old_translated, old_interpreted = translated + entries, interpreted
            old_entries, old_services = entries, services
        position = remaining = 0
        pending = False
        successor = None
        machine.frame(key, on_step=visit)
        if remaining:
            raise AssertionError("translated section crossed a frame boundary")
        if per_update:
            row = {
                "update": update,
                "scans": machine.scans,
                "translated_dispatches": dispatches + entries - old_dispatches,
                "translated_steps": translated + entries - old_translated,
                "interpreted_steps": interpreted - old_interpreted,
            }
            if rom_aot:
                row.update(
                    table_steps=entries - old_entries,
                    service_steps=services - old_services,
                )
            rows.append(row)
    total = interpreted + translated + entries + services
    result = {
        "sections": len(blocks),
        "trace_entries": len(heads),
        "chained_sections": links,
        "updates": len(keys) - train,
        "translated_dispatches": dispatches + entries,
        "translated_steps": translated + entries,
        "interpreted_steps": interpreted,
        "coverage_percent": round(100 * (translated + entries) / total, 2),
    }
    if rom_aot:
        result.update(
            side_entries=sum(b.side_entry for b in blocks.values()),
            side_dispatches=side_dispatches,
            profiled_steps=translated,
            table_steps=entries,
            service_steps=services,
            table_bytes=4 * (len(machine.state["GbEntry"]) + len(machine.state["GbPlan"])),
        )
    if per_update:
        result["per_update"] = rows
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rom", type=Path, required=True)
    cli.add_argument("--profile", type=Path)
    cli.add_argument("--train", type=int, required=True, help="input count after reset")
    cli.add_argument("--hot-blocks", type=int, required=True)
    cli.add_argument("--rom-aot", action="store_true")
    cli.add_argument(
        "--per-update", action="store_true",
        help="include held-out scan and dispatch counts by update (reset is update 0)",
    )
    add_inputs(cli, default="RULDRULD")
    args = cli.parse_args()
    try:
        result = measure(
            args.rom.read_bytes(),
            inputs(args),
            args.train,
            args.hot_blocks,
            load(args.profile).schedule,
            rom_aot=args.rom_aot,
            per_update=args.per_update,
        )
    except ValueError as exc:
        cli.error(str(exc))
    print(json.dumps(result))
