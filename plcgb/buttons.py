"""Common joypad order for model runs, controller traces and reference checks."""

NAMES = ("right", "left", "up", "down", "a", "b", "select", "start")
KEYS = {".": 0, **{name: 1 << i for i, name in enumerate("RLUDABST")}}


def masks(keys):
    if not isinstance(keys, str):
        return bytes(keys)
    try:
        return bytes(KEYS[key] for key in keys)
    except KeyError as exc:
        raise ValueError("expected RLUD, A, B, S (Select), T (Start) or . (released)") from exc


def add_inputs(parser, default=None):
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--keys",
        default=default,
        help="one per update: RLUD, A, B, S (Select), T (Start), . (released)",
    )
    group.add_argument(
        "--buttons",
        type=bytes.fromhex,
        help="hex joypad masks, one byte per update, including combinations",
    )


def inputs(args):
    return args.buttons if args.buttons is not None else masks(args.keys)
