"""Check sampled guest state and pixels against an independent PyBoy run."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from pyboy import PyBoy

from plcgb.buttons import NAMES, add_inputs, inputs
from plcgb.decode import BANK, HALT, LEAVE_BLANK, VBLANK, discover
from plcgb.display import pixels
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load


def synchronize(ref, machine, rom):
    """Observe each HALT or LY exit loop, counting repeated polls once."""
    instructions = [ins for block in discover(rom).values() for ins in block]
    waits = {ins.pc: ins.end for ins in instructions if ins.op == LEAVE_BLANK}
    halts = {ins.pc for ins in instructions if ins.op == HALT}
    if halts:
        # A breakpoint on HALT interferes with PyBoy sleeping. Count actual
        # interrupt entries instead and check the parked PC after each tick.
        count = 0

        def on_interrupt(_):
            nonlocal count
            count += 1

        machine.frame()
        ref.hook_register(0, VBLANK, on_interrupt, None)
        try:
            for tick in range(1, 121):
                before = count
                ref.tick(1, True)
                if not count:
                    continue
                if count != before + 1:
                    raise ValueError("expected one VBlank per reference tick")
                previous = pixels(machine.mem)
                machine.frame()
                if machine.state["GbPC"] != ref.register_file.PC:
                    raise AssertionError("reference did not return to the expected HALT")
                if count < 3:
                    continue
                print(f"Aligned interrupt entry in {tick} reference ticks")
                return previous
        finally:
            ref.hook_deregister(0, VBLANK)
        raise ValueError("fewer than three VBlank interrupts within 120 reference ticks")
    if not waits:
        raise ValueError("no frame boundary in the cartridge")
    visits = []
    waiting = None

    def observe(pc):
        nonlocal waiting
        if waiting == pc:
            waiting = None
        if waiting is None and pc in waits:
            waiting = waits[pc]
            visits.append(waiting)

    addresses = {
        (bank, pc)
        for pc in waits.keys() | set(waits.values())
        for bank in ((0,) if pc < BANK else range(1, len(rom) // BANK))
    }
    for bank, pc in addresses:
        ref.hook_register(bank, pc, observe, pc)
    # Let LCD startup settle. Hook only during alignment so the comparison
    # itself runs uninstrumented. No searching for matching screen contents.
    for tick in range(1, 121):
        ref.tick(1, True)
        if len(visits) >= 3:
            break
    else:
        raise ValueError("reference did not reach three frame boundaries within 120 ticks")
    for bank, pc in addresses:
        ref.hook_deregister(bank, pc)
    previous = None
    for n, pc in enumerate(visits):
        if n:
            previous = pixels(machine.mem)
        machine.frame()
        if machine.state["GbPC"] != pc:
            raise AssertionError(f"startup yield {n}: expected PC ${pc:04X}")
        if not n:
            print(f"Startup: {machine.blocks} blocks / {machine.scans} modeled scans")
    print(f"Aligned {len(visits)} yields in {tick} reference ticks")
    return previous


SHADES = bytes.maketrans(bytes(range(4)), bytes([255, 170, 85, 0]))


def check_screen(ref, previous, update):
    image = ref.screen.ndarray[:, :, 0].tobytes()
    shades = previous.translate(SHADES)
    if image != shades:
        j = next(j for j, x in enumerate(image) if x != shades[j])
        raise AssertionError(f"update {update}: pixel mismatch at ({j % 160},{j // 160})")


def check_halt(registers, s, update):
    expected = {key: s["Gb" + key] for key in ("A", "B", "C", "D", "E", "PC", "SP")}
    expected["HL"] = s["GbH"] * 256 + s["GbL"]
    for key, value in expected.items():
        if value != getattr(registers, key):
            raise AssertionError(f"update {update}: HALT register {key} mismatch")
    # The optimizer may omit unobserved N/H writes. Full F is verified
    # separately by the AF, ALU and CB diagnostics.
    if registers.F & 0x90 != (s["GbNZ"] == 0) * 128 + s["GbCarry"] * 16:
        raise AssertionError(f"update {update}: HALT Z/C mismatch")


def reference(rom, folder):
    cart = folder / "test.gb"
    cart.write_bytes(rom)
    # Original entry shim. Initialize the modeled registers and LCD, then unmap.
    boot = bytearray(256)
    # A is FF after setting the sprite palettes. ADD A,1 sets Z/H/C.
    # XOR A plus NOP sets Z alone in the same eight clocks.
    flags = "c6 01" if rom[0x14D] else "af 00"
    init = bytes.fromhex(
        f"31 fe ff 01 13 00 11 d8 00 21 4d 01 3e ff e0 48 e0 49 {flags} 3e fc e0 47 3e 91 e0 40 c3 fc 00"
    )
    boot[: len(init)] = init
    boot[252:] = bytes.fromhex("3e 01 e0 50")
    shim = folder / "entry.bin"
    shim.write_bytes(boot)
    ref = PyBoy(
        str(cart),
        window="null",
        bootrom=str(shim),
        sound_emulated=False,
        color_palette=(0xFFFFFF, 0xAAAAAA, 0x555555, 0),
    )
    ref.set_emulation_speed(0)
    return ref


def compare(rom, frames, folder, schedule=DEFAULT.schedule, buttons=None):
    machine = Machine(rom, schedule)
    ref = reference(rom, folder)
    try:
        previous = synchronize(ref, machine, rom)
        last = 0
        counts = []
        if buttons is None:
            buttons = bytes([1] * 60 + [2] * 60 + [0] * 30)
        if not buttons:
            raise ValueError("input sequence cannot be empty")
        # The completed LCD scan shows the preceding snapshot. Flush the
        # final input's image with one additional reference tick.
        for i in range(frames + 1):
            if i:
                keys = buttons[(i - 1) % len(buttons)]
                for bit, key in enumerate(NAMES):
                    flag = 1 << bit
                    if (last ^ keys) & flag:
                        (ref.button_press if keys & flag else ref.button_release)(key)
                last = keys
                ref.tick(1, True)
                machine.frame(keys)
                counts.append(machine.blocks)
            if machine.state["GbHalted"]:
                check_halt(ref.register_file, machine.state, i)
            for a, b in [
                (0x8000, 0xA000),
                (0xC000, 0xE000),
                (0xFE00, 0xFEA0),
                (0xFF40, 0xFF41),
                (0xFF42, 0xFF44),
                (0xFF47, 0xFF4A),
                (0xFF80, 0x10000),
            ]:
                expected = bytes(ref.memory[a:b])
                got = machine.mem[a:b]
                if got != expected:
                    j = next(j for j in range(b - a) if got[j] != expected[j])
                    raise AssertionError(f"update {i}, ${a + j:04X}: {got[j]} != {expected[j]}")
            check_screen(ref, previous, i)
            previous = pixels(machine.mem)
        ref.tick(1, True)
        check_screen(ref, previous, frames + 1)
        print(
            f"Matched {frames} updates including all pixels; {min(counts)}–{max(counts)} blocks/update"
        )
    finally:
        ref.stop(False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rom", type=Path)
    cli.add_argument("--frames", type=int, default=60)
    cli.add_argument("--profile", type=Path)
    add_inputs(cli)
    args = cli.parse_args()
    target = load(args.profile)
    if args.frames < 1:
        cli.error("expected a positive number of frames")
    with TemporaryDirectory() as tmp:
        compare(
            args.rom.read_bytes() if args.rom else pulse(),
            args.frames,
            Path(tmp),
            target.schedule,
            inputs(args) if args.keys is not None or args.buttons is not None else None,
        )
