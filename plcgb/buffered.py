"""ST for two display pages and two revisioned background maps."""

from . import aot
from .ir import Expr

VERSION = 47002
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


def reset():
    for base in (0, PAGE_WORDS):
        yield f"GbVideo[{base}] := 0;"
        yield f"GbVideo[{base+1}] := {VERSION};"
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


def publish():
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
