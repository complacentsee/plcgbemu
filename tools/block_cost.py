"""Compare emitted code and replay identical inputs with and without block optimizations."""

import argparse
import json
from pathlib import Path

from plcgb.buttons import add_inputs, inputs, masks
from plcgb.compiler import compile_rom
from plcgb.logix import dispatch
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load


def compare(rom, keys, schedule=DEFAULT.schedule):
    base = Machine(rom, schedule)
    base.code = compile_rom(rom, combine=False, optimize=False)
    current = Machine(rom, schedule)
    result = {}
    builds = {"reference": base, "optimized": current}
    for label, m in builds.items():
        lines = list(dispatch(m.code, len(rom) == 65536))
        result[label] = {
            "blocks": len(m.code),
            "memory_fault_paths": sum("GbFault := 2;" in line for line in lines),
            "update_dispatches": 0,
            "update_scans": 0,
        }
    for i, key in enumerate(bytes(1) + masks(keys)):
        for label, m in builds.items():
            m.frame(key)
            if i:
                result[label]["update_dispatches"] += m.blocks
                result[label]["update_scans"] += m.scans
            else:
                result[label]["startup_dispatches"] = m.blocks
        if base.state != current.state:
            changed = [k for k in base.state if base.state[k] != current.state[k]]
            raise AssertionError(f"update {i} diverged in {changed}")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rom", type=Path)
    cli.add_argument("--profile", type=Path)
    add_inputs(cli, default="RULD")
    args = cli.parse_args()
    rom = args.rom.read_bytes() if args.rom else pulse()
    print(json.dumps(compare(rom, inputs(args), load(args.profile).schedule)))
