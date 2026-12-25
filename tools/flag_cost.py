"""Count executed N/H writes and compare guest-visible state for both builds."""

import argparse
import json
from pathlib import Path

from plcgb.buttons import add_inputs, inputs, masks
from plcgb.compiler import NH
from plcgb.model import Machine
from plcgb.target import DEFAULT, load


class ObservedState(dict):
    """Count only executed stores, even inside conditional branches."""

    def __init__(self, state):
        super().__init__(state)
        self.writes = 0
        self.reads = []

    def __setitem__(self, key, value):
        if key == NH:
            self.writes += 1
        super().__setitem__(key, value)

    def __getitem__(self, key):
        value = super().__getitem__(key)
        if key == NH:
            self.reads.append(value)
        return value


def compare(rom, keys, schedule=DEFAULT.schedule):
    keys = masks(keys)
    builds = {
        label: Machine(rom, schedule, eager_flags=label == "eager")
        for label in ("default", "eager")
    }
    for m in builds.values():
        m.state = ObservedState(m.state)
    result = {"updates": len(keys)}
    for n, buttons in enumerate(bytes(1) + keys):
        reference = None
        for m in builds.values():
            m.state.reads.clear()
            m.frame(buttons)
            # Unread N/H bits may differ. Require every read and all other
            # registers, memory, block counts and scan counts to agree.
            snapshot = (
                m.blocks,
                m.scans,
                m.state.reads,
                {k: v for k, v in m.state.items() if k != NH},
            )
            if reference is not None and reference != snapshot:
                raise AssertionError(f"flag variants diverged on update {n}")
            reference = snapshot
        if n == 0:
            result["startup_writes"] = {key: m.state.writes for key, m in builds.items()}
            for m in builds.values():
                m.state.writes = 0
    result["update_writes"] = {key: m.state.writes for key, m in builds.items()}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    add_inputs(parser, default="RULD")
    args = parser.parse_args()
    target = load(args.profile)
    print(json.dumps(compare(args.rom.read_bytes(), inputs(args), target.schedule)))
