"""Optional DMG timing path. Each slot normally advances one four-dot M-cycle.

The same IR drives the offline model and generated Structured Text. Instructions
retire on the last machine cycle, with additional taken-branch time charged
before the next fetch. Device clocks keep running during HALT and interrupt entry.
"""

from functools import lru_cache

from . import decode as d
from . import runtime as rt
from .compiler import CY, NH, NZ, PAIRS, PC, SP, A, bit, bus, high, mask, pair, set_pair
from .ir import Branch, While, mem
from .ir import Expr as E
from .ir import Store as S

DIV, WAIT, STALL = "GbPhase", "GbWait", rt.TICKS
OP, LO, WORD, WRITE, DATA = rt.OP, rt.LO, rt.WORD, rt.WRITE, rt.DATA
IF, IE = mem(0xFF0F), mem(0xFFFF)
TIMA, TMA, TAC = (mem(n) for n in (0xFF05, 0xFF06, 0xFF07))
LCD, STAT, LY, LYC = (mem(n) for n in (0xFF40, 0xFF41, 0xFF44, 0xFF45))
DOT, LINE, MODE = "GbDot", "GbLine", "GbMode"
PENDING = mask(E("AND", IE, IF), 31)
TAGS = (
    "GbSprites",
    "GbObjTiles",
    "GbPenalty",
    "GbObjX",
    "GbObjY",
    "GbTileMask",
    "GbSerial",
    "GbDmaBusy",
    "GbBlank",
    "GbLate",
    "GbStack",
    "GbStackWord",
    "GbTaken",
    "GbFetch",
    WAIT,
    "GbBug",
    "GbEnable",
    "GbReload",
    "GbTimerBit",
    "GbClockHigh",
    DOT,
    LINE,
    MODE,
    "GbStatLine",
    "GbWin",
    "GbWyHit",
    "GbDma",
    "GbOrigin",
    "GbCost",
    "GbFrameDots",
)
# DMG ABC entry phase. The first increment is 14 machine cycles from entry.
RESET = {DIV: 0xABC8, LINE: 153, DOT: 400, MODE: 1, "GbLines": 0xCF}
IO = {
    0xFF02: 0x7E,
    0xFF04: 0xAB,
    0xFF07: 0xF8,
    0xFF0F: 0xE1,
    0xFF41: 0x85,
    0xFF46: 255,
    0xFF11: 0xBF,
    0xFF12: 0xF3,
    0xFF24: 0x77,
    0xFF25: 0xF3,
    0xFF26: 0xF1,
}
# Unconnected pins read high. The APU itself remains silent.
UNUSED = {
    **{
        i: 255
        for i in (
            *range(0xFF08, 0xFF0F),
            *range(0xFF27, 0xFF30),
            *range(0xFF4C, 0xFF80),
            0xFF03,
            0xFF15,
            0xFF1F,
        )
    },
    0xFF02: 126,
    0xFF07: 248,
    0xFF0F: 224,
    0xFF10: 128,
    0xFF11: 63,
    0xFF13: 255,
    0xFF14: 191,
    0xFF16: 63,
    0xFF18: 255,
    0xFF19: 191,
    0xFF1A: 127,
    0xFF1B: 255,
    0xFF1C: 159,
    0xFF1D: 255,
    0xFF1E: 191,
    0xFF20: 255,
    0xFF23: 191,
    0xFF26: 112,
}
for address, bits in UNUSED.items():
    IO[address] = IO.get(address, 0) | bits


def eq(a, b):
    return E("=", a, b)


def ne(a, b):
    return E("<>", a, b)


def both(a, b):
    return E("AND", a, b)


def either(a, b):
    return E("OR", a, b)


def inc(tag, amount=1):
    return S(tag, E("+", tag, amount))


def request(flag):
    return S(IF, either(IF, flag))


def timer_edge():
    # A change of TAC or DIV can also drive the selected bit low.
    level = both(DIV, "GbTimerBit")
    advance = Branch(eq(TIMA, 255), [S(TIMA, 0), S("GbReload", 1)], [inc(TIMA)])
    return [
        Branch(both(ne("GbClockHigh", 0), eq(level, 0)), [advance], []),
        S("GbClockHigh", level),
    ]


def timer_clock():
    return [
        Branch(eq("GbReload", 1), [S(TIMA, TMA), request(4), S("GbReload", 2)], [S("GbReload", 0)]),
        S(DIV, mask(E("+", DIV, 4), 65535)),
        S(mem(0xFF04), high(DIV)),
        Branch(ne("GbTimerBit", 0), timer_edge(), []),
        # The unconnected serial input reads high on each internal clock.
        Branch(
            both(ne("GbSerial", 0), eq(mask(DIV, 511), 0)),
            [
                inc("GbSerial", -1),
                S(mem(0xFF01), either(mask(E("*", mem(0xFF01), 2)), 1)),
                Branch(eq("GbSerial", 0), [S(mem(0xFF02), mask(mem(0xFF02), 127)), request(8)], []),
            ],
            [],
        ),
    ]


def timer_store():
    select = [S("GbTimerBit", 0)]
    for code, bit_value in enumerate((512, 8, 32, 128), 4):
        select.append(Branch(eq(mask(DATA, 7), code), [S("GbTimerBit", bit_value)], []))
    return [
        Branch(eq(WRITE, 0xFF04), [S(DIV, 0), S(DATA, 0), *timer_edge()], []),
        Branch(
            eq(WRITE, 0xFF05), [Branch(eq("GbReload", 2), [S(DATA, TIMA)], [S("GbReload", 0)])], []
        ),
        Branch(both(eq(WRITE, 0xFF06), eq("GbReload", 2)), [S(TIMA, DATA)], []),
        Branch(eq(WRITE, 0xFF07), [*select, *timer_edge()], []),
    ]


def stat_latches():
    """Publish the current LCD mode and LY coincidence bit."""
    return [
        S(STAT, either(either(mask(STAT, 120), 128), MODE)),
        Branch(eq(LY, LYC), [S(STAT, either(STAT, 4))], []),
    ]


