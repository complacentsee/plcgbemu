"""Translate reachable instructions into DINT operations on the controller."""

from . import decode as d
from . import timer
from .ir import Branch, CopyOam, mem
from .ir import Expr as E
from .ir import Store as S
from .optimize import simplify

REGS = ("GbB", "GbC", "GbD", "GbE", "GbH", "GbL", None, "GbA")
SCALARS = [s for s in REGS if s] + [
    "GbSP",
    "GbPC",
    "GbNZ",
    "GbNH",
    "GbCarry",
    "GbTmp",
    "GbAddr",
    "GbKeys",
    "GbFault",
    "GbYield",
    "GbIME",
    "GbHalted",
]
A, TMP, NZ, CY, PC, SP = "GbA", "GbTmp", "GbNZ", "GbCarry", "GbPC", "GbSP"
# N and H retain their packed bit positions. Only DAA and PUSH AF consume them.
NH = "GbNH"
# NZ holds a result that is zero exactly when the Z flag is set.


def mask(x, bits=255):
    return E("AND", x, bits)


def high(x):
    # Clear the low byte before division, including on Logix targets that round.
    return E("/", mask(x, 65280), 256)


def pair(name):
    return E("+", E("*", "Gb" + name[0], 256), "Gb" + name[1])


def set_pair(name, val):
    if isinstance(val, int):
        return [S("Gb" + name[0], val >> 8), S("Gb" + name[1], val & 255)]
    return [S(TMP, val), S("Gb" + name[0], high(TMP)), S("Gb" + name[1], mask(TMP))]


def bit(tag, test):
    return Branch(test, [S(tag, 1)], [S(tag, 0)])


def half(test, subtract=False):
    base = 64 if subtract else 0
    return Branch(test, [S(NH, base + 32)], [S(NH, base)])


def decimal_adjust():
    # Select both corrections from the original A. Subtraction preserves carry.
    add = [
        bit(CY, E("OR", E(">", A, 0x99), E("<>", CY, 0))),
        Branch(E("OR", E(">", mask(A, 15), 9), E("<>", mask(NH, 32), 0)), [S(A, E("+", A, 6))], []),
        S(A, mask(E("+", A, E("*", CY, 96)))),
    ]
    sub = [
        Branch(E("<>", mask(NH, 32), 0), [S(A, E("-", A, 6))], []),
        S(A, mask(E("-", A, E("*", CY, 96)))),
    ]
    return [Branch(E("=", mask(NH, 64), 0), add, sub), S(NZ, A), S(NH, mask(NH, 64))]


def select_bank(source):
    # This profile accepts the four explicit low bank values only.
    # A write in the switchable window could replace the next opcode.
    ok = E("AND", E("<", PC, d.BANK), E("<", source, 4))
    return Branch(
        ok,
        [
            S("GbOffset", 0),
            Branch(E(">", source, 1), [S("GbOffset", E("*", E("-", source, 1), d.BANK))], []),
        ],
        [S("GbFault", 8)],
    )


def read_window(addr, dest):
    return S(dest, E("rom", E("+", addr, "GbOffset")))


