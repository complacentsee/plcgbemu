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
    bus,
    extended,
    high,
    lower,
    mask,
    pair,
)
from .ir import Branch, mem, value
from .ir import Expr as E
from .ir import Store as S
from .timer import FRAME

LO, WORD = "GbLo", "GbWord"
ADDR, DATA, WRITE = "GbAddr", "GbData", "GbWrite"
OP, CB, SEL = "GbOp", "GbCb", "GbSelect"
TICKS = "GbTicks"
TAGS = (LO, WORD, DATA, WRITE, OP, CB, SEL, "GbPhase", "GbBatch", TICKS)
BATCH = 8
SIZES = d.SIZE | {0xE2: 1, 0xF2: 1, 0xE9: 1}
FAULT = "GbFault"


def validate(rom):
    if len(rom) != 32768 or any(rom[0x147:0x14A]) or rom[0x143] == 0xC0:
        raise d.Unsupported("runtime requires a 32 KiB monochrome ROM-only cartridge")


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
    return checked_stack(
        [S(SP, E("-", SP, 2)), S(mem(SP), lo), S(mem(E("+", SP, 1)), hi), *after]
    )


def pop(actions):
    return checked_stack([*actions, S(SP, E("+", SP, 2))], take=True)


def clocks(op, cb=0):
    """SM83 clocks for a supported instruction, before taken-branch adjustments."""
    if op == 0xCB:
        if cb & 7 != 6:
            return 8
        return 12 if cb & 192 == 64 else 16
    if op == d.CALL:
        return 24
    if op in d.PUSH | d.RST or op in (0xC3, 0xC9, d.RETI, 0xEA, 0xFA, 0xF5):
        return 16
    if (
        SIZES[op] == 3
        or op in d.POP
        or op in (0x18, 0x34, 0x35, 0x36, 0xE0, 0xF0, 0xF1)
    ):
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


def read_port(offset):
    # Sample DIV at the data read. Translated code includes the constant
    # clocks of earlier instructions in the same section in this offset.
    divider = high(E("+", "GbPhase", E("+", TICKS, offset)))
    # LDH reads use the same active-low joypad rows as the static compiler.
    return [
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


def plain_ram(address):
    """Addresses with no port, mirroring or open-bus behavior."""
    return (
        0x8000 <= address < 0xA000
        or 0xC000 <= address < 0xE000
        or 0xFE00 <= address < 0xFEA0
        or 0xFF80 <= address < 0x10000
    )


def access(address, source=None, dest=A, *, offset=0):
    # Defer writes until after the opcode so DMA and display logging have
    # one common site. Capture the address before post-incrementing HL.
    if source is not None:
        return [S(WRITE, address), S(DATA, source)]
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
                Branch(within(ADDR, 0xFF00, 0xFF80), read_port(offset), []),
                Branch(within(ADDR, 0xFEA0, 0xFF00), [S(DATA, 255)], []),
            ],
            [Branch(within(ADDR, 0xA000, 0xC000), [S(DATA, 255)], [])],
        ),
        S(dest, DATA),
    ]


def write_bus():
    # Ignore writes to an inert ROM-only cartridge, the absent cartridge RAM
    # and the unusable gap above OAM. Audio registers are silent latches.
    writable = E(
        "OR",
        within(WRITE, 0x8000, 0xA000),
        E("OR", within(WRITE, 0xC000, 0xFEA0), E(">", WRITE, 0xFEFF)),
    )
    return [
        Branch(
            writable,
            [
                Branch(
                    within(WRITE, 0xE000, 0xFE00), [S(WRITE, E("-", WRITE, 0x2000))], []
                ),
                Branch(E("=", WRITE, 0xFF00), [S(DATA, mask(DATA, 48))], []),
                Branch(
                    E("=", WRITE, 0xFF04),
                    [S(DATA, 0), S("GbPhase", mask(E("-", 0, TICKS), 65535))],
                    [],
                ),
                Branch(
                    E("AND", E("=", WRITE, 0xFF07), E("<>", mask(DATA, 4), 0)),
                    [S(FAULT, 6)],
                    [],
                ),
                S(mem(WRITE), DATA),
                Branch(E("=", WRITE, 0xFF46), bus(0xFF46, DATA), []),
            ],
            [],
        )
    ]


