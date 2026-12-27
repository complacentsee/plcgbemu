"""Build-time specialization of immutable ROM paths in the bounded runtime."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import partial

from . import decode as d
from . import runtime as rt
from .compiler import PAIRS, PC, A, extended, pair, set_pair
from .ir import Branch, Call, CopyOam, Expr, Store, mem
from .model import Machine
from .optimize import forward, prune, reads

MAX_BLOCKS = 384
MAX_ROM_BLOCKS = 576


@dataclass
class Block:
    size: int
    actions: list
    successor: int | None = None
    side_entry: bool = False
    direct_hits: int = 0


def writes(actions, tag):
    for action in actions:
        if isinstance(action, Call) and tag in action.outputs:
            return True
        if isinstance(action, CopyOam) and tag in ("GbAddr", "GbTmp"):
            return True
        if isinstance(action, Store) and action.target == tag:
            return True
        if isinstance(action, Branch) and (
            writes(action.yes, tag) or writes(action.no, tag)
        ):
            return True
    return False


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
            if not rt.plain_ram(address):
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


def profile(rom, schedule, buttons, budget, *, rom_aot=False):
    maximum = MAX_ROM_BLOCKS if rom_aot else MAX_BLOCKS
    if not 1 <= budget <= maximum:
        raise ValueError(f"expected 1–{maximum} hot blocks")
    machine = Machine(rom, schedule, runtime=True)
    capacity = schedule.blocks_per_scan * rt.BATCH
    limit = min(d.MAX_BLOCK, capacity)
    candidates = {}
    pending_writes = set()
    counts = Counter()
    lengths = defaultdict(Counter)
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
            if rom_aot and writes(candidates[pc].actions, rt.WRITE):
                pending_writes.add(pc)
        block = candidates[pc]
        # Train on the prefix that actually fits. Never score a link across
        # a scan boundary. The emitted trace still checks PC and capacity.
        size = min(block.size, capacity - used)
        if not size or (not rom_aot and size != block.size):
            previous = None
            return
        counts[pc] += 1
        if rom_aot:
            lengths[pc][size] += 1
        if (
            used
            and previous is not None
            and (previous not in pending_writes or work_ram(state))
        ):
            edges[previous, pc] += 1
        remaining = size - 1
        previous = pc

    position = remaining = 0
    machine.frame(on_step=visit)
    for keys in buttons:
        position = remaining = 0
        machine.frame(keys, on_step=visit)
    # Keep just one version per PC. A rare short scan should not truncate
    # a section that usually runs in full.
    shortened = set()
    for pc, samples in lengths.items():
        length = samples.most_common(1)[0][0]
        if length != candidates[pc].size:
            candidates[pc] = translate(rom, pc, length)
            shortened.add(pc)
    # Only full sections had room for a successor during training. Their
    # outgoing edges describe a different ending PC from a shorter prefix.
    if shortened:
        edges = Counter(
            {edge: n for edge, n in edges.items() if edge[0] not in shortened}
        )
    ranked = sorted(
        counts, key=lambda pc: counts[pc] * candidates[pc].size, reverse=True
    )
    blocks = {pc: candidates[pc] for pc in ranked[:budget]}
    link(blocks, counts, edges, capacity, rom_aot=rom_aot)
    if rom_aot:
        # Keep a single section available for common jumps into a chain.
        # Never duplicate the rest of the chain or grow the set of PCs.
        scores = {}
        for pc, block in blocks.items():
            block.direct_hits = counts[pc]
        for src, block in blocks.items():
            dst = block.successor
            if dst is not None and blocks[dst].size > 1:
                other = counts[dst] - edges[src, dst]
                blocks[dst].direct_hits = other
                if other >= 2:
                    scores[dst] = other * blocks[dst].size
        for pc in sorted(scores, key=scores.get, reverse=True)[: len(blocks) // 8]:
            blocks[pc].side_entry = True
    return blocks


def work_ram(state):
    # At the next interpreter step an echo write has already been mapped.
    return 0xC000 <= state[rt.WRITE] < 0xE000


def link(blocks, counts, edges, capacity, *, rom_aot=False):
    """Join hot paths, limiting nesting and charging each section once."""
    paths = {pc: [pc] for pc in blocks}
    for (src, dst), hits in edges.most_common():
        if src not in paths or dst not in paths:
            continue
        left, right = paths[src], paths[dst]
        if (
            left is right
            or left[-1] != src
            or right[0] != dst
            or len(left) + len(right) > (8 if rom_aot else 4)
            or sum(blocks[pc].size for pc in left + right) > capacity
        ):
            continue
        # Side entries can be expensive. Only absorb a section when
        # almost all entries come from this edge and it is usually taken.
        if hits < 2 or hits * 10 < 9 * counts[dst] or hits * 2 < counts[src]:
            continue
        if writes(blocks[src].actions, "GbYield"):
            continue
        if not rom_aot and writes(blocks[src].actions, rt.WRITE):
            continue
        blocks[src].successor = dst
        left.extend(right)
        for pc in right:
            paths[pc] = left


# Only used under a C000..FDFF guard. Fold the echo into its work RAM alias.
WORK_ADDRESS = Expr("AND", rt.WRITE, 0xDFFF)


def touches(op):
    """Scalar dependencies on either path, including indirect addresses."""
    if isinstance(op, Store):
        return reads(op.target) | reads(op.source)
    if isinstance(op, Branch):
        return reads(op.cond).union(*(touches(a) for a in op.yes + op.no))
    if isinstance(op, Call):
        return op.inputs | op.outputs
    return reads(op.page) | {"GbAddr", "GbTmp", "GbOffset"}


def exit_target(op):
    """Return the sole register written by a movable computation."""
    if isinstance(op, Store) and register_only(op.source):
        return op.target if isinstance(op.target, str) else None
    if isinstance(op, Branch) and len(op.yes) == len(op.no) == 1:
        left, right = op.yes[0], op.no[0]
        if isinstance(left, Store) and isinstance(right, Store):
            tag = exit_target(left)
            if (
                tag in ("GbCarry", "GbNH")
                and exit_target(right) == tag
                and register_only(op.cond)
            ):
                return tag
    return None


def register_only(expr):
    if not isinstance(expr, Expr):
        return True
    return (
        expr.op not in ("[]", "rom", "table")
        and register_only(expr.left)
        and register_only(expr.right)
    )


def defer_exits(actions):
    """Compute state killed by the next section only when the link fails."""
    if not actions or not isinstance(actions[-1], Branch):
        return actions
    link = actions[-1]
    if link.no or "GbBatch" not in reads(link.cond):
        return actions
    # prune records which incoming values are overwritten before any read
    # on every path through the successor, including all of its early exits.
    dead = set()
    more = prune(defer_exits(link.yes), dead, keep_nh=False)
    later = reads(link.cond)
    keep, exit_only = [], []
    for op in reversed(actions[:-1]):
        tags = touches(op)
        target = exit_target(op)
        # Reads may share an input. Only a write can invalidate it before
        # the exit. Keep both read and write barriers on the destination.
        if (
            target in dead
            and target not in later
            and not any(writes(keep, tag) for tag in tags & later)
        ):
            exit_only.append(op)
        else:
            keep.append(op)
            later.update(tags)
    return [*reversed(keep), Branch(link.cond, more, exit_only[::-1])]


def traces(blocks, capacity, *, rom_aot=False):
    """Lower guarded links to the same IR as the individual instructions."""
    linked = {block.successor for block in blocks.values()}
    for pc, first in blocks.items():
        if pc in linked:
            if first.side_entry:
                yield (
                    pc,
                    Block(first.size, [Store("GbSpan", first.size), *first.actions]),
                )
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
            more = []
            if writes(block.actions, rt.WRITE):
                guard = Expr("AND", guard, rt.within(rt.WRITE, 0xC000, 0xFE00))
                # Commit before any subsequent read. On a guard miss the
                # shared bus handler still owns the original pending write.
                more.extend([Store(mem(WORK_ADDRESS), rt.DATA), Store(rt.WRITE, 0)])
            block = blocks[target]
            more.extend([Store("GbSpan", span), *block.actions])
            body.append(Branch(guard, more, []))
            body = more
        actions = [Store("GbSpan", first.size), *forward(actions, {})]
        if rom_aot:
            actions = defer_exits(actions)
        yield pc, Block(first.size, actions)


def dispatch(blocks, pad, record, capacity, *, rom_aot=False, bulk_dma=False):
    """Bound the miss cost for a sparse set of PCs without a 32K lookup table."""

    # With a larger profile a fifth CASE arm can avoid an extra tree
    # level. Rank the checks inside each leaf by visits from outside the
    # chain. The split points still use sorted addresses.
    large = rom_aot and len(blocks) > MAX_BLOCKS
    leaf_size = 5 if large else 4

    def tree(entries, indent):
        if len(entries) > leaf_size:
            middle = len(entries) // 2
            yield f"{indent}IF GbPC < {entries[middle][0]} THEN"
            yield from tree(entries[:middle], indent + "    ")
            yield f"{indent}ELSE"
            yield from tree(entries[middle:], indent + "    ")
            yield f"{indent}END_IF;"
            return
        if large:
            entries = sorted(
                entries, key=lambda e: blocks[e[0]].direct_hits, reverse=True
            )
        yield f"{indent}CASE GbPC OF"
        for pc, block in entries:
            yield f"{indent}    {pc}:"
            body = indent + "        "
            if block.size > 1:
                yield f"{body}IF GbBatch <= {capacity - block.size} THEN"
                body += "    "
            for action in block.actions:
                yield from action.st(body, record, bulk_dma=bulk_dma)
            if block.size > 1:
                yield f"{indent}        END_IF;"
        yield f"{indent}END_CASE;"

    yield from tree(sorted(traces(blocks, capacity, rom_aot=rom_aot)), pad)
