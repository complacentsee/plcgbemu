"""Bounded instruction dispatch for unbanked cartridges with computed jumps.

Each opcode has one implementation shared by every guest address. The IR below
drives both the local execution model and the ST loop. This is a frame model,
without a cycle-accurate PPU, sound device, timer interrupts or link partner.
"""

from dataclasses import dataclass
from functools import lru_cache, partial

from . import decode as d
from .compiler import (
    CY,
    NH,
    NZ,
    PC,
    REGS,
    SP,
    A,
    bit,
    bus,
    extended,
    half,
    high,
    lower,
    mask,
    pair,
    set_pair,
)
from .ir import Branch, Call, mem, value
from .ir import Expr as E
from .ir import Store as S
from .timer import FRAME

LO, WORD = "GbLo", "GbWord"
ADDR, DATA, WRITE = "GbAddr", "GbData", "GbWrite"
OP, CB, SEL = "GbOp", "GbCb", "GbSelect"
TICKS = "GbTicks"
TAGS = (
    LO,
    WORD,
    DATA,
    WRITE,
    OP,
    CB,
    SEL,
    "GbPhase",
    "GbBatch",
    TICKS,
    "GbJoy",
    "GbLines",
    "GbRam",
    "GbTimer",
)
BATCH = 8
SIZES = d.SIZE | {0x08: 3, 0x33: 1, 0x3B: 1, 0xE8: 2, 0xF8: 2, 0xF9: 1, 0xE2: 1, 0xF2: 1, 0xE9: 1}
FAULT = "GbFault"


def validate(rom, *, clocked=False):
    # Two ROM banks and one 8 KiB RAM bank need no bank switching.
    layouts = (b"\x00\x00\x00", b"\x02\x00\x02", b"\x03\x00\x02")
    if clocked:
        if len(rom) == 65536 and rom[0x147:0x14A] == b"\x01\x01\x00" and rom[0x143] != 0xC0:
            return
        # Two-bank MBC5, fixed initial mapping and one RAM bank.
        layouts += (b"\x1a\x00\x02", b"\x1b\x00\x02")
    if len(rom) != 32768 or rom[0x147:0x14A] not in layouts or rom[0x143] == 0xC0:
        raise d.Unsupported("expected a supported 32 KiB DMG layout or 64 KiB MBC1 without RAM (--clocked)")


@dataclass
class Case:
    key: object
    arms: dict

    def run(self, state):
        actions = self.arms.get(value(self.key, state))
        if actions is None:
            state[FAULT] = 1
            return
        for action in actions:
            action.run(state)

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}CASE {self.key} OF"
        for key, actions in self.arms.items():
            yield f"{pad}    {key}:"
            for action in actions:
                yield from action.st(pad + "        ", after_write, bulk_dma=bulk_dma)
        yield pad + "ELSE"
        yield pad + "    GbFault := 1;"
        yield pad + "END_CASE;"


def within(x, low, high):
    return E("AND", E(">", x, low - 1), E("<", x, high))


def checked_stack(actions, *, take=False):
    # Guard both bytes, including odd stack pointers. SP is the next free
    # boundary on push and the address of the low byte on pop.
    offset = 0 if take else 2
    valid = E(
        "OR",
        within(SP, 0xC000 + offset, 0xDFFF + offset),
        within(SP, 0xFF80 + offset, 0xFFFE + offset),
    )
    return [Branch(valid, actions, [S(FAULT, 4)])]


def push(lo, hi, after):
    return checked_stack([S(SP, E("-", SP, 2)), S(mem(SP), lo), S(mem(E("+", SP, 1)), hi), *after])


def pop(actions):
    return checked_stack([*actions, S(SP, E("+", SP, 2))], take=True)


