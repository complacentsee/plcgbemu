"""Lower the fixed M-cycle IR to Python once for long diagnostic runs.

ROM tables are read through the state. Optional specialized blocks are
generated from decoded byte values and the same built-in IR operations.
"""

from functools import lru_cache

from . import cycle, runtime
from .ir import Branch, Exit, Store, While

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


def statements(actions, pad, *, count=False):
    if not actions:
        yield pad + "pass"
    for action in actions:
        # Count each visited IR node once. A loop counts once at entry
        # and its body counts on each iteration. CASE labels are free.
        if count:
            yield pad + "n += 1"
        if isinstance(action, Store):
            yield f"{pad}{expression(action.target)} = {expression(action.source)}"
        elif isinstance(action, Branch):
            yield f"{pad}if {expression(action.cond)}:"
            yield from statements(action.yes, pad + " ", count=count)
            if action.no:
                yield pad + "else:"
                yield from statements(action.no, pad + " ", count=count)
        elif isinstance(action, Exit):
            yield pad + "break"
        elif isinstance(action, While):
            yield f"{pad}while {expression(action.cond)}:"
            yield from statements(action.body, pad + " ", count=count)
        elif isinstance(action, runtime.Case):
            yield f"{pad}match {expression(action.key)}:"
            for key, arm in action.arms.items():
                yield f"{pad} case {key!r}:"
                yield from statements(arm, pad + "  ", count=count)
            yield f"{pad} case _: s['GbFault'] = 1"
        else:
            raise TypeError(type(action))


@lru_cache(maxsize=8)
def compile_step(rom_aot, skip_idle=False, banked=False, blocks=()):
    return compile_actions(cycle.step(rom_aot, skip_idle, banked, blocks))


def compile_actions(actions, *, count=False):
    """Build the model's step function with optional offline work accounting."""
    source = ["def run(s):", " m = s['GbMem']"]
    if count:
        source.append(" n = 0")
    source.extend(statements(actions, " ", count=count))
    if count:
        source.append(" s['_ir_count'] += n")
    namespace = {"__builtins__": {}}
    exec("\n".join(source), namespace)  # noqa: S102 - built-in IR, operands emitted as integer literals
    return namespace["run"]
