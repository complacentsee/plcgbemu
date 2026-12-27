"""Lower the fixed M-cycle IR to Python once for long diagnostic runs.

ROM tables are read through the state. Optional specialized blocks are
generated from decoded byte values and the same built-in IR operations.
"""

from functools import lru_cache, partial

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


def statements(actions, pad, *, count=False, case_key=None, label_keys=()):
    nested = partial(statements, count=count, case_key=case_key, label_keys=label_keys)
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
            yield from nested(action.yes, pad + " ")
            if action.no:
                yield pad + "else:"
                yield from nested(action.no, pad + " ")
        elif isinstance(action, Exit):
            yield pad + "break"
        elif isinstance(action, While):
            yield f"{pad}while {expression(action.cond)}:"
            yield from nested(action.body, pad + " ")
        elif isinstance(action, runtime.Case):
            if case_key is not None and action.key == case_key:
                yield pad + "observe(s)"
            yield f"{pad}match {expression(action.key)}:"
            label_index = label_keys.index(action.key) if action.key in label_keys else None
            for position, (key, arm) in enumerate(action.arms.items(), 1):
                yield f"{pad} case {key!r}:"
                if label_index is not None:
                    yield f"{pad}  s['_case_labels'][{label_index}] += {position}"
                yield from nested(arm, pad + "  ")
            yield f"{pad} case _: s['GbFault'] = 1"
        else:
            raise TypeError(type(action))


@lru_cache(maxsize=8)
def compile_step(rom_aot, skip_idle=False, banked=False, blocks=()):
    return compile_actions(cycle.step(rom_aot, skip_idle, banked, blocks))


def compile_actions(actions, *, count=False, case_probe=None, label_keys=()):
    """Compile a step with optional offline work accounting.

    A (selector expression, callback) probe observes the model state
    immediately before that CASE executes, including inside loops.
    For each selector in label_keys, accumulate the one-based position
    of the chosen arm in the corresponding slot of state["_case_labels"].
    """
    key, observe = case_probe or (None, None)
    source = ["def run(s):", " m = s['GbMem']"]
    if count:
        source.append(" n = 0")
    source.extend(statements(actions, " ", count=count, case_key=key, label_keys=label_keys))
    if count:
        source.append(" s['_ir_count'] += n")
    namespace = {"__builtins__": {}, "observe": observe}
    exec("\n".join(source), namespace)  # noqa: S102 - built-in IR, operands emitted as integer literals
    return namespace["run"]