def clocks(op, cb=0):
    """SM83 clocks for a supported instruction, before taken-branch adjustments."""
    if op == 0x08:
        return 20
    if op in (0x33, 0x3B, 0xF9):
        return 8
    if op in (0xE8, 0xF8):
        return 16 if op == 0xE8 else 12
    if op == 0xCB:
        if cb & 7 != 6:
            return 8
        return 12 if cb & 192 == 64 else 16
    if op == d.CALL:
        return 24
    if op in d.PUSH | d.RST or op in (0xC3, 0xC9, d.RETI, 0xEA, 0xFA, 0xF5):
        return 16
    if SIZES[op] == 3 or op in d.POP or op in (0x18, 0x34, 0x35, 0x36, 0xE0, 0xF0, 0xF1):
        return 12
    if op in d.PAIR_STEP | d.PAIR_INDIRECT | d.RET or op in (
        0x09,
        0x19,
        0x29,
        0x39,
        0xE2,
        0xF2,
    ):
        return 8
    if 0x40 <= op < 0xC0 and op != d.HALT and (op & 7 == 6 or 0x70 <= op <= 0x77):
        return 8
    return 4 * SIZES[op]


def tick(n):
    return S(TICKS, E("+", TICKS, n))


def timer_edges(offset=0):
    # The low ten divider bits determine the phase of the 4096 Hz clock.
    elapsed = E("+", mask("GbPhase", 1023), E("+", TICKS, offset))
    return E("/", mask(elapsed, -1024), 1024)


def sample_timer(offset=0):
    # Free-running TIMA with zero reload, no timer IRQ delivery.
    count = E("+", mem(0xFF05), E("-", timer_edges(offset), "GbTimer"))
    return [
        Branch(
            E("=", mem(0xFF07), 4),
            [
                Branch(E(">", count, 255), [S(mem(0xFF0F), E("OR", mem(0xFF0F), 4))], []),
                S(mem(0xFF05), mask(count)),
                S("GbTimer", timer_edges(offset)),
            ],
            [],
        )
    ]


def timer_write():
    """Only a zero-reload, interrupt-masked 4096 Hz counter is supported."""
    running = E("=", mem(0xFF07), 4)
    bad_config = E("OR", E("<>", mem(0xFF06), 0), E("<>", mask(mem(0xFFFF), 4), 0))
    start = [Branch(bad_config, [S(FAULT, 6)], [S("GbTimer", timer_edges())])]
    configure = [
        S(DATA, mask(DATA, 7)),
        Branch(E("=", DATA, 4), start, [Branch(E(">", DATA, 4), [S(FAULT, 6)], [])]),
    ]
    reset_div = [
        Branch(running, [S(FAULT, 6)], []),
        S(DATA, 0),
        S("GbPhase", mask(E("-", 0, TICKS), 65535)),
    ]
    # Commit pending increments before changing TIMA or disabling TAC.
    return [
        *sample_timer(),
        Branch(E("=", WRITE, 0xFF04), reset_div, []),
        Branch(
            E("=", WRITE, 0xFF06),
            [
                Branch(E("AND", running, E("<>", DATA, 0)), [S(FAULT, 6)], []),
            ],
            [],
        ),
        Branch(E("=", WRITE, 0xFF07), configure, []),
    ]


def port_body(offset):
    # Sample DIV at the data read. Translated code includes the constant
    # clocks of earlier instructions in the same section in this offset.
    divider = high(E("+", "GbPhase", E("+", TICKS, offset)))
    # LDH reads use the same active-low joypad rows as the static compiler.
    return [
        Branch(
            E("OR", E("=", ADDR, 0xFF05), E("=", ADDR, 0xFF0F)),
            [*sample_timer(offset), S(DATA, mem(ADDR))],
            [],
        ),
        Branch(E("=", ADDR, 0xFF04), [S(DATA, divider)], []),
        Branch(E("=", ADDR, 0xFF00), bus(0xFF00, dest=DATA), []),
        Branch(
            E("=", ADDR, 0xFF44),
            [
                Branch(
                    E("=", mask(mem(0xFF40), 128), 0),
                    [S(DATA, 0)],
                    [
                        S(DATA, E("+", DATA, 1)),
                        Branch(E(">", DATA, 153), [S(DATA, 0)], []),
                    ],
                ),
                S(mem(0xFF44), DATA),
            ],
            [],
        ),
        Branch(E("=", ADDR, 0xFF41), [S(DATA, mask(DATA, 0xF8))], []),
    ]


