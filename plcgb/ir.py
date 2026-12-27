"""Small shared IR. The model evaluates it and the Logix backend prints it."""

import operator
from dataclasses import dataclass

OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.floordiv,
    "AND": operator.and_,
    "OR": operator.or_,
    "XOR": operator.xor,
    "=": operator.eq,
    "<>": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
}


@dataclass(frozen=True)
class Expr:
    op: str
    left: object
    right: object = None

    def __str__(self):
        if self.op == "table":
            return f"{self.right}[{self.left}]"
        if self.op == "rom":
            return f"GbRom[{self.left}]"
        if self.op == "[]":
            return f"GbMem[{self.left}]"
        return f"({self.left} {self.op} {self.right})"


def mem(index):
    return Expr("[]", index)


def value(x, state):
    if isinstance(x, int):
        return x
    if isinstance(x, str):
        return state[x]
    a = value(x.left, state)
    if x.op == "table":
        return state[x.right][a]
    if x.op == "rom":
        return state["GbRom"][a]
    if x.op == "[]":
        return state["GbMem"][a]
    return OPS[x.op](a, value(x.right, state))


@dataclass
class Store:
    target: object
    source: object

    def run(self, state):
        n = value(self.source, state)
        if isinstance(self.target, str):
            state[self.target] = n
        else:
            name = self.target.right if self.target.op == "table" else "GbMem"
            state[name][value(self.target.left, state)] = n

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}{self.target} := {self.source};"
        if after_write and isinstance(self.target, Expr) and self.target.op == "[]":
            yield from after_write(pad, self.target.left)


@dataclass
class Branch:
    cond: Expr
    yes: list
    no: list

    def run(self, state):
        for action in self.yes if value(self.cond, state) else self.no:
            action.run(state)

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}IF {self.cond} THEN"
        for action in self.yes:
            yield from action.st(pad + "    ", after_write, bulk_dma=bulk_dma)
        if self.no:
            yield pad + "ELSE"
            for action in self.no:
                yield from action.st(pad + "    ", after_write, bulk_dma=bulk_dma)
        yield pad + "END_IF;"


@dataclass(frozen=True)
class Call:
    """An ST routine sharing the caller's tags, with scalar effects for the optimizer."""

    name: str
    body: tuple
    inputs: frozenset
    outputs: frozenset

    def run(self, state):
        for action in self.body:
            action.run(state)

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}JSR({self.name},0);"


class _LoopExit(Exception):
    pass


class Exit:
    """Leave the innermost WHILE, with the same semantics as Logix EXIT."""

    def run(self, state):
        raise _LoopExit

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield pad + "EXIT;"


@dataclass
class While:
    cond: Expr
    body: list

    def run(self, state):
        try:
            while value(self.cond, state):
                for action in self.body:
                    action.run(state)
        except _LoopExit:
            pass

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}WHILE {self.cond} DO"
        for action in self.body:
            yield from action.st(pad + "    ", after_write, bulk_dma=bulk_dma)
        yield pad + "END_WHILE;"


@dataclass
class CopyOam:
    """One bounded transfer. GbAddr and GbTmp are instruction-local scratch."""

    page: object
    window: bool = False

    def run(self, state):
        start = value(self.page, state) * 256
        ram = state["GbMem"]
        source = ram
        if self.window:
            start += state["GbOffset"]
            source = state["GbRom"]
        ram[0xFE00:0xFEA0] = source[start : start + 160]

    def st(self, pad, after_write=None, *, bulk_dma=False):
        yield f"{pad}GbAddr := {self.page} * 256;"
        source = mem("GbAddr")
        if self.window:
            source = Expr("rom", Expr("+", "GbAddr", "GbOffset"))
        if bulk_dma:
            yield f"{pad}COP({source},GbMem[65024],160);"
            return
        yield f"{pad}GbTmp := 65024;"
        yield f"{pad}WHILE GbTmp < 65184 DO"
        yield f"{pad}    IF GbMem[GbTmp] <> {source} THEN"
        yield from Store(mem("GbTmp"), source).st(pad + "        ", after_write)
        yield f"{pad}    END_IF;"
        yield f"{pad}    GbAddr := GbAddr + 1;"
        yield f"{pad}    GbTmp := GbTmp + 1;"
        yield f"{pad}END_WHILE;"