def active_stat(*, coincidence_only=False):
    # All four sources feed a single interrupt line, including transitions
    # where two enabled conditions overlap.
    sources = either(
        both(ne(mask(STAT, 64), 0), eq(LY, LYC)),
        either(
            both(eq(MODE, 0), ne(mask(STAT, 8), 0)),
            either(
                both(eq(MODE, 1), ne(mask(STAT, 16), 0)),
                both(either(eq(MODE, 2), both(eq(LINE, 144), eq(DOT, 0))), ne(mask(STAT, 32), 0)),
            ),
        ),
    )
    # Drawing and a grouped HBlank with its IRQ disabled have
    # no active mode source. stat_latches has just refreshed bit 2.
    active = eq(mask(STAT, 68), 68) if coincidence_only else both(ne(mask(LCD, 128), 0), sources)
    return [
        *stat_latches(),
        Branch(
            active,
            [Branch(eq("GbStatLine", 0), [request(2)], []), S("GbStatLine", 1)],
            [S("GbStatLine", 0)],
        ),
    ]


def stat_edge():
    # With LCD disabled the coincidence latch and its edge history freeze.
    return [Branch(ne(mask(LCD, 128), 0), active_stat(), [S(STAT, mask(STAT, 252))])]


def packed(a, b, c):
    return E("+", a, E("+", E("*", b, 256), E("*", c, 65536)))


def capture():
    # Three positive DINTs per visible line. A hidden window doesn't
    # consume a row. Keep that count independent of later WY writes.
    window = both(eq(mask(LCD, 33), 33), both(eq("GbWyHit", 1), E("<", mem(0xFF4B), 167)))

    def emit(n, word):
        return S(E("table", E("+", LINE, 144 * n), "GbRaster"), word)

    return [
        emit(0, packed(LCD, mem(0xFF42), mem(0xFF43))),
        emit(1, packed(mem(0xFF47), mem(0xFF48), mem(0xFF49))),
        Branch(window, [emit(2, packed(mem(0xFF4B), "GbWin", 1)), inc("GbWin")], [emit(2, 0)]),
    ]


def scan_object(addr):
    # Each of the first ten intersecting objects costs six dots, plus
    # the wait for its BG tile on first use. Offscreen objects still count.
    height = E("+", 8, E("*", mask(LCD, 4), 2))
    return [
        S("GbObjY", E("-", E("+", LINE, 16), mem(addr))),
        Branch(
            both(E(">", "GbObjY", -1), E("<", "GbObjY", height)),
            [
                inc("GbSprites"),
                S("GbObjX", mem(E("+", addr, 1))),
                Branch(
                    E("<", "GbObjX", 168),
                    [
                        inc("GbPenalty", 6),
                        inc("GbObjX", mask(mem(0xFF43), 7)),
                        S(
                            "GbTileMask",
                            E("table", E("/", mask("GbObjX", 248), 8), "GbTileBits"),
                        ),
                        Branch(
                            eq(both("GbObjTiles", "GbTileMask"), 0),
                            [
                                S("GbObjTiles", either("GbObjTiles", "GbTileMask")),
                                Branch(
                                    E("<", mask("GbObjX", 7), 5),
                                    [inc("GbPenalty", E("-", 5, mask("GbObjX", 7)))],
                                    [],
                                ),
                            ],
                            [],
                        ),
                    ],
                    [],
                ),
            ],
            [],
        ),
    ]