# Only the slow I/O branch calls this routine. Keep the incoming bus
# byte even for ports that do not need a synthetic value.
PORT_OFFSET = "GbPortOffset"
READ_PORT = Call(
    "ReadPort",
    tuple(port_body(PORT_OFFSET)),
    frozenset((ADDR, DATA, PORT_OFFSET, TICKS, "GbPhase", "GbKeys", "GbTimer")),
    frozenset((DATA, "GbTimer")),
)


def read_port(offset):
    return [S(PORT_OFFSET, offset), READ_PORT]


def plain_ram(address):
    """Addresses with no port, mirroring or open-bus behavior."""
    return (
        0x8000 <= address < 0xA000
        or 0xC000 <= address < 0xE000
        or 0xFE00 <= address < 0xFEA0
        or 0xFF80 <= address < 0xFFFF
    )


def access(address, source=None, dest=A, *, offset=0, port=read_port):
    # Defer writes until after the opcode so DMA and display logging have
    # one common site. Capture the address before post-incrementing HL.
    if source is not None:
        # Zero marks "no pending write". $0000 and $0001 address the
        # same RAM gate on MBC1 and are both inert on ROM-only carts.
        return [
            S(WRITE, address),
            S(DATA, source),
            Branch(E("=", WRITE, 0), [Branch(E("<>", mem(0x147), 0), [S(WRITE, 1)], [])], []),
        ]
    # Most loads read ROM, VRAM or work RAM. Keep the echo, unusable
    # gap and I/O checks off those paths. Echo reads use the original
    # work RAM byte, even when the shadow address contains stale data.
    return [
        S(ADDR, address),
        S(DATA, mem(ADDR)),
        Branch(
            E(">", ADDR, 0xDFFF),
            [
                Branch(E("<", ADDR, 0xFE00), [S(DATA, mem(E("-", ADDR, 0x2000)))], []),
                *([Branch(within(ADDR, 0xFF00, 0xFF80), port(offset), [])] if port is read_port else []),
                Branch(within(ADDR, 0xFEA0, 0xFF00), [S(DATA, 255)], []),
            ],
            [
                Branch(
                    E("AND", within(ADDR, 0xA000, 0xC000), E("=", "GbRam", 0)), [S(DATA, 255)], []
                )
            ],
        ),
        *([] if port is read_port else port(offset)),
        S(dest, DATA),
    ]


def write_bus():
    # Ignore writes to an inert ROM-only cartridge, disabled cartridge RAM
    # and the unusable gap above OAM. Audio registers are silent latches.
    writable = E(
        "OR",
        within(WRITE, 0x8000, 0xA000),
        E("OR", within(WRITE, 0xC000, 0xFEA0), E(">", WRITE, 0xFEFF)),
    )
    return [
        Branch(
            E("OR", writable, E("AND", within(WRITE, 0xA000, 0xC000), E("=", "GbRam", 1))),
            [
                Branch(within(WRITE, 0xE000, 0xFE00), [S(WRITE, E("-", WRITE, 0x2000))], []),
                Branch(E("=", WRITE, 0xFF00), [S(DATA, mask(DATA, 48))], []),
                Branch(within(WRITE, 0xFF04, 0xFF08), timer_write(), []),
                Branch(
                    E("=", WRITE, 0xFFFF),
                    [
                        Branch(
                            E("AND", E("=", mem(0xFF07), 4), E("<>", mask(DATA, 4), 0)),
                            [S(FAULT, 6)],
                            [],
                        ),
                    ],
                    [],
                ),
                Branch(E("=", WRITE, 0xFF0F), sample_timer(), []),
                S(mem(WRITE), DATA),
                Branch(E("=", WRITE, 0xFF46), bus(0xFF46, DATA), []),
            ],
            [
                Branch(
                    E("AND", E("<", WRITE, 0x2000), E("<>", mem(0x147), 0)),
                    [bit("GbRam", E("=", mask(DATA, 15), 10))],
                    [],
                )
            ],
        )
    ]


