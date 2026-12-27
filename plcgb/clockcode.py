"""Execute ROM instructions up to the next observable clock boundary.

Each window can mix translated blocks and single instructions. The first
instruction that would leave the window runs on the normal scheduler if
there is no room at the next dispatch either.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import partial

from . import cycle as c
from . import decode as d
from . import runtime as rt
from .aot import writes
from .compiler import high, mask
from .ir import Branch, Exit, While
from .ir import Expr as E
from .ir import Store as S
from .optimize import prune, simplify

MAX_BLOCKS = 256
CONDITIONAL = (d.JP | d.JR) - {0xC3, 0x18}
# Bound an LCD-on dispatch to 64 instructions. Startup and bulk memory
# loops with the LCD off can otherwise dominate a controller scan.
WINDOW = 256
LCD_OFF_WINDOW = 128
BARRIER = {0xFB, 0xF3, 0x76, 8, d.RETI}
PAIR = (d.POP | d.PUSH | d.CALLS | d.RST | d.RET | {0xF1, 0xF5}) - BARRIER
# Paired accesses are legal only after checking SP at runtime. End
# translated blocks before them so a preceding op can still change SP.
STOP = BARRIER | PAIR
CONDITIONAL_PAIR = (d.CALLS | d.RET) - {d.CALL, 0xC9, d.RETI}
TRAINED = 1 << 15
STACK = 1 << 30
SPAN_MASK = 0x3F0000
# Compare and accumulate in the fields' original units. Only convert
# elapsed dots at a bus read or when leaving the window. The longest
# deadline is 257 * DOT_UNIT and the largest selector is 255 * ID_UNIT.
ID_UNIT = 1 << 22
DOT_UNIT = 1 << 16
ROW_MASK = 240 * ID_UNIT + TRAINED
COLUMN_MASK = 15 * ID_UNIT
DISPATCH_KEY = mask("GbCode", ROW_MASK)
COLUMN_KEY = mask("GbCode", COLUMN_MASK)


def decode(rom, start):
    """Yield (physical PC, opcode, literal, worst cumulative dots).

    Keep the last two bytes in every bank on the regular fetch path.
    Its operand latches can include bytes from another mapping.
    """
    pos = start
    limit = (pos // d.BANK + 1) * d.BANK
    dots = 0
    for _ in range(7):
        if pos + 3 > limit:
            break
        op = rom[pos]
        if op == 0xCB:
            if rom[pos + 1] & 7 == 6:
                break
        elif op not in rt.SIZES or op in STOP:
            break
        dots += rt.clocks(op)
        if dots > 48:
            break
        end = pos + rt.SIZES[op]
        yield (
            pos,
            op,
            int.from_bytes(rom[pos + 1 : end], "little"),
            dots + (4 if op in CONDITIONAL else 0),
        )
        if (
            op in d.ENDS
            or op == 0xE9
            or (op != 0xCB and writes(c.operation(op, c.read_port), c.WRITE))
        ):
            break
        pos = end


def timer_period():
    # The TAC-selected divider bit falls once every two half-periods.
    return E("*", "GbTimerBit", 2)


def falling_edge(phase, elapsed):
    # At most one wrap of the selected divider period. The final
    # phase is below elapsed iff this interval included the wrap.
    return E("<", mask(phase, E("-", timer_period(), 1)), elapsed)


def read(offset, *, banked, when, io_only=False):
    # Compute the bus time at this particular load. Offsets in a
    # trained block already include the preceding instructions.
    elapsed = E("+", E("/", "GbStride", DOT_UNIT), when)
    tick = E("+", c.DIV, elapsed)
    end = E("+", c.DOT, elapsed)
    # Mode 2 locks VRAM at dot 80, four dots before STAT shows
    # mode 3. Both regions remain inaccessible on the HBlank edge.
    blocked = c.both(c.eq(c.MODE, 3), E("<", end, E("+", "GbBlank", 1)))
    search = c.eq(c.MODE, 2)
    vram = c.either(c.both(search, E(">", end, 79)), blocked)
    oam = c.either(c.either(search, blocked), E(">", end, 455))
    status = [
        Branch(c.both(search, E(">", end, 83)), [S(c.DATA, c.either(c.DATA, 3))], []),
        Branch(
            c.both(c.eq(c.MODE, 3), E(">", end, "GbBlank")),
            [S(c.DATA, mask(c.DATA, 252))],
            [],
        ),
        Branch(
            E(">", end, 455),
            [
                S(c.DATA, mask(c.DATA, 248)),
                Branch(E(">", end, 456), [c.inc(c.DATA, 2)], []),
            ],
            [],
        ),
    ]
    io = [
        Branch(c.eq(rt.ADDR, 0xFF41), status, []),
        Branch(
            c.eq(rt.ADDR, 0xFF44),
            [Branch(E(">", end, 455), [S(c.DATA, E("+", c.LINE, 1))], [])],
            [],
        ),
        Branch(c.eq(rt.ADDR, 0xFF00), c.bus(0xFF00, dest=c.DATA), []),
        Branch(
            c.eq(rt.ADDR, 0xFF05),
            [
                Branch(
                    c.both(c.ne("GbTimerBit", 0), falling_edge(tick, elapsed)),
                    [c.inc(c.DATA)],
                    [],
                )
            ],
            [],
        ),
        Branch(c.eq(rt.ADDR, 0xFF04), [S(c.DATA, high(tick))], []),
    ]
    # LDH already selected FF00–FF7F. Its HRAM and IE reads never
    # enter this callback. Other loads can reach the entire address space.
    if io_only:
        return io

    # GbData already holds the byte at the logical address. WRAM,
    # HRAM and IE need no correction. Dispatch other ranges once.
    addr = rt.ADDR
    denied = [S(c.DATA, 255)]
    echo_or_io = Branch(
        E("<", addr, 0xFE00),
        [S(c.DATA, c.mem(E("-", addr, 0x2000)))],
        [
            Branch(
                E("<", addr, 0xFF00),
                [Branch(c.either(E(">", addr, 0xFE9F), oam), denied, [])],
                [Branch(E("<", addr, 0xFF80), io, [])],
            )
        ],
    )
    upper = [Branch(E(">", addr, 0xDFFF), [echo_or_io], [])]
    locked = [Branch(vram, denied, [])]
    cart = [Branch(c.eq("GbRam", 0), denied, [])]
    bank = [
        Branch(
            E(">", addr, 0x3FFF),
            [S(c.DATA, E("table", E("+", addr, "GbOffset"), "GbRom"))],
            [],
        )
    ]
    lower = [
        Branch(
            E("<", addr, 0x8000),
            bank if banked else [],
            [Branch(E("<", addr, 0xA000), locked, cart)],
        )
    ]
    return [Branch(E("<", addr, 0xC000), lower, upper)]


def access(address, source=None, dest=c.A, *, offset, port):
    """Let the timed port apply all read corrections in one address lookup."""
    if source is not None:
        return rt.access(address, source)
    return [S(rt.ADDR, address), S(c.DATA, c.mem(rt.ADDR)), *port(offset), S(dest, c.DATA)]


def actions(op, banked, dots):
    port = partial(read, banked=banked, when=dots, io_only=op in (0xF0, 0xF2))
    ops = c.operation(op, port, memory=access)
    if op not in CONDITIONAL:
        return ops
    # The dispatcher adds the full reserved cost after this arm. Deduct
    # the unused last tick here, after all timed reads in the block.
    (cond,) = ops
    assert cond.yes[0] == rt.tick(4) and not cond.no
    return [Branch(cond.cond, cond.yes[1:], [c.inc("GbStride", -4 * DOT_UNIT)])]


def prefix(code):
    # Reuse the register-only arms of the shared decoder, including
    # its selector, scratch and result latches.
    sel = code & 7
    assert sel != 6
    _, fetch, operation, commit = rt.prefix(charge=False)
    ops = [S(rt.SEL, sel), *fetch.arms[sel], *operation.arms[code & 248]]
    if code & 192 != 64:
        ops.extend(commit.yes[0].arms[sel])
    return ops


def logical(pos):
    return pos if pos < 2 * d.BANK else d.BANK + pos % d.BANK


def chunks(block, banked, *, shared=False):
    """Lower instructions, combining consecutive identical INC/DEC pairs."""

    def advance(pos, size):
        if not shared:
            return [S(c.PC, logical(pos) + size)]
        # Only the final instruction may use the fall-through PC. A
        # relative jump must start from this copy of the block.
        if pos != block[-1][0]:
            return []
        return [c.inc(c.PC, pos + size - block[0][0])]

    i = 0
    while i < len(block):
        pos, op, arg, dots = block[i]
        i += 1
        if op in d.PAIR_STEP and i < len(block) and block[i][1] == op:
            first = pos
            while i < len(block) and block[i][1] == op:
                pos = block[i][0]
                i += 1
            # Pair steps have no bus or flag effects. Wrap before the last
            # step to preserve its exact unmasked result in GbTmp.
            name = c.PAIRS[op >> 4]
            sign = "-" if op & 8 else "+"
            before = mask(E(sign, c.pair(name), pos - first), 65535)
            yield [*c.set_pair(name, E(sign, before, 1)), *advance(pos, 1)]
            continue
        yield [
            S(c.OP, op),
            S(c.LO, arg & 255),
            S(c.WORD, arg),
            *advance(pos, rt.SIZES[op]),
            *(prefix(arg) if op == 0xCB else actions(op, banked, dots)),
        ]


def counter_loop(block, parts):
    """Recognize INC/DEC r followed by JR/JP NZ back to this entry."""
    pos, jump, arg, _ = block[-1]
    if len(block) < 2 or jump not in (0x20, 0xC2):
        return None
    target = arg
    if jump == 0x20:
        target = (logical(pos) + 2 + (arg if arg < 128 else arg - 256)) & 65535
    if target != logical(block[0][0]):
        return None
    op = block[-2][1]
    if op & 0xC6 != 0x04:
        return None
    reg = rt.REGS[(op >> 3) & 7]
    if not reg or any(writes(part, reg) for part in parts[:-2]):
        return None
    # DEC stops at 1 before the last trip. INC stops at 255.
    return c.ne(reg, 1 if op & 1 else 255)


def body(block, banked, *, shared=False):
    parts = list(chunks(block, banked, shared=shared))
    _, op, arg, dots = block[-1]
    ops = [action for part in parts for action in part]
    ops.append(S("GbLastPlan", c.descriptor(op) + arg))
    # prune also reports which incoming values the next trip overwrites
    # before reading. Keep the final trip's flag and scratch writes.
    dead = {c.OP, c.LO, c.WORD}
    final = prune(simplify(ops), dead, keep_nh=False)
    repeat = counter_loop(block, parts)
    if repeat is None:
        return final
    # decode ends a block on a store or control transfer. Earlier trips
    # can read live data but cannot change the mapping or write memory.
    # Charge each trip before the next one's timed reads. Reserve the
    # worst-case duration of both this taken trip and the final one.
    prefix_ops = [action for part in parts[:-1] for action in part]
    work = prune(simplify(prefix_ops), dead | {c.OP, c.LO, c.WORD, c.PC}, keep_nh=False)
    cost = dots * DOT_UNIT
    room = E("<", E("+", "GbStride", 2 * cost), "GbRoom")
    return [While(c.both(repeat, room), [*work, c.inc("GbStride", cost)]), *final]


def profile(rom, schedule, buttons, budget, *, visits=None):
    """Return physical entry addresses. Training affects selection only."""
    from .model import Machine

    if not 1 <= budget <= MAX_BLOCKS:
        raise ValueError("clocked hot block limit must be 1–256")
    model = Machine(
        rom, schedule, runtime=True, clocked=True, rom_aot=True, skip_idle=True
    )
    counts = Counter()
    starts = Counter()
    candidates = {}
    remaining = 0

    def sample(s):
        nonlocal remaining
        remaining -= s.get("GbStride", 4)
        pc = s[c.PC]
        if pc >= 32766 or s[c.WAIT] or s[c.STALL] or s["GbHalted"] or s["GbDma"]:
            return
        if pc >= d.BANK:
            pc += s["GbOffset"]
            if pc < d.BANK:
                return
        # Include ordinary entries such as stack instructions that
        # cannot start a trained block. Count physical sites separately.
        if visits is not None:
            visits[pc] += 1
        if pc not in candidates:
            candidates[pc] = tuple(decode(rom, pc))
        block = candidates[pc]
        if (
            not block
            or s["GbEnable"]
            or s["GbBug"]
            or s["GbLate"]
            or s["GbReload"]
            or s["GbSerial"]
        ):
            return
        span = block[-1][3]
        dot = s[c.DOT]
        end = dot + span
        if not (
            dot > 0
            and end < 80
            or dot >= 84
            and end < (s["GbBlank"] if s[c.MODE] == 3 else 456)
        ):
            return
        bit = s["GbTimerBit"]
        if bit and span >= bit - (s[c.DIV] & (bit - 1)):
            return
        counts[pc] += 1
        if remaining <= 0:
            starts[pc] += 1
            remaining = span

    for key in bytes(1) + buttons:
        remaining = 0
        model.frame(key, on_step=sample)

    # Prefer starts that were reachable after charging the previous
    # candidate's full duration. Retain some credit for side entries,
    # which can also be reached when an earlier block is interrupted.
    def score(pc):
        return (counts[pc] + 6 * starts[pc]) * (2 * len(candidates[pc]) - 1)

    # Pool demand for byte-identical blocks. Keep one physical start
    # per handler so the linker can decode it from the current image.
    selected = {}
    weights = Counter()
    for pc in counts:
        key = sequence(rom, candidates[pc]) or pc
        selected.setdefault(key, pc)
        weights[key] += score(pc)
    return tuple(selected[key] for key, _ in weights.most_common(budget))


def dispatch_pc(state):
    """Physical PC after the ROM, bank and stack guards have passed."""
    pc = state[c.PC]
    return pc if pc < d.BANK else pc + state["GbOffset"]


def train(rom, schedule, buttons, budget):
    """Choose blocks, then count the handlers actually reached with them."""
    if not budget:
        return (), None
    starts = profile(rom, schedule, buttons, budget)
    if not starts:
        return (), None

    from .cycle_eval import compile_actions
    from .model import Machine

    # A translated block can absorb several instruction starts. Ordering
    # the CASE labels by raw fetches would count these again, as well as
    # instructions that ran on the single-instruction fallback.
    visits = Counter()

    def record(state):
        visits[dispatch_pc(state)] += 1

    model = Machine(
        rom, schedule, runtime=True, clocked=True, rom_aot=True,
        skip_idle=True, clock_blocks=starts,
    )
    model.cycle_step = compile_actions(model.actions, case_probe=(DISPATCH_KEY, record))
    for key in bytes(1) + buttons:
        model.frame(key)
    return starts, visits


@dataclass(frozen=True)
class Layout:
    """Hashable dispatch inputs for the cached clocked step generator."""

    blocks: tuple
    weights: tuple
    rows: tuple
    shared: frozenset[int]


def sequence(rom, block):
    """A byte-identical sequence can use the same code at different PCs."""
    last, op, _, _ = block[-1]
    # JP NZ can be a counted loop at one address but not another.
    # Ordinary single instructions already have a common handler.
    if len(block) < 2 or op == 0xC2:
        return None
    return bytes(rom[block[0][0] : last + rt.SIZES[op]])


def share_entries(rom, blocks, entries):
    """Link matching bytes without changing any single-instruction plan."""
    # table() installed all explicit starts first. Preserve those even
    # when a shorter sequence also matches at one of their addresses.
    shared = set()
    rom = bytes(rom)
    for block in blocks:
        key = sequence(rom, block)
        if key is None:
            continue
        origin = block[0][0]
        # The last opcode still needs two lookahead bytes in its bank.
        limit = d.BANK - 2 - (block[-1][0] - origin)
        pc = rom.find(key)
        while pc >= 0:
            if pc % d.BANK < limit and not (entries[pc] & TRAINED):
                entries[pc] = (entries[pc] & 32767) | (entries[origin] & ~32767)
                shared.add(origin)
            pc = rom.find(key, pc + 1)
    return frozenset(shared)


def link(rom, starts, image, *, visits=None):
    """Decode from this machine's cartridge, never from a recorded trace."""
    if len(starts) > MAX_BLOCKS or len(set(starts)) != len(starts):
        raise ValueError("invalid clocked block count or duplicate entry")
    blocks = []
    for pc in starts:
        if type(pc) is not int or not 0 <= pc < len(rom):
            raise ValueError("invalid clocked ROM address")
        block = tuple(decode(rom, pc))
        if not block:
            raise ValueError("not a clocked block entry")
        blocks.append(block)
    entries = table(image["GbEntry"], blocks, rom)
    shared = share_entries(rom, blocks, entries)
    image["GbEntry"] = entries
    weights = Counter()
    for pc, hits in (visits or {}).items():
        code = entries[pc]
        if code >= DOT_UNIT:
            weights[code & (ROW_MASK | COLUMN_MASK)] += hits

    if not weights:
        return Layout(tuple(blocks), (), ROWS, shared)

    # A rarely used row can still have a cheaper first slot than the
    # last slot of a busy row. Include real handlers with zero visits
    # so they can trade places, but never allocate padding in a short row.
    for slot in SELECTOR.values():
        weights.setdefault(slot * ID_UNIT, 0)
    for slot in range(len(blocks)):
        weights.setdefault(TRAINED | (slot * ID_UNIT), 0)
    slots = arrange(weights)
    rows = [list(row) for row in ROWS]
    trained = blocks.copy()
    targets = {}
    for dst, src in slots.items():
        if dst & TRAINED:
            trained[dst // ID_UNIT] = blocks[src // ID_UNIT]
        else:
            r, col = divmod(dst // ID_UNIT, 16)
            i, j = divmod(src // ID_UNIT, 16)
            rows[r][col] = ROWS[i][j]
        targets[src] = dst
    for pc, code in enumerate(entries):
        # A barrier has no selector, even if ordinary slot zero moved.
        if code >= DOT_UNIT:
            key = code & (ROW_MASK | COLUMN_MASK)
            entries[pc] = (code ^ key) | targets.get(key, key)
    ranked = tuple(sorted((dst, weights[src]) for dst, src in slots.items() if weights[src]))
    return Layout(tuple(trained), ranked, tuple(map(tuple, rows)), shared)


def arrange(weights):
    """Assign frequent handlers to slots near the front of both CASE searches.

    Only exchange handlers with identical row setup. A slot's
    estimated cost is its row rank plus its rank within that row. Packing
    can change the order of the rows, so recompute ranks after each pass.
    """
    rows = defaultdict(list)
    for key in weights:
        rows[key & ROW_MASK].append(key)
    slots = {key: key for key in weights}
    while True:
        groups = defaultdict(list)
        totals = {r: sum(weights[slots[k]] for k in cols) for r, cols in rows.items()}
        for rank, row in enumerate(sorted(rows, key=lambda r: (-totals[r], r))):
            if row & TRAINED:
                size = 0
            else:
                ops = ROWS[row // (16 * ID_UNIT)]
                if ops == HL_READ:
                    continue
                size = rt.SIZES[ops[0]]
            keys = sorted(rows[row], key=lambda k: (-weights[slots[k]], k))
            groups[size].extend((rank + i, -weights[slots[k]], k) for i, k in enumerate(keys))

        changed = False
        for group in groups.values():
            # Keep the current placement on ties. Each move then strictly
            # lowers the weighted rank sum, which is bounded below by zero.
            targets = [k for _, _, k in sorted(group)]
            order = sorted(targets, key=lambda k: -weights[slots[k]])
            if order != targets:
                slots.update({dst: slots[src] for dst, src in zip(targets, order)})
                changed = True
        if not changed:
            return slots


def stack(op):
    """Execute a complete pair in plain RAM, with the normal stack latches."""
    plan = c.stack_cases()[op]
    if op in CONDITIONAL_PAIR:
        (cond,) = plan
        # Conditional calls and returns already reserved the extra
        # twelve dots. Do not also add them to the ordinary WAIT latch.
        assert cond.yes[0] == c.inc(c.WAIT, 12)
        plan = cond.yes[1:]
    word = "GbStackWord"
    if op in d.RET | d.POP | {0xF1}:
        operation = [
            S(rt.ADDR, E("+", c.SP, 1)),
            S(c.DATA, c.mem(rt.ADDR)),
            S(word, E("+", c.mem(c.SP), E("*", c.DATA, 256))),
            c.inc(c.SP, 2),
            S("GbFetch", 0 if op in d.RET else 4),
        ]
    else:
        operation = [
            c.store_ram(E("-", c.SP, 1), high(word)),
            c.inc(c.SP, -2),
            S(c.WRITE, c.SP),
            S(c.DATA, mask(word)),
        ]
    pair = [*plan, *operation, *c.operation(op, c.read_port)]
    if op in CONDITIONAL_PAIR:
        pair = [
            Branch(cond.cond, pair, [S("GbTaken", 0), c.inc("GbStride", -12 * DOT_UNIT)])
        ]
    # Fold the known taken path into the operation. A failed condition
    # overrides GbTaken and leaves the stack untouched.
    return simplify([S("GbTaken", 1), *pair])


# These register loads and ALU operations all begin with the same
# read through HL at dot 8. Post-indexed and read/modify/write
# instructions retain their own bus operations.
HL_READ = tuple(op for op in range(0x46, 0xC0, 8) if op != d.HALT)


def dispatch_rows():
    """Group ordinary instructions by shared setup, 16 selectors per row."""
    ops = rt.SIZES.keys() - BARRIER
    rows = []
    for size in (3, 2, 1):
        group = [op for op in ops if rt.SIZES[op] == size and op not in HL_READ]
        # Keep the stack instructions adjacent at the front of each group.
        group.sort(key=lambda op: (op not in PAIR, op))
        rows.extend(tuple(group[i : i + 16]) for i in range(0, len(group), 16))
    rows.append(HL_READ)
    if len(rows) > 16:
        raise ValueError("clocked opcode selector overflow")
    return tuple(rows)


ROWS = dispatch_rows()
SELECTOR = {op: 16 * i + j for i, row in enumerate(ROWS) for j, op in enumerate(row)}


def table(packed, blocks, rom):
    """Keep the single-plan fallback in bits 0–14 for every physical PC.

    Bit 15 marks a trained entry. Bits 16–21 reserve its worst-case dots.
    Bits 22–29 select the block or ordinary dispatch slot. Bit 30
    requires a stack guard. Zero duration ends a window.
    """
    result = [word >> shift & 32767 for word in packed for shift in (0, 16)]
    for i, op in enumerate(rom):
        if i % d.BANK >= d.BANK - 2 or op not in rt.SIZES or op in BARRIER:
            continue
        # A CB instruction selecting (HL) needs the ordinary memory bus.
        # Register operands all take eight dots and can share one handler.
        if op == 0xCB and rom[i + 1] & 7 == 6:
            continue
        span = rt.clocks(op) + (
            4 if op in CONDITIONAL else 12 if op in CONDITIONAL_PAIR else 0
        )
        result[i] |= (SELECTOR[op] << 22) | (span << 16) | (STACK if op in PAIR else 0)
    for i, block in enumerate(blocks):
        pos = block[0][0]
        result[pos] = (
            (result[pos] & 32767) | TRAINED | (i << 22) | (block[-1][-1] << 16)
        )
    return result


def dispatch(layout, banked):
    """Use one row and one column lookup for either kind of entry.

    The row includes the trained bit. Keep the masks in their original
    positions so Logix can select both levels directly from GbCode.
    """
    rows = {}
    code = "GbCode"
    blocks = layout.blocks
    weights = dict(layout.weights)
    totals = Counter()
    for key, hits in weights.items():
        totals[key & ROW_MASK] += hits

    def columns(row, group):
        # Preserve numeric order on ties, including unobserved entries.
        keys = sorted(group, key=lambda col: (-weights.get(row | col, 0), col))
        return rt.Case(COLUMN_KEY, {col: group[col] for col in keys})

    for i, row in enumerate(layout.rows):
        size = rt.SIZES[row[0]]
        setup = []
        if size > 1:
            setup.append(S("GbLastPlan", E("table", mask(code, 32767), "GbPlan")))
        if size == 2:
            setup.append(S(c.LO, mask("GbLastPlan")))
        elif size == 3:
            setup.append(S(c.WORD, mask("GbLastPlan", 65535)))
        setup.append(c.inc(c.PC, size))
        # LD A,(HL) ends with the writeback to A. Share just the
        # bus prefix, leaving every destination and ALU operation intact.
        load = actions(0x7E, banked, 8)[:-1] if row == HL_READ else []
        group = {}
        for column, op in enumerate(row):
            assert rt.SIZES[op] == size
            if op == 0xCB:
                ops = rt.prefix(charge=False, registers_only=True)
            elif op in PAIR:
                ops = stack(op)
            else:
                ops = actions(op, banked, rt.clocks(op))
            if op in CONDITIONAL_PAIR:
                ops.insert(0, S("GbStack", 0))
            assert ops[: len(load)] == load
            # A single-byte instruction has a constant plan, including
            # NOP. Only longer instructions need a plan-table read.
            tail = ops[len(load) :]
            if size == 1:
                tail = [*tail, S("GbLastPlan", c.descriptor(op))]
            group[column * ID_UNIT] = tail
        key = 16 * i * ID_UNIT
        rows[key] = [*setup, *load, columns(key, group)]
    for start in range(0, len(blocks), 16):
        group = {
            j * ID_UNIT: body(block, banked, shared=block[0][0] in layout.shared)
            for j, block in enumerate(blocks[start : start + 16])
        }
        key = start * ID_UNIT + TRAINED
        rows[key] = [columns(key, group)]
    keys = sorted(rows, key=lambda row: (-totals[row], row))
    return rt.Case(DISPATCH_KEY, {row: rows[row] for row in keys})


def latches():
    """Restore the final instruction's exact decoder state before returning.

    Within a window only immediate consumers need LO or WORD. Stack
    operations set their own flags, which survive only if they are last.
    """
    return [
        S(c.OP, E("/", mask("GbLastPlan", 0xFF0000), 65536)),
        S(c.WORD, mask("GbLastPlan", 65535)),
        S(c.LO, mask(c.WORD)),
        S("GbCost", E("/", mask("GbLastPlan", 0x7F000000), 16777216)),
        Branch(
            c.eq(E("table", c.OP, "GbStackOps"), 0),
            [S("GbStack", 0), S("GbTaken", 1)],
            [],
        ),
    ]


def time_limit(room, *, vblank=False):
    # Admit at most one falling edge. With TIMA at 255, stop strictly
    # before overflow so the four-dot path handles reload and interrupt
    # timing. Otherwise a full period, including its last dot, is safe.
    period = timer_period()
    until_fall = E("-", period, mask(c.DIV, E("-", period, 1)))

    def cap(limit):
        return Branch(E("<", limit, room), [S(room, limit)], [])

    timer_limit = Branch(
        c.eq(c.TIMA, 255),
        [cap(until_fall)],
        [cap(E("+", period, 1))],
    )
    timer = Branch(c.ne("GbTimerBit", 0), [timer_limit], [])
    end_of_line = [S(room, E("-", 456, c.DOT)), cap(WINDOW + 1)]
    if vblank:
        return [*end_of_line, timer]

    # A quiet visible rollover can continue up to but not including
    # the next dot 80. Keep the first line after LCD enable conservative.
    quiet_line = c.both(
        c.both(E("<", c.LINE, 143), c.eq(mask(c.STAT, 32), 0)),
        c.ne(E("+", c.LINE, 1), c.LYC),
    )
    # The whole-row path checks for a stable high-RAM poll at dispatch
    # boundaries in late HBlank. A wider window can repeatedly miss
    # that interval. On quiet lines, give a 28-dot trip starting before
    # IDLE_DOT one opportunity to land there before crossing the line.
    check_poll = c.both(c.poll_clock_idle(), E("<", c.DOT, c.IDLE_DOT))
    poll_limit = E("-", c.IDLE_DOT + c.POLL_DOTS, c.DOT)
    # Only the latter part of a visible line can reach the next row.
    # A mode 2 search always ends its window before the earliest HBlank.
    extend = Branch(check_poll, [S(room, poll_limit)], [c.inc(room, 80)])
    visible = [
        S(room, E("-", 456, c.DOT)),
        Branch(
            E(">", c.DOT, 456 - WINDOW - 1),
            [Branch(quiet_line, [extend], [])],
            [],
        ),
        cap(WINDOW + 1),
    ]
    # Mode 0 also covers LCD off and the short first line after restart.
    hblank = Branch(
        c.eq(mask(c.LCD, 128), 0),
        [S(room, E("-", 70224, "GbFrameDots")), cap(LCD_OFF_WINDOW + 1)],
        [Branch(E("<", c.DOT, 84), [S(room, E("-", 80, c.DOT))], visible)],
    )
    drawing = Branch(
        c.ne(mask(c.STAT, 8), 0),
        [S(room, E("-", "GbBlank", c.DOT)), cap(WINDOW + 1)],
        visible,
    )
    limits = rt.Case(
        c.MODE,
        {
            0: [hblank],
            1: end_of_line,
            2: [S(room, E("-", 252, c.DOT))],
            3: [drawing],
        },
    )
    return [limits, timer]


def panel(stride):
    # A search stops short of HBlank. A late drawing
    # interval can reach both HBlank and line end, but only when
    # neither can request an interrupt. In that case rollover alone
    # determines the final STAT, and read() handled intervening loads.
    end, part = "GbRoom", "GbSpan"
    # Clamp the end of the OAM search to 84, even on a partial first line.
    objects = [
        S(part, stride),
        Branch(
            E(">", end, 83), [S(part, E("-", 84, c.DOT)), S(c.DOT, 84)], [S(c.DOT, end)]
        ),
        *c.scan_objects(part),
        Branch(c.eq(c.DOT, 84), c.start_drawing(grouped=True), []),
    ]
    blank = [
        S(c.MODE, 0),
        *c.active_stat(coincidence_only=True),
        Branch(
            c.eq(end, "GbBlank"), [S(c.STAT, c.either(c.STAT, 3)), S("GbLate", 1)], []
        ),
    ]
    same_line = [
        Branch(
            c.both(E("<", c.DOT, 84), E("<", c.LINE, 144)),
            objects,
            [
                Branch(
                    c.both(c.eq(c.MODE, 3), E(">", end, E("-", "GbBlank", 1))),
                    blank,
                    [],
                ),
            ],
        ),
        S(c.DOT, end),
    ]
    rollover = [
        S(c.DOT, E("-", end, 456)),
        c.inc(c.LINE),
        S(c.LY, c.LINE),
        S(c.MODE, 2),
        S(c.STAT, mask(c.STAT, 248)),
        S("GbStatLine", 0),
        Branch(
            E(">", c.DOT, 0),
            [
                c.inc(c.STAT, 2),
                Branch(c.eq(c.LY, c.mem(0xFF4A)), [S("GbWyHit", 1)], []),
                *c.scan_objects(c.DOT, first=True),
            ],
            [],
        ),
    ]
    return [
        c.inc("GbFrameDots", stride),
        Branch(
            c.ne(mask(c.LCD, 128), 0),
            [
                S(end, E("+", c.DOT, stride)),
                Branch(E(">", end, 455), rollover, same_line),
            ],
            [],
        ),
    ]


def advance_clocks(stride, *, dma=False):
    """Account for the group's timer edges and intervening OAM search."""
    return [
        S(c.DIV, mask(E("+", c.DIV, stride), 65535)),
        S(c.mem(0xFF04), high(c.DIV)),
        Branch(
            c.ne("GbTimerBit", 0),
            [
                Branch(falling_edge(c.DIV, stride), [c.inc(c.TIMA)], []),
                S("GbClockHigh", mask(c.DIV, "GbTimerBit")),
            ],
            [],
        ),
        *(
            [c.inc("GbFrameDots", stride), c.inc(c.DOT, stride)]
            if dma
            else panel(stride)
        ),
        S("GbRetire", 2),
    ]


def attempt(blocks, banked):
    """Run complete instructions and commit the device clocks once."""

    # A barrier contains only a plan index. For other entries reserve
    # the worst-case duration in the guard and commit it after dispatch.
    room = "GbRoom"
    code = "GbCode"
    stride = "GbStride"
    ready = c.both(
        c.eq("GbEnable", 0), c.either(c.ne(c.DOT, 0), c.eq(mask(c.LCD, 128), 0))
    )
    if banked:
        # A branch may reach the upper window even if we start in
        # the fixed bank. A bank-zero alias needs a different logical PC.
        ready = c.both(ready, E(">", "GbOffset", -1))
    # Check both directions before any push or pop. Avoid echo,
    # IE, the I/O page and pairs that straddle a memory region.
    plain = c.either(rt.within(c.SP, 0xC002, 0xDFFF), rt.within(c.SP, 0xFF82, 0xFFFE))
    # No table access beyond the logical ROM. The last two bytes of
    # each physical bank have zero span and force the mapped fetch.
    fetch = S(code, E("table", c.PC, "GbEntry"))
    stop = E(">", c.PC, 32765)
    if banked:
        mapped = S(code, E("table", E("+", c.PC, "GbOffset"), "GbEntry"))
        next_fetch = Branch(
            E("<", c.PC, 16384), [fetch], [Branch(stop, [Exit()], [mapped])]
        )
    else:
        next_fetch = Branch(stop, [Exit()], [fetch])
    plain_store = c.plain_store()
    # Test the successor's stack first. If it cannot execute, the previous
    # store still belongs to the normal bus. Avoid checking SP on non-stack
    # instructions and checking address ranges on instructions without stores.
    # Only an ordinary RAM store can precede another instruction.
    # Keep it pending until the successor is admitted. If the group
    # ends, the original bus path performs the last write exactly once.
    end = E("+", stride, mask(code, SPAN_MASK))
    advance = [
        Branch(
            E(">", code, STACK - 1),
            [Branch(plain, [], [Exit()])],
            [],
        ),
        Branch(
            c.ne(c.WRITE, 0),
            [Branch(plain_store, [c.store_ram(c.WRITE, c.DATA), S(c.WRITE, 0)], [Exit()])],
            [],
        ),
        dispatch(blocks, banked),
        S(stride, end),
        next_fetch,
    ]
    start = [
        *time_limit(room),
        S(room, E("*", room, DOT_UNIT)),
        S(stride, 0),
        While(c.both(E(">", code, 65535), E("<", end, room)), advance),
        Branch(
            c.ne(stride, 0),
            [S(stride, E("/", stride, DOT_UNIT)), *latches(), *advance_clocks(stride)],
            [S(stride, 4)],
        ),
    ]
    return Branch(c.both(E(">", code, 65535), ready), start, [])


class DmaBytes(While):
    """Copy only the bytes charged to this VBlank interval."""

    def __init__(self, banked):
        self.banked = banked
        # The reference and the unbuffered viewer need each individual
        # store. Only the buffered backend can copy a whole range.
        byte = [c.inc("GbDma", -1), *c.dma_byte(banked), c.inc("GbRoom", -4)]
        super().__init__(E(">", "GbRoom", 0), byte)

    def st(self, pad, after_write=None, *, bulk_dma=False):
        if not bulk_dma:
            yield from super().st(pad, after_write)
            return

        # GbDma counts down from 160. A 256-byte source page cannot
        # span a bank boundary. dma_source already mapped echo pages.
        def transfer(prefix, source):
            # Each complete DEC/JR pair charges sixteen dots and copies
            # four bytes. Use literal COP lengths that Studio v20 accepts.
            # The 256-dot window permits at most two 32-byte copies.
            for n in (32, 16, 8, 4):
                kind, head = ("WHILE", "DO") if n == 32 else ("IF", "THEN")
                yield f"{prefix}{kind} GbRoom >= {4 * n} {head}"
                yield f"{prefix}    COP({source},GbMem[65184 - GbDma],{n});"
                yield f"{prefix}    GbDma := GbDma - {n};"
                yield f"{prefix}    GbRoom := GbRoom - {4 * n};"
                yield f"{prefix}END_{kind};"

        if self.banked:
            yield pad + "IF (GbOrigin >= 16384) AND (GbOrigin < 32768) THEN"
            yield from transfer(pad + "    ", "GbRom[(GbOrigin + GbOffset) + (160 - GbDma)]")
            yield pad + "ELSE"
        prefix = pad + "    " if self.banked else pad
        yield from transfer(prefix, "GbMem[GbOrigin + (160 - GbDma)]")
        if self.banked:
            yield pad + "END_IF;"


def dma_loop(banked):
    """Group complete DEC r / JR NZ trips during VBlank DMA.

    Check live high RAM on each entry. No CPU data access or OAM search
    can observe the interleaving, so transfer each byte in order before
    returning. Leave the last, untaken branch to the regular decoder.
    """
    stride, room, counter = "GbStride", "GbRoom", "GbPhysical"
    op = "GbCode"
    reg = {5 + i * 8: r for i, r in enumerate(rt.REGS) if r}
    match = c.both(
        c.both(c.eq(mask(op, 0xC7), 5), c.ne(op, 0x35)),
        c.both(c.eq(c.mem(E("+", c.PC, 1)), 0x20), c.eq(c.mem(E("+", c.PC, 2)), 0xFD)),
    )
    idle = c.either(c.either(c.STALL, c.WAIT), c.either("GbHalted", "GbBug"))
    devices = c.either(c.either("GbEnable", "GbReload"), c.either("GbLate", "GbSerial"))
    safe = c.both(
        c.eq(c.either(idle, devices), 0),
        c.both(c.eq(c.PENDING, 0), c.both(E(">", c.LINE, 143), c.ne(c.DOT, 0))),
    )
    # Never cross the last DMA byte, the next interrupt or a scanline.
    duration = E("+", E("*", "GbDma", 4), 1)
    # The last DEC borrowed from bit 4 exactly when its result ends in
    # 0xF. JR leaves those flags intact. Its raw fetch includes the next
    # byte in the WORD latch even though only LO is consumed.
    finish = [
        rt.Case(op, {n: [S(r, counter)] for n, r in reg.items()}),
        S(c.NZ, counter),
        Branch(c.eq(mask(counter, 15), 15), [S(c.NH, 96)], [S(c.NH, 64)]),
        S(c.OP, 0x20),
        S(c.LO, 0xFD),
        S(rt.ADDR, E("+", c.PC, 3)),
        S(c.WORD, E("+", 0xFD, E("*", c.mem(rt.ADDR), 256))),
        S("GbCost", c.descriptor(0x20) >> 24),
        S("GbStack", 0),
        S("GbTaken", 1),
        *advance_clocks(stride, dma=True),
        S("GbCover", -1),
        *c.dma_source(),
        S(room, stride),
        DmaBytes(banked),
        c.bit("GbDmaBusy", c.ne("GbDma", 0)),
    ]
    # A taken DEC / JR NZ trip costs 16 dots. Subtract one before
    # rounding down because the device deadline is exclusive. The DMA
    # deadline includes the last byte. A zero register wraps to 255.
    run = [
        *time_limit(room, vblank=True),
        Branch(E(">", room, duration), [S(room, duration)], []),
        S(stride, mask(E("-", room, 1), 0xFFF0)),
        rt.Case(op, {n: [S(counter, r)] for n, r in reg.items()}),
        S(room, E("*", mask(E("-", counter, 1)), 16)),
        Branch(E(">", stride, room), [S(stride, room)], []),
        Branch(
            c.ne(stride, 0),
            [S(counter, mask(E("-", counter, E("/", stride, 16)))), *finish],
            [S(stride, 4)],
        ),
    ]
    bounds = c.both(rt.within(c.PC, 0xFF80, 0xFFFC), rt.within("GbDma", 4, 161))
    return Branch(
        bounds, [S(op, c.mem(c.PC)), Branch(c.both(safe, match), run, [])], []
    )
