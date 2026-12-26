"""Lower the fixed M-cycle IR to Python once for long diagnostic runs.

Only the two built-in instruction dispatchers are compiled. ROM bytes and
cartridge-specific tables are always data read through the state argument.
"""

from functools import lru_cache

from . import cycle, runtime
from .ir import Branch, Store, While

OPERATORS = {
    "+": "+",
    "-": "-",
    "*": "*",
    "/": "//",
    "AND": "&",
    "OR": "|",
    "XOR": "^",
    "=": "==",
    "<>": "!=",
    "<": "<",
    ">": ">",
}


def expression(x):
    if isinstance(x, int):
        return repr(x)
    if isinstance(x, str):
        return f"s[{x!r}]"
    left = expression(x.left)
    if x.op == "[]":
        return f"m[{left}]"
    if x.op == "table":
        return f"s[{x.right!r}][{left}]"
    return f"({left} {OPERATORS[x.op]} {expression(x.right)})"


def statements(actions, pad):
    if not actions:
        yield pad + "pass"
    for action in actions:
        if isinstance(action, Store):
            yield f"{pad}{expression(action.target)} = {expression(action.source)}"
        elif isinstance(action, Branch):
            yield f"{pad}if {expression(action.cond)}:"
            yield from statements(action.yes, pad + " ")
            if action.no:
                yield pad + "else:"
                yield from statements(action.no, pad + " ")
        elif isinstance(action, While):
            yield f"{pad}while {expression(action.cond)}:"
            yield from statements(action.body, pad + " ")
        elif isinstance(action, runtime.Case):
            yield f"{pad}match {expression(action.key)}:"
            for key, arm in action.arms.items():
                yield f"{pad} case {key!r}:"
                yield from statements(arm, pad + "  ")
            yield f"{pad} case _: s['GbFault'] = 1"
        else:
            raise TypeError(type(action))


@lru_cache(maxsize=8)
def compile_step(rom_aot, skip_idle=False, banked=False):
    source = [
        "def run(s):",
        " m = s['GbMem']",
        *statements(cycle.step(rom_aot, skip_idle, banked), " "),
    ]
    namespace = {"__builtins__": {}}
    exec("\n".join(source), namespace)  # noqa: S102 - fixed IR only, never ROM input
    return namespace["run"]