def interrupt():
    # Inputs change once per request. A selected P1 line falling while
    # asleep wakes the guest before this request's VBlank. Its next HALT
    # consumes that VBlank without requesting another host input.
    joy = E("<>", mask(mem(0xFFFF), 16), 0)
    falling = mask(E("AND", "GbLines", E("XOR", DATA, 15)), 15)
    ready = E("AND", E("=", "GbIME", 1), E("=", mask(mem(0xFFFF), 1), 1))
    # A long request may have run past VBlank. Deliver its pending
    # event immediately instead of moving the divider backwards.
    blank = [
        Branch(E("<", TICKS, FRAME), [S(TICKS, FRAME)], []),
        *sample_timer(),
        S("GbTimer", 0),
        S("GbPhase", mask(E("+", "GbPhase", TICKS), 65535)),
        S(TICKS, 20),
        S(mem(0xFF04), high("GbPhase")),
        S(mem(0xFF0F), mask(mem(0xFF0F), 254)),
        S(PC, d.VBLANK),
    ]
    edge = [tick(20), S(mem(0xFF0F), mask(mem(0xFF0F), 239)), S(PC, 0x60)]
    dispatch = [
        S("GbJoy", 0),
        Branch(
            joy, [*bus(0xFF00, dest=DATA), Branch(E("<>", falling, 0), [S("GbJoy", 1)], [])], []
        ),
        Branch(E("=", "GbJoy", 1), edge, blank),
        S("GbIME", 0),
        S("GbHalted", 0),
    ]
    return [
        Branch(
            E("=", mask(mem(0xFF40), 128), 0),
            [S(FAULT, 3)],
            [Branch(ready, push(mask(PC), high(PC), dispatch), [S(FAULT, 6)])],
        )
    ]


def parked():
    return [
        S("GbHalted", 1),
        Branch(E("<>", mask(mem(0xFFFF), 16), 0), bus(0xFF00, dest="GbLines"), []),
        S("GbYield", E("-", 1, "GbJoy")),
    ]


def control(op, *, polling=True):
    # PC already points past this instruction, including the return address.
    if op == d.HALT:
        return parked()
    if op == 0xE9:
        return [S(PC, pair("HL"))]
    if op in d.CALLS | d.RST:
        taken = push(mask(PC), high(PC), [S(PC, op & 56 if op in d.RST else WORD)])
    elif op in d.RET:
        resume = S(PC, E("+", mem(SP), E("*", mem(E("+", SP, 1)), 256)))
        taken = pop([resume, S("GbIME", 1)] if op == d.RETI else [resume])
    elif op in d.JR:
        taken = [
            S(PC, E("+", PC, LO)),
            Branch(E(">", LO, 127), [S(PC, E("-", PC, 256))], []),
            S(PC, mask(PC, 65535)),
        ]
        if polling and op == 0x28:
            # Exact LDH A,[high RAM] / AND A / JR Z back to the load.
            # The next command interrupts before the retry, preserving flags.
            match = E(
                "AND",
                E("=", mem(PC), 0xF0),
                E(
                    "AND",
                    within(mem(E("+", PC, 1)), 128, 255),
                    E("=", mem(E("+", PC, 2)), 0xA7),
                ),
            )
            taken.append(
                Branch(
                    E("AND", E("=", LO, 251), E("<", PC, 32764)),
                    [Branch(match, parked(), [])],
                    [],
                )
            )
    else:
        taken = [S(PC, WORD)]
    if op in d.RST or op in (0xC9, d.RETI, 0xC3, 0x18, d.CALL):
        return taken
    cond = (E("<>", NZ, 0), E("=", NZ, 0), E("=", CY, 0), E("<>", CY, 0))
    extra = 12 if op in d.CALLS | d.RET else 4
    return [Branch(cond[(op >> 3) & 3], [tick(extra), *taken], [])]


