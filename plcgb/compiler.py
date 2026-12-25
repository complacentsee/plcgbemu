"""Translate reachable instructions into DINT operations on the controller."""

from . import decode as d
from .ir import Branch, mem
from .ir import Expr as E
from .ir import Store as S

REGS = ("GbB", "GbC", "GbD", "GbE", "GbH", "GbL", None, "GbA")
SCALARS = [s for s in REGS if s] + [
    "GbSP",
    "GbPC",
    "GbNZ",
    "GbCarry",
    "GbTmp",
    "GbAddr",
    "GbKeys",
    "GbFault",
    "GbYield",
]
A, TMP, NZ, CY, PC, SP = "GbA", "GbTmp", "GbNZ", "GbCarry", "GbPC", "GbSP"
# No instruction in this subset can inspect the H and N bits of F.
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


def bus(address, source=None, dest=A):
    """Memory reads and writes. Indirect accesses may only touch ordinary memory."""
    load = source is None
    if isinstance(address, int):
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
            or address in (0xFF40, 0xFF42, 0xFF43, 0xFF47, 0xFF48, 0xFF49)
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
    return [S(addr, address), Branch(allowed, [store], [S("GbFault", 2)])]


def transfer(ins):
    op, arg, end = ins.op, ins.arg, ins.end
    if op in (d.ENTER_BLANK, d.LEAVE_BLANK):
        leave = int(op == d.LEAVE_BLANK)
        # Model the successful final comparison, including A and both live flags.
        return [
            Branch(E("=", mask(mem(0xFF40), 128), 0), [S("GbFault", 3)], []),
            S(A, 0 if leave else 144),
            S(NZ, leave),
            S(CY, leave),
            S("GbYield", leave),
            S(PC, end),
        ]
    if op == d.CALL:
        return [
            Branch(
                E("<", SP, 0xFF82),
                [S("GbFault", 4)],
                [
                    S(SP, E("-", SP, 2)),
                    S(mem(SP), end & 255),
                    S(mem(E("+", SP, 1)), end >> 8),
                    S(PC, arg),
                ],
            )
        ]
    if op in d.RET:
        taken = [
            Branch(
                E(">", SP, 0xFFFC),
                [S("GbFault", 4)],
                [S(PC, E("+", mem(SP), E("*", mem(E("+", SP, 1)), 256))), S(SP, E("+", SP, 2))],
            )
        ]
    else:
        taken = [S(PC, arg)]
    if op in (0xC9, 0xC3, 0x18):
        return taken
    cc = (op >> 3) & 3
    test = [E("<>", NZ, 0), E("=", NZ, 0), E("=", CY, 0), E("<>", CY, 0)][cc]
    return [Branch(test, taken, [S(PC, end)])]


def lower(ins):
    op, arg = ins.op, ins.arg
    if op in d.ENDS:
        return transfer(ins)
    if op == 0:
        return []
    if op in (0x01, 0x11, 0x21):
        return set_pair(("BC", "DE", "HL")[op >> 4], arg)
    if op in (0x0B, 0x13, 0x23, 0x2B):
        name = {0x0B: "BC", 0x13: "DE"}.get(op, "HL")
        return set_pair(name, E("-" if op & 8 else "+", pair(name), 1))
    if op in (0x09, 0x29):
        return set_pair("HL", E("+", pair("HL"), pair("HL" if op == 0x29 else "BC"))) + [
            bit(CY, E(">", TMP, 65535))
        ]
    if op == 0x22:
        return bus(pair("HL"), A) + set_pair("HL", E("+", pair("HL"), 1))
    if op == 0x1A:
        return bus(pair("DE"))
    if op in (0xEA, 0xE0, 0xFA, 0xF0):
        return bus(arg, A if op in (0xEA, 0xE0) else None)
    if 0x40 <= op <= 0x7F or (op < 0x40 and op & 7 == 6):
        dest = REGS[(op >> 3) & 7]
        src = arg if op < 0x40 else REGS[op & 7]
        if dest is None:
            return bus(pair("HL"), src)
        if src is None:
            return bus(pair("HL"), dest=dest)
        return [S(dest, src)]
    if op < 0x40 and op & 7 in (4, 5):
        reg = REGS[(op >> 3) & 7]
        dest = reg or TMP
        code = [] if reg else bus(pair("HL"), dest=TMP)
        code.extend([S(dest, mask(E("-" if op & 1 else "+", dest, 1))), S(NZ, dest)])
        if not reg:
            code.extend(bus(pair("HL"), TMP))
        return code
    if op in d.ALU_REG or op in d.ALU_IMM:
        rhs = REGS[op & 7] if op in d.ALU_REG else arg
        if rhs is None:
            return bus(pair("HL"), dest=TMP) + alu((op >> 3) & 7, TMP)
        return alu((op >> 3) & 7, rhs)
    if op == 0xCB3F:
        return [S(CY, mask(A, 1)), S(A, E("/", mask(A, 254), 2)), S(NZ, A)]
    if op == 0xCB37:
        result = E("+", E("*", mask(A, 15), 16), E("/", mask(A, 240), 16))
        return [S(A, result), S(NZ, A), S(CY, 0)]
    raise d.Unsupported(f"unimplemented opcode ${op:02X}")


def alu(operation, rhs):
    """Lower ADD, ADC, SUB, SBC, AND, XOR, OR and CP for any byte source."""
    if operation in (1, 3):
        rhs = E("+", rhs, CY)
    if operation in (0, 1):
        return [S(TMP, E("+", A, rhs)), bit(CY, E(">", TMP, 255)), S(A, mask(TMP)), S(NZ, A)]
    if operation in (2, 3, 7):
        code = [S(NZ, E("-", A, rhs)), bit(CY, E("<", NZ, 0))]
        if operation != 7:
            code.append(S(A, mask(NZ)))
        if operation == 3:
            # SBC can produce -256, which sets both the borrow and zero flags.
            code.append(S(NZ, A))
        return code
    result = 0 if operation == 5 and rhs == A else E(("AND", "XOR", "OR")[operation - 4], A, rhs)
    return [S(A, result), S(NZ, A), S(CY, 0)]


def compile_rom(rom):
    code = {}
    for pc, block in d.discover(rom).items():
        actions = []
        for ins in block:
            try:
                actions.extend(lower(ins))
            except d.Unsupported as error:
                raise d.Unsupported(f"at ${ins.pc:04X}: {error}") from error
        if block[-1].op not in d.ENDS:
            actions.append(S(PC, block[-1].end))
        code[pc] = actions
    return code