def bus(address, source=None, dest=A, *, banked=False, timed=False):
    """Memory reads and writes. Indirect I/O is limited to bank selection."""
    load = source is None
    if isinstance(address, int):
        if banked and load and d.BANK <= address < 2 * d.BANK:
            return [read_window(address, dest)]
        if banked and not load and 0x2000 <= address < d.BANK:
            return [select_bank(source)]
        if 0xE000 <= address < 0xFE00:
            address -= 0x2000
        if timed and not load and 0xFF04 <= address <= 0xFF07:
            return timer.write(address, source)
        if timed and address == 0xFF0F and not load:
            return [
                Branch(
                    E("=", source, 0), [S(mem(address), 0), S(timer.PENDING, 0)], [S("GbFault", 6)]
                )
            ]
        if timed and address == 0xFFFF and not load:
            ok = E("OR", E("<", source, 2), E("=", source, 5))
            return [Branch(ok, [S(mem(address), source)], [S("GbFault", 6)])]
        if address in (0xFFFF, 0xFF0F):
            if load:
                if address == 0xFF0F:
                    raise d.Unsupported("interrupt flag polling needs cycle timing")
                return [S(dest, mem(address))]
            # Accept VBlank enable and explicit IF clears only.
            limit = 2 if address == 0xFFFF else 1
            return [Branch(E("<", source, limit), [S(mem(address), source)], [S("GbFault", 6)])]
        if address == 0xFF46 and not load:
            valid = E(
                "OR", E("<", source, 0xA0), E("AND", E(">", source, 0xBF), E("<", source, 0xE0))
            )
            copy = CopyOam(source)
            if banked:
                window = E("AND", E(">", source, 0x3F), E("<", source, 0x80))
                copy = Branch(window, [CopyOam(source, True)], [copy])
            return [Branch(valid, [S(mem(address), source), copy], [S("GbFault", 7)])]
        if address == 0xFF00:
            # Active-low joypad rows. Low nibble is the direction pad.
            select = mem(address)
            if not load:
                return [S(select, mask(source, 48))]
            return [
                S(dest, E("OR", select, 207)),
                Branch(
                    E("=", mask(select, 16), 0), [S(dest, E("XOR", dest, mask("GbKeys", 15)))], []
                ),
                Branch(
                    E("=", mask(select, 32), 0),
                    [S(dest, E("AND", dest, E("XOR", 255, E("/", mask("GbKeys", 240), 16))))],
                    [],
                ),
            ]
        if not (
            (0 if load else 0x8000) <= address < 0xA000
            or 0xC000 <= address < 0xE000
            or 0xFE00 <= address < 0xFEA0
            or 0xFF80 <= address < 0xFFFF
            or address in (0xFF40, 0xFF42, 0xFF43, 0xFF47, 0xFF48, 0xFF49, 0xFF4A, 0xFF4B)
        ):
            raise d.Unsupported(f"unsupported {'read' if load else 'write'} at ${address:04X}")
        return [S(dest, mem(address)) if load else S(mem(address), source)]

    addr = "GbAddr"

    def within(lo, hi):
        return E("AND", E(">", addr, lo - 1), E("<", addr, hi))

    allowed = E(
        "OR",
        E("OR", within(0 if load else 0x8000, 0xA000), within(0xC000, 0xE000)),
        E("OR", within(0xFE00, 0xFEA0), within(0xFF80, 0xFFFF)),
    )
    store = S(dest, mem(addr)) if load else S(mem(addr), source)
    guarded = Branch(allowed, [store], [S("GbFault", 2)])
    if banked:
        if load:
            guarded = Branch(within(d.BANK, 2 * d.BANK), [read_window(addr, dest)], [guarded])
        else:
            guarded = Branch(within(0x2000, d.BANK), [select_bank(source)], [guarded])
    return [
        S(addr, address),
        Branch(within(0xE000, 0xFE00), [S(addr, E("-", addr, 0x2000))], []),
        guarded,
    ]


PAIRS = ("BC", "DE", "HL")


def push(low, high_byte, after):
    return [
        Branch(
            E("<", SP, 0xFF82),
            [S("GbFault", 4)],
            [S(SP, E("-", SP, 2)), S(mem(SP), low), S(mem(E("+", SP, 1)), high_byte), *after],
        )
    ]


def pop(actions):
    return [Branch(E(">", SP, 0xFFFC), [S("GbFault", 4)], [*actions, S(SP, E("+", SP, 2))])]


def halt(ins, timed):
    end = ins.end
    # Interrupts occur only while parked.
    # No event can arrive during the instruction after EI.
    ready = E("AND", E("=", "GbIME", 1), E("=", mem(0xFFFF), 1))
    sleep = [S("GbHalted", 1), S("GbYield", 1), S(PC, ins.pc)]
    if timed:
        ready = E("AND", E("=", "GbIME", 1), E("=", mem(0xFFFF), 5))
        sleep = [S("GbHalted", 1), bit("GbYield", E("=", timer.REMAIN, 0)), S(PC, ins.pc)]
    vector = timer.advance() if timed else [S(PC, d.VBLANK)]
    wake = push(end & 255, end >> 8, [S("GbHalted", 0), S("GbIME", 0), S(mem(0xFF0F), 0), *vector])
    return [
        Branch(
            E("=", mask(mem(0xFF40), 128), 0),
            [S("GbFault", 3)],
            [Branch(ready, [Branch(E("=", "GbHalted", 0), sleep, wake)], [S("GbFault", 6)])],
        )
    ]