def prefix(*, port=read_port, charge=True, registers_only=False):
    # Factor the eight register choices out of the 32 CB operations.
    def operand(address, source=None, dest=A):
        return [S(dest, CB)] if source is None else [S(CB, source)]

    read, write = {}, {}
    for n, reg in enumerate(REGS):
        if registers_only and not reg:
            continue
        if reg:
            read[n] = [S(CB, reg)]
        else:
            read[n] = access(pair("HL"), dest=CB, offset=12, port=port)
            if charge:
                read[n].append(Branch(E("=", mask(LO, 192), 64), [tick(4)], [tick(8)]))
        write[n] = [S(reg, CB)] if reg else access(pair("HL"), CB)
    operations = {i: extended(i + 6, operand) for i in range(0, 256, 8)}
    return [
        S(SEL, mask(LO, 7)),
        Case(SEL, read),
        Case(mask(LO, 248), operations),
        Branch(E("<>", mask(LO, 192), 64), [Case(SEL, write)], []),
    ]


def opcode(op, size, prior=0, *, port=read_port, memory=access):
    offset = prior + (8 if op in (0x34, 0x35) else clocks(op))
    if op in d.ENDS or op == 0xE9:
        return control(op)
    if op == 0xCB:
        return prefix()
    if op == 0x08:
        # LD (a16),SP stores the low byte first. Check both addresses
        # before either store. Mixed regions and ports need bus effects.
        valid = E(
            "OR",
            E("OR", within(WORD, 0x8000, 0x9FFF), within(WORD, 0xC000, 0xDFFF)),
            E("OR", within(WORD, 0xFE00, 0xFE9F), within(WORD, 0xFF80, 0xFFFE)),
        )
        stores = [S(mem(WORD), mask(SP)), S(mem(E("+", WORD, 1)), high(SP))]
        return [Branch(valid, stores, [S(FAULT, 2)])]
    if op in (0x33, 0x3B):
        return [S(SP, mask(E("+" if op == 0x33 else "-", SP, 1), 65535))]
    if op in (0xE8, 0xF8):
        # ADD SP,e8 and LD HL,SP+e8 use the unsigned low byte for H/C.
        result = mask(E("+", SP, DATA), 65535)
        return [
            S(NZ, 1),
            half(E(">", E("+", mask(SP, 15), mask(LO, 15)), 15)),
            bit(CY, E(">", E("+", mask(SP), LO), 255)),
            S(DATA, LO),
            Branch(E(">", LO, 127), [S(DATA, E("-", LO, 256))], []),
            *([S(SP, result)] if op == 0xE8 else set_pair("HL", result)),
        ]
    if op == 0xF9:
        return [S(SP, pair("HL"))]
    if op == 0x31:
        return [
            Branch(
                E("OR", within(WORD, 0xC000, 0xE001), within(WORD, 0xFF80, 0x10000)),
                [S(SP, WORD)],
                [S(FAULT, 4)],
            )
        ]
    if op in (0xE2, 0xF2, 0xE0, 0xF0):
        index = "GbC" if op in (0xE2, 0xF2) else LO
        address = E("+", 0xFF00, index)
        if op in (0xE0, 0xE2):
            # LDH always addresses FF00–FFFF. Its pending write can
            # never collide with the zero sentinel or the RAM gate.
            return [S(WRITE, address), S(DATA, A)]
        # LDH addresses can only reach I/O, high RAM or IE. Only the
        # I/O page needs special reads (joypad, LCD status and scanline).
        return [
            S(ADDR, address),
            S(DATA, mem(ADDR)),
            Branch(E("<", index, 128), port(offset), []),
            S(A, DATA),
        ]
    arg = WORD if size == 3 else LO
    return lower(
        d.Instruction(0, op, arg, size),
        partial(memory, offset=offset, port=port),
        push_pair=push,
        pop_pair=pop,
    )