def interrupt():
    # A long request may have run past VBlank. Deliver its pending
    # event immediately instead of moving the divider backwards.
    ready = E("AND", E("=", "GbIME", 1), E("=", mask(mem(0xFFFF), 1), 1))
    return [
        Branch(
            E("=", mask(mem(0xFF40), 128), 0),
            [S(FAULT, 3)],
            [
                Branch(
                    ready,
                    push(
                        mask(PC),
                        high(PC),
                        [
                            Branch(E("<", TICKS, FRAME), [S(TICKS, FRAME)], []),
                            S("GbPhase", mask(E("+", "GbPhase", TICKS), 65535)),
                            S(TICKS, 20),  # interrupt entry
                            S(mem(0xFF04), high("GbPhase")),
                            S(mem(0xFF0F), mask(mem(0xFF0F), 254)),
                            S("GbIME", 0),
                            S(PC, d.VBLANK),
                            S("GbHalted", 0),
                        ],
                    ),
                    [S(FAULT, 6)],
                )
            ],
        )
    ]


def parked():
    return [S("GbHalted", 1), S("GbYield", 1)]


def control(op):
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
        if op == 0x28:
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


def prefix():
    # Factor the eight register choices out of the 32 CB operations.
    def operand(address, source=None, dest=A):
        return [S(dest, CB)] if source is None else [S(CB, source)]

    read, write = {}, {}
    for n, reg in enumerate(REGS):
        if reg:
            read[n] = [S(CB, reg)]
        else:
            read[n] = access(pair("HL"), dest=CB, offset=12)
            read[n].append(Branch(E("=", mask(LO, 192), 64), [tick(4)], [tick(8)]))
        write[n] = [S(reg, CB)] if reg else access(pair("HL"), CB)
    operations = {i: extended(i + 6, operand) for i in range(0, 256, 8)}
    return [
        S(SEL, mask(LO, 7)),
        Case(SEL, read),
        Case(mask(LO, 248), operations),
        Branch(E("<>", mask(LO, 192), 64), [Case(SEL, write)], []),
    ]


def opcode(op, size, prior=0):
    offset = prior + (8 if op in (0x34, 0x35) else clocks(op))
    if op in d.ENDS or op == 0xE9:
        return control(op)
    if op == 0xCB:
        return prefix()
    if op == 0x31:
        return [
            Branch(
                E("OR", within(WORD, 0xC000, 0xE001), within(WORD, 0xFF80, 0xFFFF)),
                [S(SP, WORD)],
                [S(FAULT, 4)],
            )
        ]
    if op in (0xE2, 0xF2, 0xE0, 0xF0):
        port = "GbC" if op in (0xE2, 0xF2) else LO
        address = E("+", 0xFF00, port)
        if op in (0xE0, 0xE2):
            return access(address, A)
        # LDH addresses can only reach I/O, high RAM or IE. Only the
        # I/O page needs special reads (joypad, LCD status and scanline).
        return [
            S(ADDR, address),
            S(DATA, mem(ADDR)),
            Branch(E("<", port, 128), read_port(offset), []),
            S(A, DATA),
        ]
    arg = WORD if size == 3 else LO
    return lower(
        d.Instruction(0, op, arg, size),
        partial(access, offset=offset),
        push_pair=push,
        pop_pair=pop,
    )


def hram():
    # A short optional LD A,page precedes the standard DMA routine.
    stub = d.DMA_STUB
    # Collapsed DMA stub: LDH, LD, 40 DEC/JR pairs (last untaken), RET.
    # Limit the counter on this unusually long path even for the largest
    # scan budget. Keep the low divider bits and the pending VBlank.
    body = [
        Branch(E(">", TICKS, 1073741824), [S(TICKS, E("-", TICKS, 536870912))], []),
        tick(672),
        *bus(0xFF46, A),
        S(A, 0),
        S(NZ, 0),
        S(NH, 64),
        *control(0xC9),
    ]
    for n in reversed(range(len(stub))):
        body = [Branch(E("=", mem(E("+", PC, n)), stub[n]), body, [S(FAULT, 7)])]
    return [
        Branch(
            within(PC, 0xFF80, 0xFFFF - len(stub) + 1),
            [
                Branch(
                    E("=", mem(PC), 0x3E),
                    [tick(8), S(A, mem(E("+", PC, 1))), S(PC, E("+", PC, 2))],
                    [],
                ),
                Branch(E("<", PC, 0x10000 - len(stub)), body, [S(FAULT, 7)]),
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
                        # Address zero is an inert ROM write in this profile.
                        Branch(E("<>", WRITE, 0), write_bus(), []),
                    ],
                    hram(),
                )
            ],
        )
    ]
