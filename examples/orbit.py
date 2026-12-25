"""Build Orbit, a logo-free, interrupt-driven sprite test. Run as python -m examples.orbit."""

import argparse
from math import cos, pi, sin
from pathlib import Path

from plcgb.probe import cartridge


def build(tall=False):
    code = bytearray()

    def emit(hex_bytes):
        code.extend(bytes.fromhex(hex_bytes))

    def put(addr, byte):
        emit(f"3e {byte:02x} ea {addr & 255:02x} {addr >> 8:02x}")

    emit("f3 31 fe ff f0 44 fe 90 38 fa af e0 40")  # DI, SP, wait for blank, LCD off
    # Install the DMA routine in HRAM. The caller supplies the source page.
    for i, byte in enumerate(bytes.fromhex("e0 46 3e 28 3d 20 fd c9")):
        put(0xFF80 + i, byte)
    # Draw a star field, a small ship and its satellites.
    tiles = (
        (
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
        ),
        (
            "00011000",
            "00122100",
            "00133100",
            "01122110",
            "11222211",
            "12211221",
            "01022010",
            "00011000",
        ),
        (
            "00000000",
            "00111000",
            "01222100",
            "01232100",
            "01222100",
            "00111000",
            "00000000",
            "00000000",
        ),
        (
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00000000",
            "00200000",
            "00000000",
        ),
    )
    if tall:
        blank, ship, moon, star = tiles
        tiles = (
            blank,
            blank,
            ship,
            (
                "00011000",
                "00122100",
                "00011000",
                "00011000",
                "00000000",
                "00000000",
                "00000000",
                "00000000",
            ),
            moon,
            blank,
            star,
        )
    for tile, rows in enumerate(tiles):
        emit(f"21 {tile * 16:02x} 80")
        for row in rows:
            for plane in (0, 1):
                byte = sum(((int(c) >> plane) & 1) << (7 - x) for x, c in enumerate(row))
                emit(f"3e {byte:02x} 22")
    for n in range(39):
        put(0x9800 + (n * 157 + n * n * 23) % 576, 6 if tall else 3)
    put(0xC000, 0)  # phase
    put(0xC001, 84)  # X
    put(0xC002, 84)  # Y
    put(0xE102, 3 if tall else 1)  # OAM shadow through the WRAM mirror
    for i in range(4):
        put(0xE106 + 4 * i, 4 if tall else 2)
        if tall and i % 2:
            put(0xE107 + 4 * i, 0x40)
    lcd = 0x97 if tall else 0x93
    emit(f"3e 1b e0 47 e0 48 af e0 0f 3e 01 ea ff ff 3e {lcd:02x} e0 40 fb 00")
    emit("76 18 fd")  # HALT until VBlank, then loop
    handler = 0x150 + len(code)
    emit("3e 20 e0 00 f0 00 f0 00 47")  # Read the D-pad into B
    for bit, addr, step in ((0, 1, "34"), (1, 1, "35"), (2, 2, "35"), (3, 2, "34")):
        emit(f"21 {addr:02x} c0 cb {0x40 + 8 * bit:02x} 20 01 {step}")
    emit("fa 02 c0 57 ea 00 e1 fa 01 c0 5f ea 01 e1")  # D=Y, E=X
    emit("fa 00 c0 3c ea 00 c0 e6 3f 87 6f 26 10")  # HL = offsets + phase*2
    for i in range(4):
        emit(f"2a 82 ea {4 + i * 4:02x} e1 2a 83 ea {5 + i * 4:02x} e1")
        if i < 3:
            emit("01 1e 00 09")  # advance another quarter turn
    emit("3e c1 cd 80 ff d9")  # transfer the page, then RETI
    assert len(code) + 0x150 <= 0x1000
    code.extend(bytes(0x1000 - 0x150 - len(code)))
    for i in range(112):
        angle = pi * i / 32
        code.extend((round(18 * sin(angle)) & 255, round(18 * cos(angle)) & 255))
    return cartridge(code, title=b"ORBIT", vblank=handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tall", action="store_true", help="exercise paired 8x16 sprites")
    options = parser.parse_args()
    dest = Path("build/orbit-tall.gb" if options.tall else "build/orbit.gb")
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(build(options.tall))
    print(f"Wrote {dest}")