def hram():
    """Recognize complete DMA routines only. Never dispatch arbitrary HRAM."""

    def byte(n):
        return mem(E("+", PC, n))

    def matches(pattern, actions):
        # Check extent separately. Logix expressions need not short circuit.
        checks = [E("=", byte(i), b) for i, b in enumerate(pattern) if b is not None]
        while len(checks) > 1:
            checks = [E("AND", a, b) for a, b in zip(checks[::2], checks[1::2])] + (
                checks[-1:] if len(checks) % 2 else []
            )
        valid = Branch(checks[0], actions, [S(FAULT, 7)])
        return [Branch(E("<", PC, 0x10000 - len(pattern)), [valid], [S(FAULT, 7)])]

    def transfer(page):
        return [
            Branch(E(">", TICKS, 1073741824), [S(TICKS, E("-", TICKS, 536870912))], []),
            tick(672),
            *bus(0xFF46, page),
            S(A, 0),
            S(NZ, 0),
            S(NH, 64),
        ]

    stub = d.DMA_STUB
    plain = matches(stub, [*transfer(A), *control(0xC9)])
    immediate = matches([0x3E, None, *stub], [tick(8), *transfer(byte(1)), *control(0xC9)])
    # LDH A,[page byte] / OR A / RET Z. The nonzero path falls into DMA.
    conditional = matches(
        [0xF0, None, 0xB7, 0xC8, *stub],
        [
            Branch(
                within(byte(1), 0x80, 0xFF),
                [
                    # Studio rejects a second array subscript inside GbMem[...].
                    S(A, byte(1)),
                    S(A, mem(E("+", 0xFF00, A))),
                    S(NZ, A),
                    S(NH, 0),
                    S(CY, 0),
                    Branch(E("=", A, 0), [tick(36)], [tick(24), *transfer(A)]),
                    *control(0xC9),
                ],
                [S(FAULT, 7)],
            )
        ],
    )
    # PUSH AF / LD A,page / DMA wait / POP AF / RETI. Preserve the
    # stack writes as well as the register and IME effects.
    saved = matches(
        [0xF5, 0x3E, None, *stub[:-1], 0xF1, d.RETI],
        [
            *opcode(0xF5, 1),
            Branch(
                E("=", FAULT, 0),
                [
                    tick(36),
                    *transfer(byte(2)),
                    *opcode(0xF1, 1),
                    *control(d.RETI),
                ],
                [],
            ),
        ],
    )
    return [
        Branch(
            within(PC, 0xFF80, 0x10000 - len(stub)),
            [
                Branch(
                    E("=", mem(PC), 0x3E),
                    immediate,
                    [
                        Branch(
                            E("=", mem(PC), 0xF0),
                            conditional,
                            [Branch(E("=", mem(PC), 0xF5), saved, plain)],
                        )
                    ],
                )
            ],
            [S(FAULT, 1)],
        )
    ]


@lru_cache(maxsize=1)
def step():
    # On the L61 a long CASE incurs a series of comparisons. Decode the
    # high nibble first, then use the full opcode within that group.
    groups = {}
    for op, size in sorted(SIZES.items()):
        setup = [S(PC, E("+", PC, size))]
        if size > 1:
            setup.insert(0, S(LO, mem(E("+", PC, 1))))
        if size == 3:
            setup.insert(1, S(WORD, E("+", LO, E("*", mem(E("+", PC, 2)), 256))))
        actions = setup + opcode(op, size) + [tick(clocks(op))]
        if size > 1:
            actions = [Branch(E("<", PC, 32769 - size), actions, [S(FAULT, 1)])]
        groups.setdefault(op & 0xF0, {})[op] = actions
    pages = {key: [Case(OP, arms)] for key, arms in groups.items()}
    return [
        Branch(
            E("=", "GbHalted", 1),
            interrupt(),
            [
                Branch(
                    E("<", PC, 32768),
                    [
                        S(WRITE, 0),
                        S(OP, mem(PC)),
                        Case(mask(OP, 0xF0), pages),
                        Branch(E("<>", WRITE, 0), write_bus(), []),
                    ],
                    hram(),
                )
            ],
        )
    ]