def dma_return(arg, end, access):
    # Check the installed code after PUSH in case the stack overlaps it.
    def matches(start, stop):
        if stop == start + 1:
            return E("=", mem(arg + start), d.DMA_STUB[start])
        mid = (start + stop) // 2
        return E("AND", matches(start, mid), matches(mid, stop))

    finish = [*access(0xFF46, A), S(A, 0), S(NZ, 0), S(NH, 64), S(SP, E("+", SP, 2)), S(PC, end)]
    return [Branch(matches(0, len(d.DMA_STUB)), finish, [S("GbFault", 7)])]


def transfer(ins, access, timed):
    op, arg, end = ins.op, ins.arg, ins.end
    if op in (d.ENTER_BLANK, d.LEAVE_BLANK):
        leave = int(op == d.LEAVE_BLANK)
        # Model the successful final comparison, including A and all four flags.
        return [
            Branch(E("=", mask(mem(0xFF40), 128), 0), [S("GbFault", 3)], []),
            S(A, 0 if leave else 144),
            S(NZ, leave),
            S(CY, leave),
            S(NH, 64),
            S("GbYield", leave),
            S(PC, end),
        ]
    if op == d.HALT:
        return halt(ins, timed)
    if op in d.CALLS | d.RST:
        after = dma_return(arg, end, access) if ins.dma_call else [S(PC, arg)]
        taken = push(end & 255, end >> 8, after)
    elif op in d.RET:
        resume = S(PC, E("+", mem(SP), E("*", mem(E("+", SP, 1)), 256)))
        taken = pop([S("GbIME", 1), resume] if op == d.RETI else [resume])
    else:
        taken = [S(PC, arg)]
    if op in d.RST or op in (d.RETI, 0xC9, 0xC3, 0x18, d.CALL):
        return taken
    cc = (op >> 3) & 3
    test = [E("<>", NZ, 0), E("=", NZ, 0), E("=", CY, 0), E("<>", CY, 0)][cc]
    return [Branch(test, taken, [S(PC, end)])]


