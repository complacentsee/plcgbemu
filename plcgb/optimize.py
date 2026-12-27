"""Local simplification of the shared block IR. Never cache memory reads."""

from .ir import OPS, Branch, Call, CopyOam, Expr, Store


def fold(x, known):
    if not isinstance(x, Expr):
        return known.get(x, x)
    a = fold(x.left, known)
    if x.op in ("[]", "rom"):
        return Expr(x.op, a)
    b = fold(x.right, known)
    if isinstance(a, int) and isinstance(b, int):
        return OPS[x.op](a, b)
    if x.op in ("AND", "OR"):
        # BOOL predicates and DINT masks share Logix operators.
        if type(a) is bool:
            return b if a == (x.op == "AND") else a
        if type(b) is bool:
            return a if b == (x.op == "AND") else b
    if x.op == "+" and a == 0:
        return b
    if x.op in ("+", "-") and b == 0:
        return a
    return Expr(x.op, a, b)


def forget(known, tag):
    # A copied register denotes its old value after the source changes.
    known.pop(tag, None)
    for alias in [k for k, v in known.items() if v == tag]:
        del known[alias]


def forward(actions, known):
    out = []
    for action in actions:
        if isinstance(action, Store):
            dst, src = action.target, fold(action.source, known)
            if isinstance(dst, str):
                if dst == src:
                    continue
                forget(known, dst)
                if isinstance(src, (int, str)) and dst != "GbNH":
                    known[dst] = src
            else:
                dst = fold(dst, known)
            out.append(Store(dst, src))
        elif isinstance(action, Branch):
            test = fold(action.cond, known)
            if type(test) is bool:
                out.extend(forward(action.yes if test else action.no, known))
                continue
            left, right = known.copy(), known.copy()
            yes, no = forward(action.yes, left), forward(action.no, right)
            known.clear()
            known.update((k, v) for k, v in left.items() if right.get(k) == v)
            out.append(Branch(test, yes, no))
        elif isinstance(action, Call):
            for tag in action.outputs:
                forget(known, tag)
            out.append(action)
        else:
            assert isinstance(action, CopyOam)
            out.append(action)
            # DMA uses both scratch registers on the controller.
            forget(known, "GbAddr")
            forget(known, "GbTmp")
    return out


def reads(x):
    if isinstance(x, Expr):
        return reads(x.left) | reads(x.right)
    return {x} if isinstance(x, str) else set()


def prune(actions, dead, *, keep_nh=True):
    """Remove scalar stores overwritten on every path before their next use."""
    out = []
    for action in reversed(actions):
        if isinstance(action, Store):
            dst = action.target
            if isinstance(dst, str):
                if dst in dead and (not keep_nh or dst != "GbNH"):
                    continue
                dead.add(dst)
            else:
                dead.difference_update(reads(dst))
            dead.difference_update(reads(action.source))
        elif isinstance(action, Branch):
            left, right = dead.copy(), dead.copy()
            yes, no = (
                prune(action.yes, left, keep_nh=keep_nh),
                prune(action.no, right, keep_nh=keep_nh),
            )
            if not yes and not no:
                continue
            dead.clear()
            dead.update(left & right)
            dead.difference_update(reads(action.cond))
            action = Branch(action.cond, yes, no)
        elif isinstance(action, Call):
            dead.difference_update(action.inputs)
        else:
            assert isinstance(action, CopyOam)
            dead.difference_update(reads(action.page))
            if action.window:
                dead.discard("GbOffset")
        out.append(action)
    return out[::-1]


def simplify(actions):
    return prune(forward(actions, {}), set())
