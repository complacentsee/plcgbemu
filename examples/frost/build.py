"""Assemble Frost Relay and its original monochrome tile set with RGBDS."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOMS = (
    (".E..S....", ".........", ".........", "3.#......", "...#1.#..", "..2...#.."),
    ("...#..#..", "...3...1.", "#..#.....", "#S.......", "......#..", "..E....2."),
    (".#.#.2...", "S.#......", "...3.....", ".#.#..#..", "E........", ".#..#...1"),
    (".#..3..1#", "..#.#...#", "2..#.....", "...#....E", "..S#.#...", ".......#."),
    ("...#.2##.", ".....##..", "#3#...#..", "...S.#...", "...#.#...", "..#.1..E."),
    ("...2..###", "..#......", ".....#1##", "........E", "3..#.#...", ".#S.#.###"),
)

# Each cell occupies four consecutive tiles in reading order. Zero is transparent
# on the courier, and the brightest shade on the background.
ICE = """
0000000000000001
0000000000000001
0000010000000001
0000100000000001
0001000001000001
0000000010000001
0000000100000001
0000001000000001
0000010000000001
0000000000000001
0000000000000001
0000000000000001
0000000000000001
0000000000000001
0000000000000001
1111111111111111
"""
ROCK = """
3333333333333333
3100000000000133
3011111111111233
3013111111131233
3011222222111233
3011211112211233
3011211122211233
3011211222211233
3011212222211233
3011222222211233
3011222222211233
3011111111111233
3013111111131233
3122222222222233
3333333333333333
3333333333333333
"""
CORE = """
0000000000000001
0000000300000001
0000003230000001
0000030123000001
0000301122300001
0003011122230001
0030000000003001
0322233333222301
0031223332123001
0003122321230001
0000312321300001
0000031313000001
0000003130000001
0000000300000001
0000111111100001
1111111111111111
"""
GATE = """
0033333333333001
0321012101212301
3213333333331231
3030000000003031
3130003330003131
3230030003003231
3130030003003131
3030333333303031
3130333033303131
3230333033303231
3130333333303131
3030000000003031
3213333333331231
0321012101212301
0033333333333001
1111111111111111
"""
OPEN = """
0033333333333001
0301010101010301
3013333333331031
3133333033333131
3033330003333031
3133300000333131
3033000000033031
3133330003333131
3033330003333031
3133330003333131
3033333033333031
3133333333333131
3013333333331031
0301010101010301
0033333333333001
1111111111111111
"""
BOT = """
0000000330000000
0000000313000000
0000033333300000
0003311111133000
0031111111111300
0031333333331300
0031313313131300
0031333333331300
0003222222223000
0033333333333300
0313211331123130
0333211111123330
0003322222233000
0003133333313000
0003300000033000
0000000000000000
"""

FONT = {
    " ": (0,) * 7,
    "/": (1, 1, 2, 4, 8, 16, 16),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17),
    "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (15, 16, 16, 16, 16, 16, 15),
    "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31),
    "F": (31, 16, 16, 30, 16, 16, 16),
    "I": (14, 4, 4, 4, 4, 4, 14),
    "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17),
    "N": (17, 25, 21, 21, 19, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16),
    "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30),
    "T": (31, 4, 4, 4, 4, 4, 4),
    "V": (17, 17, 17, 17, 17, 10, 4),
    "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4),
}


def assets(folder):
    tiles = bytearray()

    def tile(rows):
        index = len(tiles) // 16
        for row in rows:
            for plane in (0, 1):
                tiles.append(
                    sum(((int(c) >> plane) & 1) << (7 - x) for x, c in enumerate(row))
                )
        assert len(tiles) == (index + 1) * 16 and index < 256
        return index

    for art in (ICE, ROCK, CORE, GATE, OPEN, BOT):
        for y in (0, 8):
            for x in (0, 8):
                tile([row[x : x + 8] for row in art.split()[y : y + 8]])

    font = {
        c: tile(
            [[0 if line & (64 >> x) else 3 for x in range(8)] for line in (*bits, 0)]
        )
        for c, bits in FONT.items()
    }

    def text(s):
        return bytes(font[c] for c in s)

    screen = bytearray(text(" ") * (32 * 18))

    def put(y, x, data):
        pos = 32 * y + x
        screen[pos : pos + len(data)] = data

    put(1, 1, text("FROST RELAY    1/6"))
    put(16, 1, text("MOVES 00   B RETRY"))
    rail = tile(["33333333"] * 2 + ["22222222", "11111111"] + ["33333333"] * 4)
    bolt = tile(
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
    for y in (2, 15):
        put(y, 0, bytes([bolt] + [rail] * 18 + [bolt]))
    for y in (5, 9, 12):
        for x in (0, 19):
            put(y, x, bytes([bolt]))

    cells, maps = bytearray(), bytearray()
    flags = {".": 0, "S": 0, "#": 255, "1": 1, "2": 2, "3": 4, "E": 8}
    for room in ROOMS:
        logic = bytearray([255] * 256)
        board = bytearray(256)
        assert len(room) == 6 and all(len(row) == 9 for row in room)
        assert all("".join(room).count(c) == 1 for c in "SE123")
        for y, line in enumerate(room):
            for x, c in enumerate(line):
                pos = (y + 1) * 16 + x + 1
                logic[pos] = flags[c]
                if c in "SE":
                    logic[0x80 + "SE".index(c)] = pos
                top = {"#": 4, "E": 12, "1": 8, "2": 8, "3": 8}.get(c, 0)
                i = y * 36 + x * 2
                board[i : i + 2] = bytes([top, top + 1])
                board[i + 18 : i + 20] = bytes([top + 2, top + 3])
        cells.extend(logic)
        maps.extend(board)
    for y in range(12):
        put(y + 3, 1, maps[y * 18 : y * 18 + 18])

    labels = ["MOVES 00   B RETRY", " CLEAR     A NEXT ", " ALL LIT   A PLAY "]
    assert all(len(label) == 18 for label in labels)
    for name, data in {
        "tiles": tiles,
        "screen": screen,
        "cells": cells,
        "maps": maps,
        "labels": text("".join(labels)),
    }.items():
        (folder / f"{name}.bin").write_bytes(data)


def build():
    source = Path(__file__).resolve().with_name("main.asm")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        assets(folder)
        for command in (
            ["rgbasm", "-o", "game.o", source],
            ["rgblink", "-p", "255", "-o", "game.gb", "game.o"],
            ["rgbfix", "-f", "hg", "-p", "255", "game.gb"],
        ):
            subprocess.run(command, cwd=folder, check=True)
        return (folder / "game.gb").read_bytes()


if __name__ == "__main__":
    dest = Path("build/frost.gb")
    dest.parent.mkdir(exist_ok=True)
    dest.write_bytes(build())
    print(f"Wrote {dest}")