def lower(ins, access=bus, timed=False, *, push_pair=push, pop_pair=pop):
    op, arg = ins.op, ins.arg
    if op in d.ENDS:
        return transfer(ins, access, timed)
    if op in (0xF3, 0xFB):
        return [S("GbIME", int(op == 0xFB))]
    if op == 0:
        return []
    if op == 0x31:
        if not 0xFF80 <= arg <= 0xFFFE:
            raise d.Unsupported(f"stack outside high RAM: ${arg:04X}")
        return [S(SP, arg)]
    if op == 0xF5:
        flags = E("+", E("+", TMP, NH), E("*", CY, 16))
        return [Branch(E("=", NZ, 0), [S(TMP, 128)], [S(TMP, 0)]), *push_pair(flags, A, [])]
    if op == 0xF1:
        return pop_pair(
            [
                S(A, mem(E("+", SP, 1))),
                S(NH, mask(mem(SP), 96)),
                bit(NZ, E("=", mask(mem(SP), 128), 0)),
                S(CY, E("/", mask(mem(SP), 16), 16)),
            ]
        )
    if op == 0x27:
        return decimal_adjust()
    if op in d.PUSH | d.POP:
        hi, lo = PAIRS[(op >> 4) & 3]
        if op in d.PUSH:
            return push_pair("Gb" + lo, "Gb" + hi, [])
        return pop_pair([S("Gb" + lo, mem(SP)), S("Gb" + hi, mem(E("+", SP, 1)))])
    if op in (0x01, 0x11, 0x21):
        return set_pair(PAIRS[op >> 4], arg)
    if op in d.PAIR_STEP:
        name = PAIRS[op >> 4]
        return set_pair(name, E("-" if op & 8 else "+", pair(name), 1))
    if op in (0x09, 0x19, 0x29, 0x39):
        rhs = SP if op == 0x39 else pair(PAIRS[op >> 4])
        low = E("+", mask(pair("HL"), 4095), mask(rhs, 4095))
        return (
            [half(E(">", low, 4095))]
            + set_pair("HL", E("+", pair("HL"), rhs))
            + [bit(CY, E(">", TMP, 65535))]
        )
    if op in d.PAIR_INDIRECT:
        addr = pair(PAIRS[min(2, op >> 4)])
        code = access(addr, None if op & 8 else A)
        if op & 0x20:
            code.extend(set_pair("HL", E("-" if op & 0x10 else "+", addr, 1)))
        return code
    if op == 0x2F:
        return [S(NH, 96), S(A, E("XOR", A, 255))]
    if op in (0x37, 0x3F):
        return [S(NH, 0), S(CY, 1 if op == 0x37 else E("XOR", CY, 1))]
    if op in d.ROTATE_A:
        return [S(NH, 0)] + shift(op >> 3, A) + [S(NZ, 1)]
    if op in (0xEA, 0xE0, 0xFA, 0xF0):
        return access(arg, A if op in (0xEA, 0xE0) else None)
    if 0x40 <= op <= 0x7F or (op < 0x40 and op & 7 == 6):
        dest = REGS[(op >> 3) & 7]
        src = arg if op < 0x40 else REGS[op & 7]
        if dest is None:
            return access(pair("HL"), src)
        if src is None:
            return access(pair("HL"), dest=dest)
        return [S(dest, src)]
    if op < 0x40 and op & 7 in (4, 5):
        reg = REGS[(op >> 3) & 7]
        dest = reg or TMP
        code = [] if reg else access(pair("HL"), dest=TMP)
        code.append(half(E("=", mask(dest, 15), 0 if op & 1 else 15), op & 1))
        code.extend([S(dest, mask(E("-" if op & 1 else "+", dest, 1))), S(NZ, dest)])
        if not reg:
            code.extend(access(pair("HL"), TMP))
        return code
    if op in d.ALU_REG or op in d.ALU_IMM:
        rhs = REGS[op & 7] if op in d.ALU_REG else arg
        if rhs is None:
            return access(pair("HL"), dest=TMP) + alu((op >> 3) & 7, TMP)
        return alu((op >> 3) & 7, rhs)
    if op >> 8 == 0xCB:
        return extended(op & 255, access)
    raise d.Unsupported(f"unimplemented opcode ${op:02X}")


def extended(code, access):
    """Decode the four CB groups for B..A and guarded memory at HL."""
    group, index = code >> 6, (code >> 3) & 7
    reg = REGS[code & 7]
    dst = reg or TMP
    actions = [] if reg else access(pair("HL"), dest=TMP)
    if group == 1:  # BIT is read-only, even on [HL] in ROM.
        return actions + [S(NH, 32), S(NZ, mask(dst, 1 << index))]
    if group == 2:
        actions.append(S(dst, mask(dst, 255 ^ (1 << index))))
    elif group == 3:
        actions.append(S(dst, E("OR", dst, 1 << index)))
    else:
        actions.append(S(NH, 0))
        actions.extend(shift(index, dst))
    if reg is None:
        actions.extend(access(pair("HL"), TMP))
    return actions


