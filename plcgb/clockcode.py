"""Execute ROM instructions up to the next observable clock boundary.

Each window can mix translated blocks and single instructions. The first
instruction that would leave the window runs on the normal scheduler if
there is no room at the next dispatch either.
"""

from collections import Counter
from functools import partial

from . import cycle as c
from . import decode as d
from . import runtime as rt
from .aot import writes
from .compiler import high, mask
from .ir import Branch, While
from .ir import Expr as E
from .ir import Store as S
from .optimize import simplify

MAX_BLOCKS = 256
CONDITIONAL = (d.JP | d.JR) - {0xC3, 0x18}
# Even with the LCD and timer disabled, bound each dispatch to at most
# sixteen instructions. A fast window crosses at most one timer transition.
WINDOW = 64
# EI, DI, HALT, CB, LD (a16),SP and RETI use the ordinary scheduler.
BARRIER = {0xFB, 0xF3, 0x76, 0xCB, 8, d.RETI}
PAIR = (d.POP | d.PUSH | d.CALLS | d.RST | d.RET | {0xF1, 0xF5}) - BARRIER
# Paired accesses are legal only after checking SP at runtime. End
# translated blocks before them so a preceding op can still change SP.
STOP = BARRIER | PAIR
CONDITIONAL_PAIR = (d.CALLS | d.RET) - {d.CALL, 0xC9, d.RETI}
TRAINED = 1 << 15
STACK = 1 << 30
SPAN_MASK = 0x3F0000
ID_MASK = 0x7FC00000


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
        if op not in rt.SIZES or op in STOP:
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
        if op in d.ENDS or op == 0xE9 or writes(c.operation(op, c.read_port), c.WRITE):
            break
        pos = end


def falling_edge(phase):
    return c.both(c.ne("GbClockHigh", 0), c.eq(mask(phase, "GbTimerBit"), 0))


def read(offset, *, port, when):
    # The divider and timer have not yet been committed. Sample them
    # at the data tick of this load, including earlier instructions.
    tick = E("+", E("+", c.DIV, "GbStride"), when)
    return [
        *port(offset),
        Branch(
            c.eq(rt.ADDR, 0xFF05), [Branch(falling_edge(tick), [c.inc(c.DATA)], [])], []
        ),
        Branch(c.eq(rt.ADDR, 0xFF04), [S(c.DATA, high(tick))], []),
    ]


def actions(op, port, dots):
    ops = c.operation(op, partial(read, port=port, when=dots))
    if op not in CONDITIONAL:
        return ops
    # Guard for a taken branch and return its last tick when untaken.
    (cond,) = ops
    assert cond.yes[0] == rt.tick(4) and not cond.no
    return [Branch(cond.cond, cond.yes[1:], [c.inc("GbSpan", -4)])]


def body(block, banked):
    ops = []
    for pos, op, arg, dots in block:
        pc = pos if pos < 32768 else d.BANK + pos % d.BANK
        port = c.bank_port if banked else c.read_port
        ops.extend(
            [
                S(c.OP, op),
                S(c.LO, arg & 255),
                S(c.WORD, arg),
                S(c.PC, pc + rt.SIZES[op]),
                *actions(op, port, dots),
            ]
        )
    ops.append(S("GbCost", c.descriptor(op) >> 24))
    if banked:
        ops.append(S("GbDispatch", pos))
    return simplify(ops)


def profile(rom, schedule, buttons, budget):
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

    return tuple(sorted(counts, key=score, reverse=True)[:budget])


def link(rom, starts, image):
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
    image["GbEntry"] = table(image["GbEntry"], blocks, rom)
    return tuple(blocks)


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
            S(word, c.mem(c.SP)),
            c.inc(c.SP),
            S(rt.ADDR, c.SP),
            S(c.DATA, c.mem(c.SP)),
            c.inc(word, E("*", c.DATA, 256)),
            c.inc(c.SP),
            S("GbFetch", 0 if op in d.RET else 4),
        ]
    else:
        operation = [
            c.inc(c.SP, -1),
            S(c.mem(c.SP), high(word)),
            c.inc(c.SP, -1),
            S(c.WRITE, c.SP),
            S(c.DATA, mask(word)),
        ]
    pair = [*plan, *operation, *c.operation(op, c.read_port)]
    if op in CONDITIONAL_PAIR:
        pair = [Branch(cond.cond, pair, [S("GbTaken", 0), c.inc("GbSpan", -12)])]
    return simplify(pair)


def table(packed, blocks, rom):
    """Keep the single-plan fallback in bits 0–14 for every physical PC.

    Bit 15 marks a trained entry. Bits 16–21 reserve its worst-case dots.
    Bits 22–30 select the block, or encode an ordinary opcode in 22–29
    with a stack guard flag in bit 30. Zero duration ends a window.
    """
    result = [word >> shift & 32767 for word in packed for shift in (0, 16)]
    for i, op in enumerate(rom):
        if i % d.BANK >= d.BANK - 2 or op not in rt.SIZES or op in BARRIER:
            continue
        span = rt.clocks(op) + (
            4 if op in CONDITIONAL else 12 if op in CONDITIONAL_PAIR else 0
        )
        result[i] |= (op << 22) | (span << 16) | (STACK if op in PAIR else 0)
    for i, block in enumerate(blocks, 1):
        pos = block[0][0]
        result[pos] = (
            (result[pos] & 32767) | TRAINED | (i << 22) | (block[-1][-1] << 16)
        )
    return result


