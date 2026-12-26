"""Build-time specialization of immutable ROM paths in the bounded runtime."""

from collections import Counter
from dataclasses import dataclass
from functools import partial

from . import decode as d
from . import runtime as rt
from .compiler import PC, A, extended
from .ir import Branch, Store, mem
from .model import Machine
from .optimize import forward, prune


@dataclass
class Block:
    size: int
    actions: list


def terminal(actions):
    # A deferred bus write must commit before the next instruction. Stack
    # faults must stop at the exact offending PC, even in a translated block.
    for action in actions:
        if isinstance(action, Store) and action.target in (rt.WRITE, rt.FAULT):
            return True
        if isinstance(action, Branch) and (terminal(action.yes) or terminal(action.no)):
            return True
    return False


def plain_ram(address):
    """Addresses with no port, mirroring or open-bus behavior."""
    return (
        0x8000 <= address < 0xA000
        or 0xC000 <= address < 0xE000
        or 0xFE00 <= address < 0xFEA0
        or 0xFF80 <= address < 0x10000
    )


def translate(rom, start, limit):
    """Only specialize sequential opcodes. Never assume register or RAM values."""
    pc = start
    operations = []
    count = elapsed = 0
    while count < limit and pc < len(rom):
        op = rom[pc]
        size = rt.SIZES.get(op)
        if not size or pc + size > len(rom):
            break
        arg = int.from_bytes(rom[pc + 1 : pc + size], "little")
        if op == 0xCB:
            actions = extended(arg, partial(rt.access, offset=elapsed + 12))
        elif op == 0xFA and arg < len(rom):
            # Runtime cartridges are immutable, with no bank switching.
            actions = [Store(A, rom[arg])]
        elif op in (0xEA, 0xFA, 0xE0, 0xF0):
            address = arg if size == 3 else 0xFF00 + arg
            if not plain_ram(address):
                actions = rt.opcode(op, size, elapsed)
            elif op in (0xEA, 0xE0):
                # Store.st still records VRAM and OAM changes in order.
                actions = [Store(mem(address), A)]
            else:
                actions = [Store(A, mem(address))]
        else:
            actions = rt.opcode(op, size, elapsed)
        if size > 1:
            operations.append(Store(rt.LO, arg & 255))
        if size == 3:
            operations.append(Store(rt.WORD, arg))
        operations.append(Store(PC, pc + size))
        operations.extend(actions)
        elapsed += rt.clocks(op, arg)
        count += 1
        # One PC store per section also covers faults at the scan limit.
        operations.append(Store("GbFaultPC", pc))
        if terminal(actions) or op in d.ENDS or op == 0xE9:
            break
        pc += size
    if count:
        operations.append(rt.tick(elapsed))
    # Preserve the bus data until the deferred write commits. Other
    # scratch registers can be discarded at the section boundary.
    scratch = {rt.LO, rt.WORD, rt.ADDR, "GbTmp"}
    if not terminal(operations):
        scratch.add(rt.DATA)
    return Block(count, prune(forward(operations, {}), scratch, keep_nh=False))


def profile(rom, schedule, buttons, budget):
    if not 1 <= budget <= 384:
        raise ValueError("expected 1–384 hot blocks")
    machine = Machine(rom, schedule, runtime=True)
    limit = min(d.MAX_BLOCK, schedule.blocks_per_scan * rt.BATCH)
    candidates = {}
    counts = Counter()
    remaining = 0

    def visit(state):
        nonlocal remaining
        if remaining:
            remaining -= 1
            return
        pc = state[PC]
        if state["GbHalted"] or pc >= len(rom):
            return
        if pc not in candidates:
            candidates[pc] = translate(rom, pc, limit)
        block = candidates[pc]
        if block.size:
            counts[pc] += 1
            remaining = block.size - 1

    machine.frame(on_step=visit)
    for keys in buttons:
        machine.frame(keys, on_step=visit)
    ranked = sorted(counts, key=lambda pc: counts[pc] * candidates[pc].size, reverse=True)
    return {pc: candidates[pc] for pc in ranked[:budget]}


def dispatch(blocks, pad, record, capacity):
    """Bound the miss cost for a sparse set of PCs without a 32K lookup table."""

    def tree(entries, indent):
        if len(entries) > 4:
            middle = len(entries) // 2
            yield f"{indent}IF GbPC < {entries[middle][0]} THEN"
            yield from tree(entries[:middle], indent + "    ")
            yield f"{indent}ELSE"
            yield from tree(entries[middle:], indent + "    ")
            yield f"{indent}END_IF;"
            return
        yield f"{indent}CASE GbPC OF"
        for pc, block in entries:
            yield f"{indent}    {pc}:"
            body = indent + "        "
            if block.size > 1:
                yield f"{body}IF GbBatch <= {capacity - block.size} THEN"
                body += "    "
            yield f"{body}GbSpan := {block.size};"
            for action in block.actions:
                yield from action.st(body, record)
            if block.size > 1:
                yield f"{indent}        END_IF;"
        yield f"{indent}END_CASE;"

    yield from tree(sorted(blocks.items()), pad)
