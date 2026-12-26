"""Replay pinned, locally supplied homebrew cartridges against two PLC models and PyBoy."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

from plcgb.buttons import NAMES, masks
from plcgb.compiler import SCALARS
from plcgb.display import pixels
from plcgb.model import Machine
from plcgb.target import Schedule, load

ROOT = Path(__file__).resolve().parents[1]
FRAMES = 600
WARMUP = 3
BUGS_START_FRAMES = 28
REGIONS = (
    (0x8000, 0xA000),
    (0xC000, 0xE000),
    (0xFE00, 0xFEA0),
    (0xFF40, 0xFF41),
    (0xFF42, 0xFF44),
    (0xFF47, 0xFF4C),
    (0xFF80, 0x10000),
)
STATE = (set(SCALARS) - {"GbTmp", "GbAddr"}) | {
    "GbTicks",
    "GbPhase",
    "GbLines",
    "GbJoy",
    "GbRam",
    "GbTimer",
}


# Addresses belong to the pinned revisions and are read only by this test.
GAMEPLAY = {
    "gb-pong": (0xFE00, 0xFEA0),  # all sprites
    "GB-BUGS": (0xFE00, 0xFE04),  # player
    "DMG-Snake": (0xFF80, 0xFF85),  # directions, head, tail, length
    "gameboy-helicopter": (0xC000, 0xC002),  # helicopter Y/X
    "gb-tictactoe": (0xC0BA, 0xC0C5),  # cursor, board and move count
    "snake-game-gameboy": (0xFE00, 0xFE04),  # snake sprite
    "pocket-patrick": (0xC004, 0xC00B),  # marker, player, level, remaining, steps
}


def sequence(game):
    size = FRAMES + WARMUP
    keys = bytearray(size)
    if game == "gb-pong":
        cycle = (
            "....."
            + "U" * 24
            + "..."
            + "D" * 35
            + "TT"
            + "." * 12
            + "T....."
            + "D" * 24
            + "U" * 10
            + "A...RRLL..."
        )
    elif game == "GB-BUGS":
        cycle = "...." + "U" * 10 + "AAAA" + "R" * 10 + "L" * 9 + "D" * 9 + "...."
    elif game == "gameboy-helicopter":
        cycle = "." * 11 + "A" * 8 + "." * 6
    elif game == "pocket-patrick":
        cycle = "." * 10 + "RRR" + "." * 10 + "AAA" + "." * 10 + "DDD" + "." * 10 + "AAA"
    elif game == "gb-tictactoe":
        # Choose two players and play both sides through a top-row win.
        for t, key in zip(
            (30, 40, 70, 100, 110, 140, 150, 160, 190, 200, 230, 240, 250),
            "DTADAURADAURA",
            strict=True,
        ):
            keys[t] = masks(key)[0]
        return bytes(keys)
    elif game in ("DMG-Snake", "snake-game-gameboy"):
        for t, key in zip((10, 50, 113, 169, 240, 312, 386, 444, 530), "RULDRULDR", strict=True):
            keys[t] = masks(key)[0]
        return bytes(keys)
    else:
        raise ValueError(f"unknown game {game}")
    keys[:] = masks((cycle * (size // len(cycle) + 1))[:size])
    if game == "GB-BUGS":
        keys[:3] = masks("TTT")
    if game == "pocket-patrick":
        keys[:250] = bytes(250)
        keys[220:224] = masks("TTTT")
    return bytes(keys)


def read_cart(directory, case):
    rom = (directory / case["file"]).read_bytes()
    if sha256(rom).hexdigest() != case["rom_sha256"]:
        raise ValueError(f"unexpected ROM hash for {case['file']}")
    return rom


def advance(model, compiled, key, index):
    model.frame(key)
    compiled.frame(key)
    if model.mem != compiled.mem or (model.blocks, model.scans) != (
        compiled.blocks,
        compiled.scans,
    ):
        raise AssertionError(f"update {index} ROM-AOT memory or execution count mismatch")
    for tag in STATE:
        if model.state[tag] != compiled.state[tag]:
            raise AssertionError(f"update {index} ROM-AOT mismatch in {tag}")


def clocked_inputs(game):
    keys = sequence(game)
    if game == "GB-BUGS":
        # LCD-off startup consumes requests before the title polls Start.
        keys = bytes([128]) * BUGS_START_FRAMES + keys[BUGS_START_FRAMES:]
    return keys


def replay_clocked(game, rom, schedule, *, skip_idle=False, hot_blocks=0):
    """VBlank can split an instruction. Compare both decoders at that boundary."""
    from plcgb.clockcode import train
    from plcgb.cycle import TAGS

    from .idle_cost import check_boundary, elapsed

    model = Machine(rom, schedule, runtime=True, clocked=True, skip_idle=skip_idle)
    linked = Machine(rom, schedule, runtime=True, clocked=True, rom_aot=True, skip_idle=skip_idle)
    reference = Machine(rom, schedule, runtime=True, clocked=True) if skip_idle else None
    total_scans = reference_scans = 0
    displays = set()
    gameplay = set()
    a, b = GAMEPLAY[game]
    keys = clocked_inputs(game)
    hot_scans = 0
    if hot_blocks:
        starts, visits = train(rom, schedule, keys[1:160], hot_blocks)
        hot = Machine(
            rom,
            schedule,
            runtime=True,
            clocked=True,
            rom_aot=True,
            skip_idle=True,
            clock_blocks=starts,
            clock_visits=visits,
        )
    for i, key in enumerate(keys):
        advance(model, linked, key, i)
        for tag in (*TAGS, "GbRaster"):
            if model.state[tag] != linked.state[tag]:
                raise AssertionError(f"boundary {i} ROM-AOT mismatch in {tag}")
        if reference:
            if hot_blocks:
                dots, _ = elapsed(reference, key)
                actual, _ = elapsed(hot, key)
                if actual != dots:
                    raise AssertionError(f"boundary {i} elapsed {actual} dots, expected {dots}")
                check_boundary(linked, hot, i)
                if i >= WARMUP:
                    hot_scans += hot.scans
            else:
                reference.frame(key)
            check_boundary(reference, model, i)
        if i >= WARMUP:
            total_scans += model.scans
            if reference:
                reference_scans += reference.scans
            displays.add(sha256(model.pixels()).digest())
            gameplay.add(bytes(model.mem[a:b]))
    if len(displays) < 2 or len(gameplay) < 2:
        raise AssertionError("no visible or gameplay progress")
    result = {"boundaries": FRAMES, "screens": len(displays), "states": len(gameplay)}
    if reference:
        result.update(scans=total_scans, reference_scans=reference_scans)
    if hot_blocks:
        result.update(hot_scans=hot_scans, entries=len(starts))
    return result


def replay(game, rom, schedule, folder):
    from .compare import SHADES, check_halt, reference

    model = Machine(rom, schedule, runtime=True)
    compiled = Machine(rom, schedule, runtime=True, rom_aot=True)
    ref = reference(rom, folder)
    last = 0
    previous = None
    a, b = GAMEPLAY[game]
    seen = set()
    counts = Counter()
    digest = sha256()
    try:
        for i, key in enumerate(sequence(game)):
            for bit, name in enumerate(NAMES):
                if (last ^ key) & (1 << bit):
                    (ref.button_press if key & (1 << bit) else ref.button_release)(name)
            last = key
            advance(model, compiled, key, i)
            if not i:
                counts["boot_scans"] = model.scans
                # Fixed startup boundaries per cartridge, before any comparisons.
                if game not in ("GB-BUGS", "pocket-patrick"):
                    advance(model, compiled, key, i)
                for tick in range(1, 61):
                    ref.tick(1, True)
                    pc = ref.register_file.PC
                    if pc + 1 == model.state["GbPC"] and ref.memory[pc] == 0x76:
                        counts["boot_ticks"] = tick
                        break
                else:
                    raise AssertionError("reference never reached startup HALT")
            else:
                ref.tick(1, True)

            current = pixels(model.mem)
            if i >= WARMUP:
                seen.add(sha256(current).digest())
                counts["gameplay"] += model.mem[a:b] == bytes(ref.memory[a:b])
                digest.update(current)
                counts["pixels"] += (
                    previous.translate(SHADES) == ref.screen.ndarray[:, :, 0].tobytes()
                )
                counts["memory"] += all(
                    model.mem[start:end] == bytes(ref.memory[start:end]) for start, end in REGIONS
                )
                try:
                    # PyBoy parks on HALT. Runtime stores the return address.
                    check_halt(
                        ref.register_file, dict(model.state, GbPC=model.state["GbPC"] - 1), i
                    )
                except AssertionError:
                    pass
                else:
                    counts["registers"] += 1
                counts["samples"] += 1
            previous = current
        if game == "gb-tictactoe":
            for memory in (model.mem, ref.memory):
                if memory[0xC0B7] != 1 or memory[0xC0C4] != 5:
                    raise AssertionError("expected player one to win on move five")
        if game == "pocket-patrick" and model.mem[0xA000] != 42:
            raise AssertionError("cartridge RAM was never initialized")
    finally:
        ref.stop(False)
    counts["unique"] = len(seen)
    return {**counts, "screen_sha256": digest.hexdigest()}


def check_baseline(case, result):
    if result["samples"] != FRAMES or result["unique"] < 2:
        raise AssertionError("incomplete or stationary replay")
    for key, minimum in case["minimum"].items():
        if result.get(key, 0) < minimum:
            raise AssertionError(f"{key} regressed below {minimum}/{FRAMES}")
    if result["screen_sha256"] != case["screen_sha256"]:
        raise AssertionError("model screen sequence changed, review before rebasing")


PICKER = {
    "gb-pong": ("Pong", "Move the left paddle with ↑ and ↓. Enter toggles the game pause."),
    "gb-tictactoe": (
        "Tic-Tac-Toe",
        "Wait for the title to fade in. ↑ or ↓ chooses a mode. Enter confirms and Z places a mark.",
    ),
    "DMG-Snake": ("DMG-Snake", "Press an arrow to start moving, then steer to the food."),
    "GB-BUGS": (
        "GB Bugs",
        "Start is held on reset. Move with the arrows and use Z to fire. Reset after a collision if the guest stops.",
    ),
    "gameboy-helicopter": (
        "Helicopter",
        "Tap Z for lift. Steer left or right. Building timing is approximate.",
    ),
    "snake-game-gameboy": (
        "Snake",
        "Steer the moving sprite to the fruit. Reset if it leaves the display.",
    ),
    "pocket-patrick": (
        "Pocket Patrick",
        "Wait for the title. Enter starts a puzzle. Choose a square with the arrows and press Z to move.",
    ),
}


def schedule_for(game):
    return Schedule(16, 1280) if game == "GB-BUGS" else Schedule()


def library(directory, cases, *, clocked=False):
    from plcgb.viewer import Cartridge

    return {
        game: Cartridge(
            title,
            hint,
            read_cart(directory, cases[game]),
            schedule_for(game),
            reset_keys=128 if game == "GB-BUGS" else 0,
            reset_frames=BUGS_START_FRAMES if clocked and game == "GB-BUGS" else 1,
            matches=None if clocked else tuple(
                cases[game]["minimum"][k] for k in ("gameplay", "pixels", "memory", "registers")
            ),
        )
        for game, (title, hint) in PICKER.items()
        if game in cases
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--game", action="append", help="upstream repository name, repeatable")
    parser.add_argument("--acd", help="also mint, export and check buffered L61 projects")
    parser.add_argument(
        "--skip-idle", action="store_true", help="coalesce unobservable clocked idle intervals"
    )
    parser.add_argument("--clocked", action="store_true", help="compare clocked runtime and ROM-AOT at VBlank without PyBoy")
    parser.add_argument(
        "--hot-blocks",
        type=int,
        default=0,
        help="also replay clocked blocks trained on the first 160 updates",
    )
    parser.add_argument("--play", action="store_true", help="open a loopback ROM-AOT game library")
    parser.add_argument("--port", type=int, default=8861)
    args = parser.parse_args()
    if args.hot_blocks and (not args.skip_idle or args.play):
        parser.error("--hot-blocks requires an offline clocked replay with --skip-idle")
    if args.skip_idle and not args.clocked:
        parser.error("--skip-idle requires offline --clocked")
    cases = json.loads((ROOT / "tools/homebrew.json").read_text())
    cases = {name.split("/")[1]: case for name, case in cases.items()}
    games = args.game or cases
    if set(games) - cases.keys():
        parser.error("unknown game")
    if args.play:
        from plcgb.viewer import serve

        if args.acd or not 0 <= args.port <= 65535:
            parser.error("play requires a valid port and no --acd")
        try:
            carts = library(args.directory, {k: cases[k] for k in games}, clocked=args.clocked)
            return serve(
                None, args.port, games=carts, clocked=args.clocked, skip_idle=args.skip_idle
            )
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    failures = []
    for game in games:
        case = cases[game]
        try:
            rom = read_cart(args.directory, case)
            target = load(ROOT / "profiles/l61-v20-live.json")
            if game == "GB-BUGS":
                target = replace(target, schedule=schedule_for(game))
            if args.clocked:
                result = replay_clocked(
                    game, rom, target.schedule, skip_idle=args.skip_idle, hot_blocks=args.hot_blocks
                )
            else:
                with TemporaryDirectory() as temp:
                    result = replay(game, rom, target.schedule, Path(temp))
                check_baseline(case, result)
            print(game, json.dumps(result, sort_keys=True), flush=True)
            if args.acd:
                from .roundtrip import run

                print(
                    run(
                        args.acd,
                        rom,
                        target,
                        runtime=True,
                        rom_aot=True,
                        buffered=True,
                        hot_blocks=args.hot_blocks
                        if args.clocked
                        else (0 if game == "GB-BUGS" else 64),
                        clocked=args.clocked,
                        skip_idle=args.skip_idle,
                        buttons=clocked_inputs(game)[1:160]
                        if args.hot_blocks
                        else sequence(game)[:16],
                    ),
                    flush=True,
                )
        except (OSError, ValueError, RuntimeError, AssertionError, CalledProcessError) as exc:
            failures.append(f"{game} {exc}")
            print(failures[-1], flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
