"""HALT-to-interrupt scheduling. Time is virtual, independent of Logix scans."""

from .decode import TIMER, VBLANK
from .ir import Branch, mem
from .ir import Expr as E
from .ir import Store as S

FRAME = 70224
PERIODS = (1024, 16, 64, 256)
REMAIN, PHASE, PERIOD, PENDING = TAGS = ("GbRemain", "GbPhase", "GbPeriod", "GbPending")
TIMA, TMA, TAC = (mem(addr) for addr in (0xFF05, 0xFF06, 0xFF07))


def write(address, source):
    if address == 0xFF04:  # DIV resets are only defined while the timer is stopped.
        return [Branch(E("=", PERIOD, 0), [S(PHASE, 0)], [S("GbFault", 9)])]
    if address != 0xFF07:
        return [S(mem(address), source)]
    code = [S(TAC, E("AND", source, 7)), S(PERIOD, 0), S(PHASE, 0)]
    for index, ticks in enumerate(PERIODS):
        code.append(Branch(E("=", TAC, index + 4), [S(PERIOD, ticks)], []))
    return code


def advance():
    """Dispatch one edge. A frame can span multiple timer ISR/HALT pairs."""
    pc, tmp = "GbPC", "GbTmp"
    # Overflow reloads from TMA. An exact tie delivers VBlank first.
    overflow = [
        S(TIMA, TMA),
        S(PHASE, 0),
        S(REMAIN, E("-", REMAIN, tmp)),
        Branch(E("=", REMAIN, 0), [S(PENDING, 1)], [S(pc, TIMER)]),
    ]
    # All periods are powers of two. Subtract the remainder before dividing
    # so the expression is exact even when the target rounds integer division.
    partial = [
        S(tmp, E("+", PHASE, REMAIN)),
        S(PHASE, E("AND", tmp, E("-", PERIOD, 1))),
        S(TIMA, E("+", TIMA, E("/", E("-", tmp, PHASE), PERIOD))),
        S(REMAIN, 0),
    ]
    running = [
        S(tmp, E("-", E("*", E("-", 256, TIMA), PERIOD), PHASE)),
        Branch(E(">", tmp, REMAIN), partial, overflow),
    ]
    return [
        S(pc, VBLANK),
        Branch(E("=", REMAIN, 0), [S(REMAIN, FRAME)], []),
        Branch(
            E("=", PENDING, 1),
            [S(PENDING, 0), S(pc, TIMER)],
            [
                Branch(E("=", PERIOD, 0), [S(REMAIN, 0)], running),
            ],
        ),
    ]
