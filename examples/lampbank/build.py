"""Build Lampbank with RGBDS. All art is generated here from original tile data."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

# Five columns per glyph, stored as seven rows of bits.
FONT = {
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "K": (17, 18, 20, 24, 20, 18, 17),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 21, 19, 17, 17),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    " ": (0,) * 7,
}


def glyph(c, fg=0, bg=3):
    return [[fg if row & (64 >> x) else bg for x in range(8)] for row in (*FONT[c], 0)]


def art(folder):
    tiles = []

    def tile(rows):
        data = bytes(
            sum(((int(c) >> plane) & 1) << (7 - x) for x, c in enumerate(row))
            for row in rows
            for plane in (0, 1)
        )
        if data not in tiles:
            tiles.append(data)
        return tiles.index(data)

    tile(glyph(" "))
    tile(
        [
            "33333300",
            "31111130",
            "31000000",
            "31000000",
            "31000000",
            "31000000",
            "03000000",
            "00000000",
        ]
    )
    for lit in (False, True):
        lamp = []
        for y in range(16):
            line = []
            for x in range(16):
                r = (2 * x - 15) ** 2 + (2 * y - 15) ** 2
                if r > 222:
                    c = 2
                elif r > 164:
                    c = 3
                elif r > 122:
                    c = (1 if lit else 2) if x + y < 15 else (2 if lit else 1)
                else:
                    c = 0 if lit else 3
                    if not lit and y == 7 and 5 <= x < 11:
                        c = 2
                line.append(c)
            lamp.append(line)
        for y in (0, 8):
            for x in (0, 8):
                tile([row[x : x + 8] for row in lamp[y : y + 8]])
    for c in "1234":
        tile(glyph(c))
    assert len(tiles) == 14

    board = bytearray(32 * 18)

    def text(row, x, word):
        for i, c in enumerate(word):
            board[row * 32 + x + i] = tile(glyph(c))

    text(1, 4, "LAMPBANK")
    text(1, 15, "L")
    board[33] = tile(
        [
            "33333033",
            "33330033",
            "33300333",
            "33000003",
            "33300333",
            "33003333",
            "33033333",
            "30333333",
        ]
    )
    line = tile(["33333333"] * 3 + ["22222222", "11111111"] + ["33333333"] * 3)
    for row in (2, 15):
        for x in range(1, 19):
            board[row * 32 + x] = line
    panel = tile([[2] * 8] * 8)
    for row in range(3, 15):
        for col in range(4, 16):
            board[row * 32 + col] = panel
    # Traces between sockets and mounting screws on the sides.
    for y in (4, 8, 12):
        for x in (1, 2, 3, 16, 17, 18):
            board[32 * y + x] = tile(["33333333"] * 6 + ["22222222", "33333333"])
        for x in (1, 18):
            board[32 * (y + 1) + x] = tile(
                [
                    "33333333",
                    "33222233",
                    "32111123",
                    "32133123",
                    "32133123",
                    "32111123",
                    "33222233",
                    "33333333",
                ]
            )

    for name, label in (("hint", "A FLIP   B RESET"), ("win", "  LIT   A NEXT  ")):
        assert len(label) == 16
        (folder / f"{name}.bin").write_bytes(bytes(tile(glyph(c, 1)) for c in label))
    (folder / "map.bin").write_bytes(board)
    (folder / "tiles.bin").write_bytes(b"".join(tiles))


def build():
    source = Path(__file__).resolve().with_name("main.asm")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        art(folder)
        for command in (
            ["rgbasm", "-o", "game.o", source],
            ["rgblink", "-p", "255", "-o", "game.gb", "game.o"],
            ["rgbfix", "-f", "hg", "-p", "255", "game.gb"],
        ):
            subprocess.run(command, cwd=folder, check=True)
        return (folder / "game.gb").read_bytes()


if __name__ == "__main__":
    dest = Path("build/lampbank.gb")
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(build())
    print(f"Wrote {dest}")
