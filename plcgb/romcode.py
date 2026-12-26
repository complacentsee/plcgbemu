"""Compile every possible unbanked ROM entry, including computed jump targets."""

from dataclasses import dataclass
from functools import partial

from . import decode as d
from . import runtime as rt
from .compiler import PC, A, extended, mask
from .ir import Branch, Expr, Store, mem
from .optimize import forward, prune


@dataclass
class Image:
    entries: list[int]
    plans: list[int]
    bodies: dict

    def tables(self):
        return {"GbEntry": self.entries, "GbPlan": self.plans}

    def step(self):
        """Execute a prelinked entry. Neither opcode nor operand comes from GbMem."""

        def select(entries):
            # Bound the length of linear CASE searches even for images
            # with many distinct CB bodies.
            if len(entries) <= 4:
                return rt.Case(rt.SEL, dict(entries))
            mid = len(entries) // 2
            return Branch(
                Expr("<", rt.SEL, entries[mid][0]),
                [select(entries[:mid])],
                [select(entries[mid:])],
            )

        # Two unsigned 15-bit indices per DINT. Mask before division since
        # Logix rounds to nearest. All stored values fit a positive DINT.
        def upper(tag):
            return Expr("/", mask(tag, 0x7FFF0000), 65536)

        index = Expr("/", mask(PC, 32766), 2)
        run = [
            Store(rt.WRITE, 0),
            Store(rt.SEL, Expr("table", index, "GbEntry")),
            Branch(
                Expr("=", mask(PC, 1), 0),
                [Store(rt.SEL, mask(rt.SEL, 32767))],
                [Store(rt.SEL, upper(rt.SEL))],
            ),
            Store(rt.WORD, Expr("table", rt.SEL, "GbPlan")),
            Store(rt.SEL, upper(rt.WORD)),
            Store(rt.WORD, mask(rt.WORD, 65535)),
            select(sorted(self.bodies.items())),
            Branch(Expr("<>", rt.WRITE, 0), rt.write_bus(), []),
        ]
        return [
            Branch(
                Expr("=", "GbHalted", 1),
                rt.interrupt(),
                [Branch(Expr("<", PC, 32768), run, rt.hram())],
            )
        ]


def resolve(rom, pc):
    """Return a code body key and its literal or resolved destination."""
    op = rom[pc]
    size = rt.SIZES.get(op)
    if not size or pc + size > len(rom):
        return None, 0
    arg = int.from_bytes(rom[pc + 1 : pc + size], "little")
    kind = None
    if op == 0xCB:
        return (op, arg), 0
    if op in d.JR:
        dest = (pc + size + (arg if arg < 128 else arg - 256)) & 65535
        if (
            op == 0x28
            and arg == 251
            and dest < 32764
            and rom[dest] == 0xF0
            and 128 <= rom[dest + 1] < 255
            and rom[dest + 2] == 0xA7
        ):
            kind = "wait"
        arg = dest
    elif op in (0xFA, 0xEA, 0xF0, 0xE0):
        address = arg if size == 3 else 0xFF00 + arg
        if op == 0xFA and address < len(rom):
            kind, arg = "literal", rom[address]
        elif rt.plain_ram(address):
            kind, arg = "ram", address
    return (op, kind), arg


def body(op, kind):
    """Share generated ST where only the program counter or literal differs."""
    size = rt.SIZES[op]
    if op == 0xCB:
        actions = extended(kind, partial(rt.access, offset=12))
    elif op in d.JR:
        # The destination is already absolute. Use JP's condition and charge
        # JR's own clocks, including its taken adjustment.
        actions = rt.control(0xC3 if op == 0x18 else 0xC2 + op - 0x20)
        if kind == "wait":
            actions[0].yes.extend(rt.parked())
    elif kind == "literal":
        actions = [Store(A, rt.WORD)]
    elif kind == "ram":
        if op in (0xFA, 0xF0):
            actions = [Store(A, mem(rt.WORD))]
        else:
            actions = [Store(mem(rt.WORD), A)]
    else:
        actions = rt.opcode(op, size)
    clocks = rt.clocks(op, kind if op == 0xCB else 0)
    code = [Store(PC, Expr("+", PC, size)), *actions, rt.tick(clocks)]
    return prune(forward(code, {rt.LO: rt.WORD}), {rt.ADDR, "GbTmp"}, keep_nh=False)


def compile_image(rom):
    rt.validate(rom)
    entries = [0] * (len(rom) // 2)
    bodies = {0: [Store(rt.FAULT, 1)]}
    ids = {None: 0}
    plans = {}
    for pc in range(len(rom)):
        key, operand = resolve(rom, pc)
        if key not in ids:
            ids[key] = len(ids)
            bodies[ids[key]] = body(*key)
        word = ids[key] * 65536 + operand
        index = plans.setdefault(word, len(plans))
        entries[pc // 2] |= index << (16 * (pc % 2))
    return Image(entries, list(plans), bodies)
