"""Prelink short ROM sequences for quiet intervals of the clocked scheduler."""

from collections import Counter
from functools import partial

from . import cycle as c
from . import decode as d
from . import runtime as rt
from .aot import writes
from .compiler import high, mask
from .ir import Branch
from .ir import Expr as E
from .ir import Store as S
from .optimize import simplify

# Stop before operations with an intermediate bus access, deferred interrupt
# effects, HALT, or a second opcode. A normal branch or store ends a block.
STOP = (
    d.POP | d.PUSH | d.CALLS | d.RST | d.RET | {0xF1, 0xF5, 0xFB, 0xF3, 0x76, 0xCB, 8}
)
MAX_BLOCKS = 256
CONDITIONAL = (d.JP | d.JR) - {0xC3, 0x18}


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


def read(offset, *, port, when):
    # All bus reads occur in one stable display and timer interval. DIV
    # can still change at any 256-dot boundary, even with TAC disabled.
    return [
        *port(offset),
        Branch(c.eq(rt.ADDR, 0xFF04), [S(c.DATA, high(E("+", c.DIV, when)))], []),
    ]


def body(block, banked):
    ops = []
    for pos, op, arg, dots in block:
        pc = pos if pos < 32768 else d.BANK + pos % d.BANK
        port = c.bank_port if banked else c.read_port
        actions = c.operation(op, partial(read, port=port, when=dots))
        if op in CONDITIONAL:
            # Guard for the taken branch, give back the final tick if not taken.
            (cond,) = actions
            assert cond.yes[0] == rt.tick(4) and not cond.no
            actions = [Branch(cond.cond, cond.yes[1:], [c.inc("GbSpan", -4)])]
        ops.extend(
            [
                S(c.OP, op),
                S(c.LO, arg & 255),
                S(c.WORD, arg),
                S(c.PC, pc + rt.SIZES[op]),
                *actions,
            ]
        )
    ops.extend([S("GbCost", c.descriptor(op) >> 24), S("GbTaken", 1), S("GbStack", 0)])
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
    image["GbEntry"] = table(image["GbEntry"], blocks)
    return tuple(blocks)


def table(packed, blocks):
    result = [word >> shift & 32767 for word in packed for shift in (0, 16)]
    for i, block in enumerate(blocks, 1):
        # Low 15 bits are the original plan. Six bits hold the duration,
        # nine bits select a specialized body. No sign-bit arithmetic.
        result[block[0][0]] |= (i << 22) | (block[-1][-1] << 16)
    return result


def select(blocks, banked):
    def tree(pairs):
        if len(pairs) <= 5:
            return rt.Case("GbCost", dict(pairs))
        mid = len(pairs) // 2
        return Branch(
            E("<", "GbCost", pairs[mid][0]), [tree(pairs[:mid])], [tree(pairs[mid:])]
        )

    return tree([(i, body(block, banked)) for i, block in enumerate(blocks, 1)])


def attempt(blocks, banked):
    span = "GbSpan"
    end = E("+", c.DOT, span)
    stable = c.both(E("<", end, 456), c.either(c.ne(c.MODE, 3), E("<", end, "GbBlank")))
    timer = c.either(c.eq("GbTimerBit", 0), E("<", span, c.timer_limit()))
    # When MBC1 aliases bank 0 into the upper window a block compiled
    # with a low logical PC would have the wrong next PC.
    early = c.both(E(">", c.DOT, 0), E("<", end, 80))
    stable = c.either(early, c.both(E(">", c.DOT, 83), stable))
    ready = c.eq("GbEnable", 0)
    if banked:
        ready = c.both(ready, c.either(E("<", c.PC, d.BANK), E(">", "GbOffset", -1)))
    # Never cross dot 80 (the VRAM read lock changes), 84 (drawing),
    # HBlank or the line end. Mode 2 consumes the original OAM before
    # the final store. A pending EI must complete one instruction alone.
    complete = [
        S("GbCost", E("/", mask("GbCost", 0x7FC00000), 4194304)),
        select(blocks, banked),
        S("GbStride", span),
        S(c.DIV, mask(E("+", c.DIV, span), 65535)),
        S(c.mem(0xFF04), high(c.DIV)),
        c.inc(c.DOT, span),
        c.inc("GbFrameDots", span),
        Branch(
            c.both(E("<", c.DOT, 80), E("<", c.LINE, 144)),
            c.scan_objects("GbStride"),
            [],
        ),
        S("GbRetire", 2),
    ]
    # The caller already checked pending IRQs, DMA, serial transfer,
    # reload, HALT, the HALT bug and the late HBlank latch. Only the
    # final instruction can write, via the ordinary post-clock bus.
    return Branch(
        E(">", "GbCost", 65535),
        [
            S(span, E("/", mask("GbCost", 0x3F0000), 65536)),
            Branch(c.both(ready, c.both(stable, timer)), complete, []),
        ],
        [],
    )
