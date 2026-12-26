"""Build-time specialization of immutable ROM paths in the bounded runtime."""

from collections import Counter
from dataclasses import dataclass
from functools import partial

from . import decode as d
from . import runtime as rt
from .compiler import PAIRS, PC, A, extended, pair, set_pair
from .ir import Branch, Expr, Store, mem
from .model import Machine
from .optimize import forward, prune


@dataclass
class Block:
    size: int
    actions: list
    successor: int | None = None


def writes(actions, tag):
    for action in actions:
        if isinstance(action, Store) and action.target == tag:
            return True
        if isinstance(action, Branch) and (
            writes(action.yes, tag) or writes(action.no, tag)
        ):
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
        if op in d.PAIR_STEP:
            # INC/DEC rr changes neither flags nor memory. Only the final
            # wrapped pair is visible, but charge every instruction.
            name = PAIRS[op >> 4]
            first = pc
            end = min(len(rom), pc + limit - count)
            while pc + 1 < end and rom[pc + 1] == op:
                pc += 1
                count += 1
                elapsed += rt.clocks(op)
            delta = pc - first + 1
            actions = set_pair(name, Expr("-" if op & 8 else "+", pair(name), delta))
        elif op == 0xCB:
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
        if (
            op in d.ENDS
            or op == 0xE9
            or writes(actions, rt.WRITE)
            or writes(actions, rt.FAULT)
        ):
            break
        pc += size
    if count:
        operations.append(rt.tick(elapsed))
    # Preserve the bus data until the deferred write commits. Other
    # scratch registers can be discarded at the section boundary.
    scratch = {rt.LO, rt.WORD, rt.ADDR, "GbTmp"}
    if not writes(operations, rt.WRITE):
        scratch.add(rt.DATA)
    return Block(count, prune(forward(operations, {}), scratch, keep_nh=False))


def profile(rom, schedule, buttons, budget):
    if not 1 <= budget <= 384:
        raise ValueError("expected 1–384 hot blocks")
    machine = Machine(rom, schedule, runtime=True)
    capacity = schedule.blocks_per_scan * rt.BATCH
    limit = min(d.MAX_BLOCK, capacity)
    candidates = {}
    counts = Counter()
    edges = Counter()
    previous = None

    def visit(state):
        nonlocal position, remaining, previous
        used = position % capacity
        position += 1
        if remaining:
            remaining -= 1
            return
        pc = state[PC]
        if state["GbHalted"] or pc >= len(rom):
            previous = None
            return
        if pc not in candidates:
            candidates[pc] = translate(rom, pc, limit)
        block = candidates[pc]
        # Match the controller's scan guard. If the candidate doesn't
        # fit, the next instruction may be a useful entry in its own right.
        if not block.size or used + block.size > capacity:
            previous = None
            return
        counts[pc] += 1
        if used and previous is not None:
            edges[previous, pc] += 1
        remaining = block.size - 1
        previous = pc

    position = remaining = 0
    machine.frame(on_step=visit)
    for keys in buttons:
        position = remaining = 0
        machine.frame(keys, on_step=visit)
    ranked = sorted(
        counts, key=lambda pc: counts[pc] * candidates[pc].size, reverse=True
    )
    blocks = {pc: candidates[pc] for pc in ranked[:budget]}
    link(blocks, counts, edges, capacity)
    return blocks


def link(blocks, counts, edges, capacity):
    """Join hot paths, keeping one copy of each body and limiting nesting."""
    paths = {pc: [pc] for pc in blocks}
    for (src, dst), hits in edges.most_common():
        if src not in paths or dst not in paths:
            continue
        left, right = paths[src], paths[dst]
        if (
            left is right
            or left[-1] != src
            or right[0] != dst
            or len(left) + len(right) > 4
            or sum(blocks[pc].size for pc in left + right) > capacity
        ):
            continue
        # Side entries use the interpreter. Only absorb a section when
        # almost all entries come from this edge and it is usually taken.
        if hits < 2 or hits * 10 < 9 * counts[dst] or hits * 2 < counts[src]:
            continue
        if writes(blocks[src].actions, rt.WRITE) or writes(
            blocks[src].actions, "GbYield"
        ):
            continue
        blocks[src].successor = dst
        left.extend(right)
        for pc in right:
            paths[pc] = left


def traces(blocks, capacity):
    """Lower guarded links to the same IR as the individual instructions."""
    linked = {block.successor for block in blocks.values()}
    for pc, first in blocks.items():
        if pc in linked:
            continue
        actions = list(first.actions)
        body = actions
        block = first
        span = first.size
        while block.successor is not None:
            target = block.successor
            span += blocks[target].size
            assert span <= capacity
            guard = Expr(
                "AND", Expr("=", PC, target), Expr("<", "GbBatch", capacity - span + 1)
            )
            if writes(block.actions, rt.FAULT):
                guard = Expr("AND", guard, Expr("=", rt.FAULT, 0))
            block = blocks[target]
            more = [Store("GbSpan", span), *block.actions]
            body.append(Branch(guard, more, []))
            body = more
        yield pc, Block(first.size, forward(actions, {}))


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

    yield from tree(sorted(traces(blocks, capacity)), pad)
