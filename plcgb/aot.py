"""Build-time specialization of immutable ROM paths in the bounded runtime."""

from collections import Counter
from dataclasses import dataclass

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


def translate(rom, start, limit):
    """Only specialize sequential opcodes. Never assume register or RAM values."""
    pc = start
    operations = []
    count = 0
    while count < limit and pc < len(rom):
        op = rom[pc]
        size = rt.SIZES.get(op)
        if not size or pc + size > len(rom):
            break
        arg = int.from_bytes(rom[pc + 1 : pc + size], "little")
        if op == 0xCB:
            actions = extended(arg, rt.access)
        elif op == 0xE0 and arg >= 128:
            # Immediate stores to high RAM or IE have no I/O side effects.
            actions = [Store(mem(0xFF00 + arg), A)]
        else:
            actions = rt.opcode(op, size)
        if size > 1:
            operations.append(Store(rt.LO, arg & 255))
        if size == 3:
            operations.append(Store(rt.WORD, arg))
        operations.append(Store(PC, pc + size))
        operations.extend(actions)
        count += 1
        if op in d.ENDS or op == 0xE9 or terminal(actions):
            operations.append(Store("GbFaultPC", pc))
            break
        pc += size
    # These temporaries are redefined before use by the following instruction.
    # Preserve GbData and GbWrite until the shared bus commit.
    scratch = {rt.LO, rt.WORD, rt.ADDR, "GbTmp"}
    return Block(count, prune(forward(operations, {}), scratch))


def profile(rom, schedule, buttons, budget):
    if not 1 <= budget <= 256:
        raise ValueError("expected 1–256 hot blocks")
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
    return {pc: candidates[pc] for pc in ranked[:budget] if candidates[pc].size > 1}


def dispatch(blocks, pad, record):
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
            yield f"{indent}        GbSpan := {block.size};"
            for action in block.actions:
                yield from action.st(indent + "        ", record)
        yield f"{indent}END_CASE;"

    yield from tree(sorted(blocks.items()), pad)
