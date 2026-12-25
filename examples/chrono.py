"""An original 64 KiB MBC1 diagnostic built on Orbit. Run as python -m examples.chrono."""

from pathlib import Path

from examples.orbit import build as orbit


def build():
    rom = bytearray(orbit()) + bytearray(32768)
    rom[0x134:0x139] = b"CHRON"
    rom[0x147:0x149] = bytes((1, 1))
    old = rom[0x41:0x43]
    rom[0x40:0x43] = bytes.fromhex("c3 00 12")
    # The timer ISR increments a separate heartbeat and preserves AF.
    rom[0x50:0x53] = bytes.fromhex("c3 00 13")
    timer = bytes.fromhex("f5 fa 03 c0 3c ea 03 c0 f1 d9")
    rom[0x1300 : 0x1300 + len(timer)] = timer
    # Enable timer and VBlank interrupts. The timer starts at the first VBlank.
    ie = rom.index(bytes.fromhex("3e 01 ea ff ff"), 0x150)
    rom[ie + 1] = 5
    # Rearm once per frame. At 256 clocks per increment and 64 increments
    # per overflow the timer should fire four times before the next VBlank.
    prelude = (
        bytes.fromhex(
            "f5 af e0 07 e0 04 3e c0 e0 06 e0 05 3e 07 e0 07 "
            "fa 04 c0 c6 01 27 ea 04 c0 "  # packed BCD counter
            "fa 00 c0 e6 03 ea 00 20 cd 00 40 "  # select 0..3, CALL $4000
            "f1 c3"
        )
        + old
    )
    rom[0x1200 : 0x1200 + len(prelude)] = prelude
    for bank in (1, 2, 3):
        start = bank * 0x4000
        # Each routine uses a distinct immediate, direct and indexed data.
        routine = bytes.fromhex(f"3e {bank:02x} ea 05 c0 fa 40 40 ea 06 c0 21 41 40 7e ea 07 c0 c9")
        rom[start : start + len(routine)] = routine
        rom[start + 64 : start + 66] = bytes((bank * 11, bank * 23))
    rom[0x14D] = (-sum(rom[0x134:0x14D]) - 25) & 255
    rom[0x14E:0x150] = b"\x00\x00"
    rom[0x14E:0x150] = (sum(rom) & 65535).to_bytes(2, "big")
    return bytes(rom)


if __name__ == "__main__":
    dest = Path("build/chrono.gb")
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(build())
    print(f"Wrote {dest}")
