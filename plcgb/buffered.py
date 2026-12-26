"""ST for two display pages and two revisioned background maps."""

from . import aot
from .ir import Branch, Exit, Expr, Store, While, mem

VERSION = 47002
BAND_VERSION = 47003
MAX_BANDS = 8
BAND_WORDS = 5 + MAX_BANDS * 4
BAND_LOCALS = ("GbScroll", "GbPalette", "GbWindow")
PAGE_WORDS = 105
LOCALS = ("GbTiles", "GbMapA", "GbMapB", "GbSource", "GbDest", "GbStop")


def record(pad, address):
    """A command is also the revision of any VRAM region written during it."""
    if address in (aot.WORK_ADDRESS, "GbSP", Expr("+", "GbSP", 1)):
        return
    if isinstance(address, int):
        if 0x8000 <= address < 0xA000:
            name = "GbTiles" if address < 0x9800 else "GbMapA" if address < 0x9C00 else "GbMapB"
            yield f"{pad}{name} := GbRequest;"
        return
    yield f"{pad}IF ({address} AND 57344) = 32768 THEN"
    yield f"{pad}    IF {address} < 38912 THEN"
    yield f"{pad}        GbTiles := GbRequest;"
    yield f"{pad}    ELSIF {address} < 39936 THEN"
    yield f"{pad}        GbMapA := GbRequest;"
    yield f"{pad}    ELSE"
    yield f"{pad}        GbMapB := GbRequest;"
    yield f"{pad}    END_IF;"
    yield f"{pad}END_IF;"


def reset(clocked=False):
    version = BAND_VERSION if clocked else VERSION
    for base in (0, PAGE_WORDS):
        yield f"GbVideo[{base}] := 0;"
        yield f"GbVideo[{base+1}] := {version};"
        yield f"GbVideo[{base+2}] := 0;"
        yield f"GbVideo[{base+104}] := 0;"
    for name in ("GbTiles", "GbMapA", "GbMapB"):
        yield f"{name} := 0;"


def start():
    return """IF (GbNext AND 256) = 0 THEN
    GbCursor := 0;
ELSE
    GbCursor := 105;
END_IF;
GbVideo[GbCursor] := 0;
GbVideo[GbCursor + 104] := 0;"""


def pack(target, source, dest, words):
    # Keep bit 31 out of the arithmetic and restore it with OR. The L61
    # flags -128 * 16777216 even though the result fits a signed DINT.
    return f"""GbSource := {source};
GbDest := {dest};
GbStop := {source + 4 * words};
WHILE GbSource < GbStop DO
    {target}[GbDest] := GbMem[GbSource] + GbMem[GbSource + 1] * 256 + GbMem[GbSource + 2] * 65536 + (GbMem[GbSource + 3] AND 127) * 16777216;
    IF GbMem[GbSource + 3] >= 128 THEN
        {target}[GbDest] := {target}[GbDest] OR 16#80000000;
    END_IF;
    GbSource := GbSource + 4;
    GbDest := GbDest + 1;
END_WHILE;"""


def publish(clocked=False):
    """Pack OAM every time. Pack a map only on a write or initial publication."""
    from textwrap import indent

    for n, rev in enumerate(("GbMapA", "GbMapB")):
        yield f"IF ({rev} = GbRequest) OR ({rev} = 0) THEN"
        yield indent(pack("GbMaps", 0x9800 + 1024 * n, n * 256, 256), "    ")
        yield f"    {rev} := GbRequest;"
        yield "END_IF;"
    yield pack("GbVideo", 0xFE00, "GbCursor + 10", 40)
    for i, name in enumerate(("GbTiles", "GbMapA", "GbMapB"), 7):
        yield f"GbVideo[GbCursor + {i}] := {name};"
    for i, address in enumerate((0xFF40, 0xFF42, 0xFF43, 0xFF47, 0xFF48, 0xFF49), 50):
        yield f"GbVideo[GbCursor + {i}] := GbMem[{address}];"
    yield "COP(GbMaps[0],GbVideo[GbCursor + 56],24);"
    yield "COP(GbMaps[256],GbVideo[GbCursor + 80],24);"
    if clocked:
        for action in bands():
            yield from action.st("")


def bands():
    """Summarize the completed raster, including any rows from a partial frame.

    A zero count requests the original raster. Keep both command stamps
    invalid until all rows and the two window registers have been sampled.
    """
    row, dest = "GbSource", "GbDest"
    scroll, palette, window = BAND_LOCALS

    def word(index):
        return Expr("table", index, "GbBands")

    def raster(offset):
        return Expr("table", Expr("+", row, offset), "GbRaster")

    changed = Expr(
        "OR",
        Expr("OR", Expr("<>", scroll, raster(0)), Expr("<>", palette, raster(144))),
        Expr("<>", window, raster(288)),
    )
    count = word(1)
    append = [
        Branch(Expr("=", count, MAX_BANDS), [Store(count, 0), Exit()], []),
        Store(scroll, raster(0)),
        Store(palette, raster(144)),
        Store(window, raster(288)),
        Store(word(dest), row),
        Store(word(Expr("+", dest, 1)), scroll),
        Store(word(Expr("+", dest, 2)), palette),
        Store(word(Expr("+", dest, 3)), window),
        Store(dest, Expr("+", dest, 4)),
        Store(count, Expr("+", count, 1)),
    ]
    return [
        Store(word(0), 0),
        Store(word(BAND_WORDS - 1), 0),
        Store(count, 0),
        Store(word(2), mem(0xFF4A)),
        Store(word(3), mem(0xFF4B)),
        Store(row, 0),
        Store(dest, 4),
        Store(scroll, -1),  # force the first row, even for an all-zero raster
        While(
            Expr("<", row, 144),
            [
                Branch(changed, append, []),
                Branch(Expr("<>", window, 0), [Store(window, Expr("+", window, 256))], []),
                Store(row, Expr("+", row, 1)),
            ],
        ),
        Store(word(BAND_WORDS - 1), "GbRequest"),
        Store(word(0), "GbRequest"),
    ]