def coverage_tables():
    # Five scanlines per bit keep the 144-line mask in a positive DINT.
    # Each Y conservatively covers both sprite heights. Horizontal movement,
    # size changes and scrolling therefore need no invalidation.
    lines = [1 << (y // 5) for y in range(144)]
    masks = [sum(set(lines[max(0, y - 16) : y])) for y in range(256)]
    return {"GbCoverY": masks, "GbCoverLine": lines}


def rebuild_coverage():
    # -1 means every line must still be searched. Rebuild at most once
    # per line, never from an in-progress DMA. Avoid nested ST subscripts.
    addr, y = "GbOamAddr", "GbOamEnd"
    rebuild = [
        S("GbCover", 0),
        S(addr, 0xFE00),
        While(
            E("<", addr, 0xFEA0),
            [
                S(y, mem(addr)),
                S("GbCover", either("GbCover", E("table", y, "GbCoverY"))),
                inc(addr, 4),
            ],
        ),
    ]
    return Branch(both(eq("GbCover", -1), eq("GbDma", 0)), rebuild, [])


def scan_objects(stride=4, *, first=False):
    # Mode 2 inspects two OAM entries per M-cycle. A grouped rollover
    # can include dot 4 even if the final dot is later.
    def at_start(ops):
        return ops if first else [Branch(eq(DOT, 4), ops, [])]

    reset = at_start([S("GbSprites", 0), S("GbObjTiles", 0), S("GbPenalty", 0)])
    enabled = ne(mask(LCD, 2), 0)
    space = E("<", "GbSprites", 10)
    if stride == 4:
        actions = reset
        for offset in (0, 4):
            addr = E("+", 0xFE00 - 8 + offset, E("*", DOT, 2))
            actions.append(Branch(both(enabled, space), scan_object(addr), []))
        return actions

    # DOT is the end of this dispatch. At dot 84 the LCD also enters
    # mode 3, so clamp the exclusive end *after* finding the start.
    # At most 40 iterations, each visiting one four-byte sprite record.
    addr, end = "GbOamAddr", "GbOamEnd"
    search = [
        S(end, E("+", 0xFE00, E("*", DOT, 2))),
        S(addr, E("-", end, E("*", stride, 2))),
        Branch(E(">", end, 0xFEA0), [S(end, 0xFEA0)], []),
        While(both(E("<", addr, end), space), [*scan_object(addr), inc(addr, 4)]),
    ]
    # A clear bit proves all Y tests would fail. Preserve the final Y
    # scratch latch as well when this dispatch visited at least one entry.
    possible = ne(both("GbCover", E("table", LINE, "GbCoverLine")), 0)
    last = E("+", 0xFE00 - 8, E("*", DOT, 2))
    empty = [
        Branch(
            E("<", DOT, 84),
            [S("GbObjY", E("-", E("+", LINE, 16), mem(E("+", last, 4))))],
            [Branch(E(">", stride, 4), [S("GbObjY", E("-", E("+", LINE, 16), mem(0xFE9C)))], [])],
        )
    ]
    return [
        *reset,
        Branch(
            enabled,
            [
                *at_start([rebuild_coverage()]),
                Branch(possible, search, empty),
            ],
            [],
        ),
    ]


def start_drawing(*, grouped=False):
    return [
        S(MODE, 3),
        *(active_stat(coincidence_only=True) if grouped else stat_edge()),
        *capture(),
        S(
            "GbBlank",
            E("+", 252, mask(E("+", mask(mem(0xFF43), 7), 3), 12)),
        ),
        inc("GbBlank", mask("GbPenalty", 252)),
    ]


def lcd_clock(stride=4):
    next_line = [
        S(DOT, 0),
        inc(LINE),
        Branch(eq(LINE, 154), [S(LINE, 0), S("GbWin", 0), S("GbWyHit", 0)], []),
        S(LY, LINE),
        Branch(E("<", LINE, 144), [S(MODE, 2)], [S(MODE, 1)]),
        Branch(eq(LINE, 144), [request(1), S("GbYield", 1), S("GbFrameDots", 0)], []),
        *stat_edge(),
        # LY and the mode-2 interrupt change one M-cycle before the
        # CPU sees mode 2 and the new comparison bit in STAT.
        Branch(E("<", LINE, 144), [S(STAT, mask(STAT, 248))], []),
    ]
    return [
        inc("GbFrameDots", stride),
        Branch(
            ne(mask(LCD, 128), 0),
            [
                Branch(ne("GbLate", 0), [S("GbLate", 0), S(STAT, mask(STAT, 252))], []),
                inc(DOT, stride),
                Branch(eq(DOT, 456), next_line, []),
                Branch(
                    E("<", LINE, 144),
                    [
                        Branch(
                            rt.within(DOT, 4, 81 if stride == 4 else 85), scan_objects(stride), []
                        ),
                        Branch(
                            eq(DOT, 4),
                            [*stat_edge(), Branch(eq(LY, mem(0xFF4A)), [S("GbWyHit", 1)], [])],
                            [],
                        ),
                        Branch(
                            eq(DOT, 84),
                            start_drawing(),
                            [],
                        ),
                        Branch(
                            both(eq(DOT, "GbBlank"), eq(MODE, 3)),
                            [S(MODE, 0), *stat_edge(), S(STAT, either(STAT, 3)), S("GbLate", 1)],
                            [],
                        ),
                    ],
                    [Branch(both(eq(LINE, 153), eq(DOT, 4)), [S(LY, 0), *stat_edge()], [])],
                ),
            ],
            [Branch(E(">", "GbFrameDots", 70223), [S("GbFrameDots", 0), S("GbYield", 1)], [])],
        ),
    ]


def locked(addr, writing=False):
    oam = either(E(">", MODE, 1), eq("GbLate", 1))
    if writing:
        oam = both(oam, ne(DOT, 80))
        oam = both(oam, either(ne(DOT, 0), ne(MODE, 2)))
    vram = either(eq(MODE, 3), eq("GbLate", 1))
    if not writing:
        vram = either(vram, both(eq(MODE, 2), eq(DOT, 80)))
    return either(
        both(rt.within(addr, 0xFE00, 0xFEA0), either(eq("GbDmaBusy", 1), oam)),
        both(rt.within(addr, 0x8000, 0xA000), vram),
    )


def read_port(offset):
    return [
        Branch(locked(rt.ADDR), [S(DATA, 255)], []),
        Branch(eq(rt.ADDR, 0xFF00), bus(0xFF00, dest=DATA), []),
    ]


def bank_read(address, dest):
    # Logical addresses and return PCs stay unchanged. Translate each
    # byte separately, including operands that straddle the fixed bank.
    physical = E("+", address, "GbOffset")
    return Branch(rt.within(address, 0x4000, 0x8000), [S(dest, E("table", physical, "GbRom"))], [])


def bank_port(offset):
    return [bank_read(rt.ADDR, DATA), *read_port(offset)]


def select_rom():
    # MBC1 maps a zero low-five-bit register to one before the missing
    # address lines are masked. On a four-bank part, 04 selects bank 0.
    return [
        Branch(
            rt.within(WRITE, 0x2000, 0x4000),
            [
                S("GbOffset", E("*", E("-", mask(DATA, 3), 1), 16384)),
                Branch(eq(mask(DATA, 31), 0), [S("GbOffset", 0)], []),
            ],
            [],
        )
    ]


def lcd_store():
    restart = [
        S(DOT, 0),
        S(LINE, 0),
        S(LY, 0),
        S("GbWin", 0),
        S("GbWyHit", 0),
        S(MODE, 0),
        S("GbLate", 0),
        S("GbBlank", 0),
        Branch(
            ne(mask(DATA, 128), 0),
            [S(DOT, 4), bit("GbWyHit", eq(mem(0xFF4A), 0)), *scan_objects()],
            [],
        ),
    ]
    return [
        Branch(both(eq(WRITE, 0xFF40), ne(mask(DATA, 128), mask(LCD, 128))), restart, []),
        Branch(eq(WRITE, 0xFF44), [S(DATA, LY)], []),
        Branch(eq(WRITE, 0xFF41), [S(DATA, either(mask(DATA, 120), mask(STAT, 7)))], []),
        Branch(
            eq(WRITE, 0xFF46),
            [Branch(ne("GbDma", 0), [S("GbDmaBusy", 1)], []), S("GbDma", 162)],
            [],
        ),
    ]


def plain_store():
    """WRAM and HRAM bypass mapper, bus locks, I/O and video logging."""
    return either(eq(mask(WRITE, 0xE000), 0xC000), rt.within(WRITE, 0xFF80, 0xFFFF))


def store_ram(address, data):
    """Store after a WRAM/HRAM guard, without emitting a display write hook."""
    return S(E("table", address, "GbMem"), data)


def write_bus(banked=False, *, coverage=False):
    store = [S(mem(WRITE), DATA)]
    if coverage:
        y_byte = both(rt.within(WRITE, 0xFE00, 0xFEA0), eq(mask(WRITE, 3), 0))
        store.append(Branch(y_byte, [S("GbCover", -1)], []))
    regular = either(
        rt.within(WRITE, 0x8000, 0xA000),
        either(rt.within(WRITE, 0xC000, 0xFEA0), E(">", WRITE, 0xFEFF)),
    )
    return [
        Branch(
            either(regular, both(rt.within(WRITE, 0xA000, 0xC000), eq("GbRam", 1))),
            [
                Branch(rt.within(WRITE, 0xE000, 0xFE00), [inc(WRITE, -8192)], []),
                Branch(
                    rt.within(WRITE, 0xFF00, 0xFF80),
                    [
                        S(DATA, either(DATA, E("table", mask(WRITE), "GbUnused"))),
                        Branch(
                            eq(WRITE, 0xFF02),
                            [
                                Branch(
                                    eq(mask(DATA, 129), 129), [S("GbSerial", 8)], [S("GbSerial", 0)]
                                )
                            ],
                            [],
                        ),
                        Branch(eq(WRITE, 0xFF00), [S(DATA, mask(DATA, 48))], []),
                        Branch(rt.within(WRITE, 0xFF04, 0xFF08), timer_store(), []),
                        Branch(rt.within(WRITE, 0xFF40, 0xFF47), lcd_store(), []),
                    ],
                    [],
                ),
                Branch(locked(WRITE, True), [], store),
                Branch(rt.within(WRITE, 0xFF40, 0xFF46), stat_edge(), []),
            ],
            select_rom()
            if banked
            else [
                Branch(
                    both(E("<", WRITE, 0x2000), ne(mem(0x147), 0)),
                    [bit("GbRam", eq(mask(DATA, 15), 10))],
                    [],
                ),
                # MBC5 can map bank zero into the upper ROM window. This profile
                # only supports fixed banks, so reject that remap explicitly.
                Branch(
                    both(
                        E(">", mem(0x147), 3),
                        both(rt.within(WRITE, 0x2000, 0x3000), eq(mask(DATA, 1), 0)),
                    ),
                    [S(rt.FAULT, 2)],
                    [],
                ),
            ],
        )
    ]


def dma_source():
    return [
        S("GbOrigin", E("*", mem(0xFF46), 256)),
        Branch(E(">", "GbOrigin", 0xDFFF), [inc("GbOrigin", -8192)], []),
    ]


def dma_byte(banked):
    # Countdown already decremented, so 159 is the first byte.
    source = E("+", "GbOrigin", E("-", 159, "GbDma"))
    target = mem(E("-", 0xFE9F, "GbDma"))
    return [
        S(target, mem(source)),
        *([bank_read(source, target)] if banked else []),
    ]


def dma_clock(banked=False, *, coverage=False):
    # One startup cycle followed by 160 byte transfers.
    return [
        Branch(
            ne("GbDma", 0),
            [
                *([S("GbCover", -1)] if coverage else []),
                inc("GbDma", -1),
                Branch(E("<", "GbDma", 161), [bit("GbDmaBusy", ne("GbDma", 0))], []),
                Branch(
                    E("<", "GbDma", 160),
                    [*dma_source(), *dma_byte(banked)],
                    [],
                ),
            ],
            [],
        )
    ]


def operation(op, port, *, memory=rt.access):
    if op == 0xFB:
        return [S("GbEnable", 1)]
    if op == 0xF3:
        return [S("GbEnable", 0), S("GbIME", 0)]
    if op == d.HALT:
        return [Branch(both(ne(PENDING, 0), eq("GbIME", 0)), [S("GbBug", 1)], [S("GbHalted", 1)])]
    if op == 0xCB:
        return rt.prefix(port=port, charge=False)
    if op == 0x08:
        # The low byte was written on the penultimate cycle.
        return rt.access(mask(E("+", WORD, 1), 65535), high(SP))
    if op == 0x31:
        return [S(SP, WORD)]
    if op in d.PUSH or op == 0xF5:
        return [S("GbStack", 0)]
    if op in d.POP:
        return set_pair(PAIRS[(op >> 4) & 3], "GbStackWord")
    if op == 0xF1:
        return [
            S(A, high("GbStackWord")),
            S(NH, mask("GbStackWord", 96)),
            bit(NZ, eq(mask("GbStackWord", 128), 0)),
            S(CY, E("/", mask("GbStackWord", 16), 16)),
        ]
    if op in d.RET | d.RST | d.CALLS:
        dest = "GbStackWord" if op in d.RET else op & 56 if op in d.RST else WORD
        return [
            Branch(eq("GbTaken", 1), [S(PC, dest), *([S("GbIME", 1)] if op == d.RETI else [])], [])
        ]
    if op in d.JR:
        return rt.control(op, polling=False)
    return rt.opcode(op, rt.SIZES[op], port=port, memory=memory)


def dispatch(port):
    groups = {}
    for op in sorted(rt.SIZES):
        groups.setdefault(op & 240, {})[op] = operation(op, port)
    return rt.Case(mask(OP, 240), {k: [rt.Case(OP, v)] for k, v in groups.items()})


def descriptor(op):
    if op not in rt.SIZES:
        return (5 << 24) + (op << 16)
    return ((rt.clocks(op) + rt.SIZES[op]) << 24) + (op << 16)


def tables(rom, rom_aot):
    data = {
        "GbTileBits": [1 << i for i in range(22)],
        "GbStackOps": stack_plan()[1],
        "GbUnused": [UNUSED.get(0xFF00 + i, 0) for i in range(128)],
        "GbTiming": [descriptor(i) for i in range(256)],
    }
    if rom_aot:
        # Prelink every PC, including overlapping targets. Low 16 bits
        # hold operands. The upper half holds opcode, size and latency.
        entries = [0] * (len(rom) // 2)
        plans = {}
        for pc, op in enumerate(rom):
            end = pc + rt.SIZES.get(op, 1)
            word = descriptor(op) + int.from_bytes(rom[pc + 1 : end], "little")
            idx = plans.setdefault(word, len(plans))
            if idx >= 32768:
                raise d.Unsupported("clocked ROM-AOT exceeds 32768 distinct plans")
            entries[pc // 2] |= idx << (16 * (pc % 2))
        data.update(GbEntry=entries, GbPlan=list(plans))
    return data


@lru_cache(maxsize=1)
def stack_cases():
    # The return address is fixed after decoding, even when SP aliases IE.
    # Push high then low. RET spends its final cycle loading PC.
    arms = {}
    conditions = (ne(NZ, 0), eq(NZ, 0), eq(CY, 0), ne(CY, 0))
    for op in sorted(d.POP | d.PUSH | d.CALLS | d.RET | d.RST | {0xF1, 0xF5}):
        if op in d.POP | {0xF1}:
            plan = [S("GbStack", 2)]
        elif op in d.RET:
            plan = [S("GbStack", 3)]
        else:
            plan = [S("GbStack", 1)]
            if op == 0xF5:
                plan.extend(
                    [
                        S("GbStackWord", packed(NH, A, 0)),
                        inc("GbStackWord", E("*", CY, 16)),
                        Branch(eq(NZ, 0), [inc("GbStackWord", 128)], []),
                    ]
                )
            else:
                plan.append(S("GbStackWord", pair(PAIRS[(op >> 4) & 3]) if op in d.PUSH else PC))
        if op in (d.CALLS | d.RET) - {d.CALL, 0xC9, d.RETI}:
            plan = [Branch(conditions[(op >> 3) & 3], [inc(WAIT, 12), *plan], [S("GbTaken", 0)])]
        arms[op] = plan
    return arms


@lru_cache(maxsize=1)
def stack_plan():
    arms = stack_cases()
    return [
        S("GbTaken", 1),
        S("GbStack", 0),
        Branch(ne(E("table", OP, "GbStackOps"), 0), [rt.Case(OP, arms)], []),
    ], [int(op in arms) for op in range(256)]


def stack_bus(port):
    # Use the ordinary mapped bus, including wrapping, echo RAM, DIV and DMA.
    pos = E("-", WAIT, 4)
    return [
        Branch(
            eq("GbStack", 1),
            [Branch(E("<", WAIT, 9), push_byte(WAIT), [])],
            [
                S("GbFetch", WAIT),
                Branch(eq("GbStack", 3), [S("GbFetch", pos)], []),
                Branch(
                    rt.within("GbFetch", 1, 9),
                    [
                        *rt.access(SP, dest=DATA, port=port),
                        S(SP, mask(E("+", SP, 1), 65535)),
                        Branch(
                            eq("GbFetch", 8),
                            [S("GbStackWord", DATA)],
                            [inc("GbStackWord", E("*", DATA, 256))],
                        ),
                    ],
                    [],
                ),
            ],
        )
    ]


def push_byte(remaining):
    return [
        S(SP, mask(E("-", SP, 1), 65535)),
        S(WRITE, SP),
        Branch(eq(remaining, 8), [S(DATA, high("GbStackWord"))], [S(DATA, mask("GbStackWord"))]),
    ]


def fetch_byte(dest, n, banked):
    address = mask(E("+", PC, n), 65535)
    return [
        S(rt.ADDR, address),
        Branch(rt.within(rt.ADDR, 0xE000, 0xFE00), [inc(rt.ADDR, -8192)], []),
        S(dest, mem(rt.ADDR)),
        *([bank_read(rt.ADDR, dest)] if banked else []),
        Branch(
            both(
                rt.within(rt.ADDR, 0xFE00, 0xFEA0),
                both(E(">", "GbDma", 1 + n), either(eq("GbDmaBusy", 1), E("<", "GbDma", 162 + n))),
            ),
            [S(dest, 255)],
            [],
        ),
    ]


def fetch(rom_aot, banked, *, expanded=False, blocks=(), after=()):
    # Address translation for executable echo RAM is handled on each read.
    raw = [
        *fetch_byte(OP, 0, banked),
        S("GbCost", E("table", OP, "GbTiming")),
        *fetch_byte(LO, 1, banked),
        *fetch_byte(WORD, 2, banked),
        S(WORD, E("+", LO, E("*", WORD, 256))),
        Branch(eq("GbBug", 1), [S(WORD, E("+", OP, E("*", LO, 256))), S(LO, OP)], []),
    ]
    if expanded:
        # All bytes in high RAM bypass mapper, echo and OAM checks,
        # even while DMA owns the external bus. Preserve the final
        # address and raw operand bytes of the mapped fetch.
        simple = [
            S(OP, mem(PC)),
            S("GbCost", E("table", OP, "GbTiming")),
            S(LO, mem(E("+", PC, 1))),
            S(rt.ADDR, E("+", PC, 2)),
            S(WORD, E("+", LO, E("*", mem(rt.ADDR), 256))),
        ]
        raw = [Branch(both(rt.within(PC, 0xFF80, 0xFFFD), eq("GbBug", 0)), simple, raw)]
    if rom_aot:
        eligible = both(E("<", PC, 32766), eq("GbBug", 0))
        if banked:
            # A plan includes its operands. Re-read a possible split
            # instruction at either edge of the switchable window.
            eligible = both(eligible, either(E("<", PC, 16382), E(">", PC, 16383)))
        entry = "GbCode" if blocks else "GbCost"
        if expanded:
            # Load the first entry straight into the dispatch loop. If
            # it cannot run, the low 15 bits still select its fallback.
            fetch_entry = S(entry, E("table", PC, "GbEntry"))
            if banked:
                mapped = S(entry, E("table", E("+", PC, "GbOffset"), "GbEntry"))
                fetch_entry = Branch(E("<", PC, 16384), [fetch_entry], [mapped])
            setup = [fetch_entry]
        else:
            setup = []
            addr = "GbDispatch" if banked else PC
            if banked:
                setup.extend(
                    [S(addr, PC), Branch(E(">", PC, 16383), [inc(addr, "GbOffset")], [])]
                )
            index = E("/", mask(addr, 65534 if banked else 32766), 2)
            setup.extend(
                [
                    S("GbCost", E("table", index, "GbEntry")),
                    Branch(
                        eq(mask(PC, 1), 1),
                        [S("GbCost", E("/", mask("GbCost", 0x7FFF0000), 65536))],
                        [],
                    ),
                ]
            )
        lookup = [
            S("GbCost", E("table", mask(entry, 32767), "GbPlan")),
            S(OP, E("/", mask("GbCost", 0xFF0000), 65536)),
            S(WORD, mask("GbCost", 65535)),
            S(LO, mask(WORD)),
        ]
        if blocks:
            from .clockcode import attempt

            lookup = [attempt(blocks, banked), Branch(eq("GbRetire", 0), lookup, [])]
        raw = [Branch(eligible, setup + lookup, raw)]
    finish = [
        S("GbCost", E("/", mask("GbCost", 0x7F000000), 16777216)),
        S(WAIT, mask("GbCost", 252)),
        Branch(
            both(eq(OP, 0xCB), eq(mask(LO, 7), 6)),
            [Branch(eq(mask(LO, 192), 64), [S(WAIT, 12)], [S(WAIT, 16)])],
            [],
        ),
        S(PC, mask(E("+", PC, E("-", mask("GbCost", 3), "GbBug")), 65535)),
        S("GbBug", 0),
        *stack_plan()[0],
        *after,
    ]
    return raw + ([Branch(eq("GbRetire", 0), finish, [])] if blocks else finish)


def enter_irq():
    # Only interrupt entry can stall longer than four dots here. A taken
    # JP or JR uses the last idle cycle alone. Resolve the vector between
    # the two writes, since the high byte can change IE and cancel entry.
    select = [S(PC, 0)]
    for i in reversed(range(5)):
        select = [
            Branch(
                ne(mask(PENDING, 1 << i), 0),
                [S(IF, mask(IF, 255 - (1 << i))), S(PC, 0x40 + i * 8)],
                select,
            )
        ]
    return [
        Branch(eq(STALL, 12), push_byte(8), []),
        Branch(eq(STALL, 8), [*select, *push_byte(4)], []),
        inc(STALL, -4),
    ]


def boundary(rom_aot, banked, expanded=False):
    return [
        Branch(ne(PENDING, 0), [S("GbHalted", 0)], []),
        Branch(
            both(ne(PENDING, 0), eq("GbIME", 1)),
            [S("GbIME", 0), S("GbEnable", 0), S("GbBug", 0), S(STALL, 20), S("GbStackWord", PC)],
            [Branch(eq("GbHalted", 0), fetch(rom_aot, banked, expanded=expanded), [])],
        ),
    ]


def retire(port):
    return [
        Branch(eq("GbEnable", 1), [S("GbIME", 1), S("GbEnable", 0)], []),
        dispatch(port),
    ]


# Bound the number of raster writes in a single clocked step.
HALT_ROWS = 16


def halted_row(lines=1):
    """Count the falling edges of the selected DIV bit over whole rows.

    No CPU bus access occurs while halted. Stop before any TIMA overflow
    or possible STAT interrupt, even when that interrupt is masked by IE.
    """
    duration = 456 * lines
    bit = "GbTimerBit"
    period = E("*", bit, 2)
    # Round down explicitly before division. Logix can round a DINT
    # quotient to nearest, and DIV may wrap during the interval.
    phase = mask(DIV, E("-", period, 1))
    whole = mask(E("+", phase, duration), E("-", 65536, period))
    timed = [
        S("GbEdges", E("/", whole, period)),
        Branch(
            E("<", E("+", TIMA, "GbEdges"), 256),
            [
                inc(TIMA, "GbEdges"),
                S("GbClockHigh", mask(E("+", DIV, duration), bit)),
                S("GbStride", duration),
            ],
            [],
        ),
    ]
    first = E("+", LINE, 1)
    if lines == 1:
        misses = ne(first, LYC)
    else:
        # Stay strictly before VBlank. Even if IE masks a STAT interrupt,
        # the scheduler must stop before the interrupt request is latched.
        misses = either(E("<", LYC, first), E(">", LYC, E("+", LINE, lines)))
    safe = both(eq(mask(STAT, 56), 0), either(eq(mask(STAT, 64), 0), misses))
    if lines > 1:
        # A visible window advances its own counter. Use the single-line
        # path whenever both the background and window are enabled.
        safe = both(safe, both(E("<", LINE, 144 - lines), ne(mask(LCD, 33), 33)))
    return Branch(
        both(safe, both(eq(MODE, 0), eq("GbLate", 0))),
        [Branch(eq(bit, 0), [S("GbStride", duration)], timed)],
        [],
    )


# Late HBlank starts beyond the longest modeled sprite penalty.
IDLE_DOT = 380
POLL_DOTS = 28


def poll_clock_idle():
    return both(eq(mask(STAT, 120), 0), eq("GbTimerBit", 0))


def idle_stride(banked=False, *, group_rows=False):
    """Cross visible rows only when the guest cannot observe their interior.

    Start and end late in HBlank, past the longest modeled sprite penalty.
    HALT advances a whole number of rows. A seven-M-cycle poll instead
    takes 16 or 17 complete trips (448 or 476 dots), keeping its exact phase.
    Stop in HBlank at the latest on line 143, before the VBlank interrupt.
    """
    quiet = poll_clock_idle()
    devices = either("GbReload", either("GbDma", "GbSerial"))
    ready = either(either(WAIT, STALL), either("GbBug", "GbEnable"))
    # LDH A,(high RAM) / AND A / JR Z back to the load. Require the
    # fixed point of the loop, including all flags and the stable RAM byte.
    offset = mem(E("+", PC, 1))
    poll = both(
        both(eq(mem(PC), 0xF0), rt.within(offset, 128, 255)),
        both(
            eq(mem(E("+", PC, 2)), 0xA7),
            both(eq(mem(E("+", PC, 3)), 0x28), eq(mem(E("+", PC, 4)), 251)),
        ),
    )
    flags = both(eq(either(A, either(NZ, CY)), 0), eq(NH, 32))
    # Studio 20 cannot compile GbMem[... + GbMem[...]]. Keep the index
    # separate and guard PC before evaluating any lookahead operand.
    short = 456 // POLL_DOTS * POLL_DOTS
    duration = Branch(
        E("<", DOT, IDLE_DOT + 456 - short),
        [S("GbStride", short + POLL_DOTS)],
        [S("GbStride", short)],
    )
    check_byte = [
        S("GbIdleAddr", E("+", 0xFF00, offset)),
        Branch(eq(mem("GbIdleAddr"), 0), [duration], []),
    ]
    check_loop = Branch(
        both(eq(OP, 0x28), E("<", PC, 16380 if banked else 32764)),
        [Branch(both(flags, poll), check_byte, [])],
        [],
    )
    halt = [halted_row()]
    if group_rows:
        halt = [halted_row(HALT_ROWS), Branch(eq("GbStride", 4), halt, [])]
    choose = Branch(eq("GbHalted", 1), halt, [Branch(quiet, [check_loop], [])])
    safe = Branch(both(eq(either(ready, devices), 0), eq(PENDING, 0)), [choose], [])
    return [
        S("GbStride", 4),
        Branch(both(E(">", DOT, IDLE_DOT - 1), E("<", LINE, 143)), [safe], []),
    ]


def idle_fill():
    # Without a visible window all rows have the same scroll and palette.
    # Track the WY match even if the window is enabled later in this frame.
    wy = mem(0xFF4A)
    return [
        S("GbRoom", E("+", LINE, HALT_ROWS)),
        Branch(
            both(E(">", wy, LINE), E("<", wy, E("+", "GbRoom", 1))),
            [S("GbWyHit", 1)],
            [],
        ),
        S("GbPhysical", packed(LCD, mem(0xFF42), mem(0xFF43))),
        S("GbLastPlan", packed(mem(0xFF47), mem(0xFF48), mem(0xFF49))),
        While(
            E("<", LINE, "GbRoom"),
            [
                inc(LINE),
                S(E("table", LINE, "GbRaster"), "GbPhysical"),
                S(E("table", E("+", LINE, 144), "GbRaster"), "GbLastPlan"),
                S(E("table", E("+", LINE, 288), "GbRaster"), 0),
            ],
        ),
    ]


def idle_row(*, group_rows=False):
    single = [
        inc(DOT, E("-", "GbStride", 456)),
        inc(LINE),
        Branch(eq(LINE, mem(0xFF4A)), [S("GbWyHit", 1)], []),
        *capture(),
    ]
    render = single
    if group_rows:
        render = [Branch(eq("GbStride", HALT_ROWS * 456), idle_fill(), single)]
    # A poll requires all STAT sources disabled. A halted CPU also
    # permits coincidence IRQs only when this interval misses LYC.
    return [
        S(DIV, mask(E("+", DIV, "GbStride"), 65535)),
        S(mem(0xFF04), high(DIV)),
        inc("GbFrameDots", "GbStride"),
        *render,
        S(LY, LINE),
        *stat_latches(),
        S("GbStatLine", 0),
    ]


def stack_stride():
    """Only fold complete pairs in plain RAM. Keep the final stack_bus tick."""
    # The intervening clock work cannot observe these bytes. PUSH writes
    # high first. POP reads low first. RET reads both before its final tick.
    push = either(rt.within(SP, 0xC002, 0xE001), rt.within(SP, 0xFF82, 0x10000))
    pop = either(rt.within(SP, 0xC000, 0xDFFF), rt.within(SP, 0xFF80, 0xFFFE))
    returning = eq("GbStack", 3)
    complete = either(ne("GbStack", 3), E(">", WAIT, 8))
    high_byte = [
        S(rt.ADDR, SP),
        S(DATA, mem(SP)),
        inc("GbStackWord", E("*", DATA, 256)),
        inc(SP),
    ]
    slow = [S("GbStride", 4)]
    return Branch(
        eq("GbStack", 1),
        [Branch(push, [inc(SP, -1), S(mem(SP), high("GbStackWord"))], slow)],
        [
            Branch(
                both(pop, complete),
                [S("GbStackWord", mem(SP)), inc(SP), Branch(returning, high_byte, [])],
                slow,
            )
        ],
    )


def advance_divider():
    # The first four dots were already charged before interrupt sampling.
    return [
        S(DIV, mask(E("+", DIV, E("-", "GbStride", 4)), 65535)),
        S(mem(0xFF04), high(DIV)),
    ]


def timer_limit():
    # DIV already includes the first tick. A power-of-two timer tap
    # changes at the next multiple. Sample that edge on the next dispatch.
    bit = "GbTimerBit"
    return E("-", bit, mask(DIV, E("-", bit, 1)))


def halt_stride():
    """Stop at the next display event or just before a timer transition."""
    stride = "GbStride"
    # Keep the first mode-2 tick and the early LY reset on line 153.
    # lcd_clock scans all intervening objects before it enters mode 3.
    oam = [Branch(ne(DOT, 0), [S(stride, E("-", 84, DOT))], [])]
    line_end = [
        S(stride, E("-", 456, DOT)),
        Branch(both(eq(LINE, 153), eq(DOT, 0)), [S(stride, 4)], []),
        # Land in late HBlank so a quiet HALT can still skip whole rows.
        Branch(both(eq(MODE, 0), E("<", DOT, IDLE_DOT)), [S(stride, E("-", IDLE_DOT, DOT))], []),
    ]
    lcd = Branch(
        both(E("<", LINE, 144), E("<", DOT, 84)),
        oam,
        [Branch(eq(MODE, 3), [S(stride, E("-", "GbBlank", DOT))], line_end)],
    )
    off = [Branch(E("<", "GbFrameDots", 70224), [S(stride, E("-", 70224, "GbFrameDots"))], [])]
    limit = timer_limit()
    return [
        Branch(ne(mask(LCD, 128), 0), [lcd], off),
        Branch(ne("GbTimerBit", 0), [Branch(E(">", stride, limit), [S(stride, limit)], [])], []),
        *advance_divider(),
    ]


def instruction_stride():
    """Advance to the first bus operation or retirement of this instruction.

    The first timer tick and fetch have already happened. No other interrupt
    can enter until retirement. Keep the four-dot path when an intervening
    device event or a request boundary could expose intermediate state.
    """
    stride = "GbStride"
    end = E("+", DOT, WAIT)
    busy = either("GbReload", either("GbDma", "GbSerial"))
    # OAM sees the pre-retirement bytes through dot 80. We can land on
    # dot 84 but cannot skip over it, HBlank or the early LY change.
    search = both(ne(DOT, 0), E("<", end, 85))
    drawing = both(E(">", DOT, 83), either(ne(MODE, 3), E("<", end, "GbBlank")))
    visible = either(search, drawing)
    blank = both(E(">", LINE, 143), either(ne(LINE, 153), ne(DOT, 0)))
    display_on = both(E("<", end, 457), either(visible, blank))
    display_off = both(eq(mask(LCD, 128), 0), E("<", E("+", "GbFrameDots", WAIT), 70225))
    # LD (a16),SP has two independently mapped writes. Stop at the first.
    width = [
        S(stride, WAIT),
        Branch(ne("GbStack", 0), [stack_stride()], [Branch(eq(OP, 8), [inc(stride, -4)], [])]),
        *advance_divider(),
        S(WAIT, E("-", WAIT, E("-", stride, 4))),
    ]
    # WAIT includes the first tick. At equality the next timer transition
    # is the first tick of the following dispatch.
    quiet_timer = either(eq("GbTimerBit", 0), E("<", WAIT, E("+", timer_limit(), 1)))
    instruction = Branch(
        both(E(">", WAIT, 4), quiet_timer),
        [Branch(either(display_off, display_on), width, [])],
        [],
    )
    choose = Branch(ne("GbHalted", 0), halt_stride(), [instruction])
    return [Branch(eq(busy, 0), [choose], [])]


def direct_instruction(rom_aot, banked, blocks=()):
    """Prefetch only when sampling the first timer tick cannot affect decoding.

    If an instruction straddles an event, WAIT is now nonzero and the
    ordinary path uses the already decoded instruction. The first timer
    tick still runs before any visible effect of the instruction.
    """
    busy = either(either(WAIT, STALL), either("GbHalted", "GbLate"))
    devices = either("GbReload", either("GbDma", "GbSerial"))
    # Fetch reads up to three bytes. Stay below the I/O page, including
    # its DIV, TIMA and IF latches, and respect pending interrupt entry.
    ready = both(eq(either(busy, devices), 0), E("<", PC, 0xFEFE))
    can_fetch = both(ready, either(eq("GbIME", 0), eq(PENDING, 0)))
    end = E("+", DOT, WAIT)
    # Outside sprite search, no LCD work is visible until the next mode
    # change, LY reset or scanline boundary. Leave those ticks to lcd_clock.
    stable = both(ne(mask(LCD, 128), 0), both(E(">", DOT, 83), E("<", end, 456)))
    stable = both(stable, either(ne(MODE, 3), E("<", end, "GbBlank")))
    timer = either(eq("GbTimerBit", 0), E("<", WAIT, timer_limit()))
    simple = both(eq("GbStack", 0), ne(OP, 8))
    finish = [
        S("GbStride", WAIT),
        S(DIV, mask(E("+", DIV, WAIT), 65535)),
        S(mem(0xFF04), high(DIV)),
        inc(DOT, WAIT),
        inc("GbFrameDots", WAIT),
        S(WAIT, 0),
        S("GbRetire", 1),
    ]
    return Branch(
        can_fetch,
        fetch(
            rom_aot,
            banked,
            expanded=bool(blocks),
            blocks=blocks,
            after=[Branch(both(simple, both(stable, timer)), finish, [])],
        ),
        [],
    )


def bus_cycle(port, complete):
    return Branch(
        ne(STALL, 0),
        enter_irq(),
        [
            Branch(
                ne(WAIT, 0),
                [
                    Branch(ne("GbStack", 0), stack_bus(port), []),
                    Branch(both(eq(OP, 8), eq(WAIT, 8)), rt.access(WORD, mask(SP)), []),
                    inc(WAIT, -4),
                    Branch(eq(WAIT, 0), complete, []),
                ],
                [],
            )
        ],
    )


@lru_cache(maxsize=8)
def step(rom_aot=False, skip_idle=False, banked=False, blocks=()):
    port = bank_port if banked else read_port
    # Sample the divider before checking IF. DMA and LCD changes then
    # precede this cycle's data access. WAIT survives a VBlank yield.
    sample = [
        *bus(0xFF00, dest="GbJoy"),
        Branch(ne(mask(both("GbLines", E("XOR", "GbJoy", 15)), 15), 0), [request(16)], []),
        S("GbLines", "GbJoy"),
    ]
    start = [
        *timer_clock(),
        Branch(both(eq(STALL, 0), eq(WAIT, 0)), boundary(rom_aot, banked, bool(blocks)), []),
    ]
    commit = Branch(ne(WRITE, 0), write_bus(banked, coverage=skip_idle), [])
    if blocks:
        commit = Branch(ne(WRITE, 0), [Branch(plain_store(), [store_ram(WRITE, DATA)], commit.yes)], [])
    if not skip_idle:
        return [
            *sample,
            S(WRITE, 0),
            *start,
            *lcd_clock(),
            *dma_clock(banked),
            bus_cycle(port, retire(port)),
            commit,
        ]

    # The physical joypad lines can change only when the host input or the
    # selected row changes. Preserve falling-edge IRQ timing on the next slot.
    changed = either(ne("GbKeys", "GbSampleKeys"), ne(mask("GbJoy", 48), mem(0xFF00)))
    slow = [
        *start,
        *instruction_stride(),
        *lcd_clock("GbStride"),
        *dma_clock(banked, coverage=True),
        bus_cycle(port, [S("GbRetire", 1)]),
    ]
    direct = direct_instruction(rom_aot, banked, blocks)
    if blocks:
        from .clockcode import dma_loop

        direct = Branch(ne("GbDma", 0), [dma_loop(banked)], [direct])
    tick = [
        S("GbRetire", 0),
        direct,
        # 0 needs the device tick. 1 retires one decoded instruction.
        # 2 executed a group in one clock interval. Only the last write remains.
        Branch(eq("GbRetire", 0), slow, []),
        Branch(eq("GbRetire", 1), retire(port), []),
        commit,
    ]
    return [
        Branch(changed, [*sample, S("GbSampleKeys", "GbKeys")], []),
        S(WRITE, 0),
        *idle_stride(banked, group_rows=bool(blocks)),
        Branch(eq("GbStride", 4), tick, idle_row(group_rows=bool(blocks))),
    ]