def ordinary(banked):
    """Use the same register and bus operations for untrained addresses."""
    groups = {}
    port = c.bank_port if banked else c.read_port
    for op in sorted(rt.SIZES.keys() - BARRIER):
        ops = stack(op) if op in PAIR else actions(op, port, rt.clocks(op))
        groups.setdefault(op & 240, {})[op] = [
            S("GbCost", c.descriptor(op) >> 24),
            c.inc(c.PC, rt.SIZES[op]),
            *ops,
        ]
    return [
        S(c.OP, mask("GbCost")),
        S(c.WORD, mask(E("table", mask("GbCode", 32767), "GbPlan"), 65535)),
        S(c.LO, mask(c.WORD)),
        rt.Case(mask(c.OP, 240), {n: [rt.Case(c.OP, g)] for n, g in groups.items()}),
    ]


def select(blocks, banked):
    def tree(pairs):
        if len(pairs) <= 5:
            return rt.Case("GbCost", dict(pairs))
        mid = len(pairs) // 2
        return Branch(
            E("<", "GbCost", pairs[mid][0]), [tree(pairs[:mid])], [tree(pairs[mid:])]
        )

    return tree([(i, body(block, banked)) for i, block in enumerate(blocks, 1)])


def time_limit(room):
    timer = c.timer_limit()
    # Room is an exclusive limit. Stop before mode 3, HBlank,
    # the line boundary, or the LCD-off yield. At dot 80 reads
    # already have a different visibility rule. Keep dot 0 for STAT.
    # Fast timers and possible overflows also stop at the next tap.
    short_timer = c.either(E("<", "GbTimerBit", WINDOW), c.eq(c.TIMA, 255))
    stop_at_tap = c.both(c.ne("GbTimerBit", 0), short_timer)
    return [
        S(room, E("-", 456, c.DOT)),
        Branch(
            E("<", c.DOT, 84),
            [S(room, E("-", 80, c.DOT))],
            [Branch(c.eq(c.MODE, 3), [S(room, E("-", "GbBlank", c.DOT))], [])],
        ),
        Branch(c.eq(mask(c.LCD, 128), 0), [S(room, E("-", 70224, "GbFrameDots"))], []),
        Branch(c.both(stop_at_tap, E("<", timer, room)), [S(room, timer)], []),
        Branch(E(">", room, WINDOW + 1), [S(room, WINDOW + 1)], []),
    ]


def advance_clocks(stride):
    """Account for the group's timer transition and intervening OAM search."""
    return [
        S(c.DIV, mask(E("+", c.DIV, stride), 65535)),
        S(c.mem(0xFF04), high(c.DIV)),
        Branch(
            c.ne("GbTimerBit", 0),
            [
                Branch(falling_edge(c.DIV), [c.inc(c.TIMA)], []),
                S("GbClockHigh", mask(c.DIV, "GbTimerBit")),
            ],
            [],
        ),
        c.inc("GbFrameDots", stride),
        Branch(
            c.ne(mask(c.LCD, 128), 0),
            [
                c.inc(c.DOT, stride),
                Branch(
                    c.both(E("<", c.DOT, 80), E("<", c.LINE, 144)),
                    c.scan_objects(stride),
                    [],
                ),
            ],
            [],
        ),
        S("GbRetire", 2),
    ]


def attempt(blocks, banked):
    """Run complete instructions and commit the device clocks once."""

    span = "GbSpan"
    room = "GbRoom"
    code = "GbCode"
    stride = "GbStride"
    pos = "GbPhysical" if banked else c.PC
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
    next_fetch = [
        *(
            [S(pos, c.PC), Branch(E(">", c.PC, 16383), [c.inc(pos, "GbOffset")], [])]
            if banked
            else []
        ),
        S(code, E("table", pos, "GbEntry")),
        S(span, E("/", mask(code, SPAN_MASK), 65536)),
    ]
    plain_store = c.either(
        rt.within(c.WRITE, 0xC000, 0xE000), rt.within(c.WRITE, 0xFF80, 0xFFFF)
    )
    # Only an ordinary RAM store can precede another instruction.
    # Keep it pending until the successor is admitted. If the group
    # ends, the original bus path performs the last write exactly once.
    step = [
        Branch(c.ne(c.WRITE, 0), [S(c.mem(c.WRITE), c.DATA), S(c.WRITE, 0)], []),
        S("GbStack", 0),
        S("GbTaken", 1),
        S("GbCost", E("/", mask(code, ID_MASK), 4194304)),
        Branch(
            c.ne(mask(code, TRAINED), 0), [select(blocks, banked)], ordinary(banked)
        ),
        c.inc(stride, span),
        S(room, E("-", room, span)),
        Branch(
            c.both(
                c.either(c.eq(c.WRITE, 0), plain_store),
                c.both(E("<", c.PC, 32766), E(">", room, 4)),
            ),
            next_fetch,
            [S(span, 0)],
        ),
    ]
    advance = [
        Branch(
            c.either(c.ne(mask(code, STACK | TRAINED), STACK), plain),
            step,
            [S(span, 0)],
        )
    ]
    start = [
        *time_limit(room),
        S(code, "GbCost"),
        S(span, E("/", mask(code, SPAN_MASK), 65536)),
        S(stride, 0),
        While(c.both(c.ne(span, 0), E("<", span, room)), advance),
        Branch(
            c.ne(stride, 0),
            advance_clocks(stride),
            [S(stride, 4)],
        ),
    ]
    return Branch(c.both(E(">", "GbCost", 65535), ready), start, [])