def shift(index, dst):
    """All divisions are exact, including on controllers with rounding."""
    if index == 6:  # SWAP
        result = E("+", E("*", mask(dst, 15), 16), E("/", mask(dst, 240), 16))
        return [S(dst, result), S(NZ, dst), S(CY, 0)]
    if index == 7:  # SRL
        return [S(CY, mask(dst, 1)), S(dst, E("/", mask(dst, 254), 2)), S(NZ, dst)]
    # Store the result before overwriting the incoming carry. The original
    # register is still available for computing the outgoing bit.
    if index in (0, 2, 4):  # RLC, RL, SLA
        carry = E("/", mask(dst, 128), 128)
        incoming = {0: carry, 2: CY, 4: 0}[index]
        result = E("+", mask(E("*", dst, 2)), incoming)
    else:  # RRC, RR, SRA
        carry = mask(dst, 1)
        incoming = {1: E("*", carry, 128), 3: E("*", CY, 128), 5: mask(dst, 128)}[index]
        result = E("+", E("/", mask(dst, 254), 2), incoming)
    return [S(NZ, result), S(CY, carry), S(dst, NZ)]


def alu(operation, rhs):
    """Lower ADD, ADC, SUB, SBC, AND, XOR, OR and CP for any byte source."""
    lo = mask(rhs, 15)
    if operation in (1, 3):
        lo = E("+", lo, CY)
        rhs = E("+", rhs, CY)
    if operation in (0, 1):
        return [
            half(E(">", E("+", mask(A, 15), lo), 15)),
            S(TMP, E("+", A, rhs)),
            bit(CY, E(">", TMP, 255)),
            S(A, mask(TMP)),
            S(NZ, A),
        ]
    if operation in (2, 3, 7):
        code = [half(E("<", mask(A, 15), lo), True), S(NZ, E("-", A, rhs)), bit(CY, E("<", NZ, 0))]
        if operation != 7:
            code.append(S(A, mask(NZ)))
        if operation == 3:
            # SBC can produce -256, which sets both the borrow and zero flags.
            code.append(S(NZ, A))
        return code
    result = 0 if operation == 5 and rhs == A else E(("AND", "XOR", "OR")[operation - 4], A, rhs)
    return [S(NH, 32 if operation == 4 else 0), S(A, result), S(NZ, A), S(CY, 0)]


def flag_write(action):
    if isinstance(action, S):
        return action.target == NH
    return (
        isinstance(action, Branch)
        and len(action.yes) == len(action.no) == 1
        and flag_write(action.yes[0])
        and flag_write(action.no[0])
    )


def lower_comparisons(block, keep_nh):
    # All taken RET Z paths set identical flags. A miss must leave the
    # exact subtraction from the last comparison, including half-borrow.
    checks = [E("=", A, ins.arg) for ins in block[:-2:2]]
    match = checks[0]
    for test in checks[1:]:
        match = E("OR", match, test)
    hit = [S(NZ, 0), S(CY, 0)]
    miss = lower(block[-2])
    if keep_nh:
        hit.append(S(NH, 64))
    else:
        miss = [a for a in miss if not flag_write(a)]
    return [Branch(match, hit, miss), *lower(block[-1])]


def compile_rom(rom, *, eager_flags=False, combine=True, optimize=True):
    code = {}
    blocks = d.discover(rom, combine=combine)
    timed = d.TIMER in blocks

    def access(address, source=None, dest=A):
        return bus(address, source, dest, banked=len(rom) == 65536, timed=timed)

    observable = any(i.op in (0x27, 0xF5) for b in blocks.values() for i in b)
    for pc, block in blocks.items():
        if len(block) > 2 and d.compare_returns(block):
            code[pc] = lower_comparisons(block, observable or eager_flags)
            continue
        actions = []
        # Treat every block exit as live when a consumer exists, including RET,
        # indirect continuations and HALT. Kill only unconditional local writes.
        needed = observable
        for ins in reversed(block):
            try:
                lowered = lower(ins, access, timed)
                if not eager_flags and any(map(flag_write, lowered)):
                    if not needed:
                        lowered = [a for a in lowered if not flag_write(a)]
                    needed = False
                if ins.op in (0x27, 0xF5):
                    needed = True
                actions[:0] = lowered
            except d.Unsupported as error:
                raise d.Unsupported(f"at ${ins.pc:04X}: {error}") from error
        if block[-1].op not in d.ENDS:
            actions.append(S(PC, block[-1].end))
        code[pc] = simplify(actions) if optimize else actions
    return code
