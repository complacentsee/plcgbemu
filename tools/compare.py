"""Optional independent oracle for Pulse and the specified bricks tutorial build."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from pyboy import PyBoy

from plcgb.display import pixels
from plcgb.model import Machine
from plcgb.probe import pulse
from plcgb.target import DEFAULT, load


def compare(rom, frames, folder, schedule=DEFAULT.schedule):
    machine = Machine(rom, schedule)
    cart = folder / "test.gb"
    cart.write_bytes(rom)
    # Minimal original entry shim. Set SP, enable LCD, unmap at PC=0100.
    boot = bytearray(256)
    boot[:10] = bytes.fromhex("31 fe ff 3e 91 e0 40 c3 fc 00")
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
    try:
        # Fixed alignment for these two programs with the entry shim. At the
        # scanline poll, the LCD image is from the previous update.
        ref.tick(5, True)
        machine.frame()
        print(f"Startup: {machine.blocks} blocks / {machine.scans} modeled scans")
        machine.frame()
        previous = pixels(machine.mem)
        machine.frame()
        last = 0
        counts = []
        for i in range(frames):
            for a, b in [
                (0x8000, 0xA000),
                (0xC000, 0xE000),
                (0xFE00, 0xFEA0),
                (0xFF40, 0xFF41),
                (0xFF47, 0xFF49),
            ]:
                expected = bytes(ref.memory[a:b])
                got = machine.mem[a:b]
                if got != expected:
                    j = next(j for j in range(b - a) if got[j] != expected[j])
                    raise AssertionError(f"update {i}, ${a + j:04X}: {got[j]} != {expected[j]}")
            image = ref.screen.ndarray[:, :, 0].tobytes()
            shades = previous.translate(bytes.maketrans(bytes(range(4)), bytes([255, 170, 85, 0])))
            if image != shades:
                j = next(j for j in range(len(image)) if image[j] != shades[j])
                raise AssertionError(f"update {i}: pixel mismatch at ({j % 160},{j // 160})")
            previous = pixels(machine.mem)
            counts.append(machine.blocks)
            keys = 1 if i % 150 < 60 else 2 if i % 150 < 120 else 0
            for bit, key in [(1, "right"), (2, "left")]:
                if (last ^ keys) & bit:
                    (ref.button_press if keys & bit else ref.button_release)(key)
            last = keys
            ref.tick(1, True)
            machine.frame(keys)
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
    args = cli.parse_args()
    target = load(args.profile)
    if args.frames < 1:
        cli.error("expected a positive number of frames")
    with TemporaryDirectory() as tmp:
        compare(
            args.rom.read_bytes() if args.rom else pulse(), args.frames, Path(tmp), target.schedule
        )
