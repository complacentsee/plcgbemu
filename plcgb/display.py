"""DMG snapshot and scanline rendering. No audio or mid-line effects."""

from functools import lru_cache

WIDTH, HEIGHT = 160, 144


def tile_pixel(ram, base, x, y):
    p = base + 2 * y
    bit = 7 - x
    return ((ram[p] >> bit) & 1) | (((ram[p + 1] >> bit) & 1) << 1)


def shade(palette, index):
    return (palette >> (index * 2)) & 3


@lru_cache(maxsize=512)
def tile_rows(pattern):
    """Decode one immutable 16-byte tile into eight rows of palette indices."""
    return tuple(bytes(tile_pixel(pattern, 0, x, y) for x in range(8)) for y in range(8))


@lru_cache(maxsize=16)
def background(vram, lcd, scroll_y, scroll_x, palette, wy=0, wx=0):
    """Reuse both shade and priority planes while only object RAM changes."""
    indices = bytearray(WIDTH * HEIGHT)
    if not lcd & 1:
        return bytes(indices), bytes(indices)
    base = 0x1C00 if lcd & 8 else 0x1800
    # Signed mode maps tile IDs 0..127 to patterns 256..383.
    patterns = vram[:4096] if lcd & 16 else vram[4096:6144] + vram[2048:4096]
    tiles = [tile_rows(patterns[i : i + 16]) for i in range(0, 4096, 16)]
    first, skip = divmod(scroll_x, 8)
    for y in range(HEIGHT):
        row, dy = divmod((scroll_y + y) & 255, 8)
        start = base + row * 32
        ids = vram[start : start + 32]
        # One extra tile covers partial horizontal scrolling across the map edge.
        visible = (ids + ids)[first : first + WIDTH // 8 + 1]
        line = b"".join(tiles[tile][dy] for tile in visible)
        indices[y * WIDTH : (y + 1) * WIDTH] = line[skip : skip + WIDTH]
    # Window coordinates use an unscrolled map. Compose before palette
    # lookup so behind-background sprites see the window's raw color.
    left = wx - 7
    if lcd & 32 and left < WIDTH:
        base = 0x1C00 if lcd & 64 else 0x1800
        for y in range(wy, HEIGHT):
            row, dy = divmod(y - wy, 8)
            start = base + row * 32
            line = b"".join(tiles[t][dy] for t in vram[start : start + 21])
            indices[y * WIDTH + max(0, left) : (y + 1) * WIDTH] = line[max(0, -left) : WIDTH - left]
    shades = bytes(shade(palette, i) for i in range(4)) + bytes(252)
    return bytes(indices), bytes(indices.translate(shades))


def pixels(ram):
    lcd = ram[0xFF40]
    if not lcd & 128:
        return bytes(WIDTH * HEIGHT)
    bg, plane = background(
        bytes(ram[0x8000:0xA000]),
        lcd & 0x79,
        ram[0xFF42],
        ram[0xFF43],
        ram[0xFF47],
        ram[0xFF4A],
        ram[0xFF4B],
    )
    if not lcd & 2:
        return plane
    height = 16 if lcd & 4 else 8
    out = bytearray(plane)
    # The first ten objects intersecting a line qualify, even if clipped in X.
    lines = [[] for _ in range(HEIGHT)]
    for i in range(0xFE00, 0xFEA0, 4):
        top = ram[i] - 16
        for y in range(max(0, top), min(HEIGHT, top + height)):
            if len(lines[y]) < 10:
                lines[y].append(i)
    for y, visible in enumerate(lines):
        if visible:
            objects(ram, out, bg, visible, y, height, ram[0xFF48], ram[0xFF49])
    return bytes(out)


def objects(ram, out, bg, visible, y, height, obp0, obp1):
    claimed = set()
    for i in sorted(visible, key=lambda i: ram[i + 1]):
        sy, sx, tile, flags = ram[i : i + 4]
        if height == 16:
            # The following 16 rows span an even/odd pair of adjacent tiles.
            tile &= 0xFE
        dy = y + 16 - sy
        for x in range(max(0, sx - 8), min(sx, WIDTH)):
            if x in claimed:
                continue
            dx = x + 8 - sx
            index = tile_pixel(
                ram,
                0x8000 + tile * 16,
                7 - dx if flags & 32 else dx,
                height - 1 - dy if flags & 64 else dy,
            )
            if index:
                claimed.add(x)
                if not flags & 128 or not bg[WIDTH * y + x]:
                    out[WIDTH * y + x] = shade(obp1 if flags & 16 else obp0, index)


def scanlines(ram, raster):
    """Use the LCD controls latched per row, with VRAM and OAM at publication."""
    if len(raster) != 3 * HEIGHT:
        raise ValueError("incomplete scanline record")
    if any(type(word) is not int or not 0 <= word <= 0xFFFFFF for word in raster):
        raise ValueError("invalid scanline register")
    if not ram[0xFF40] & 128:
        return bytes(WIDTH * HEIGHT)
    out = bytearray(WIDTH * HEIGHT)
    vram = bytes(ram[0x8000:0xA000])
    for y in range(HEIGHT):
        control = raster[y]
        lcd = control & 255
        if not lcd & 128:
            continue
        palettes = raster[HEIGHT + y]
        window = raster[2 * HEIGHT + y]
        # Effective origin accounts for lines where WX hid the window.
        wy = y - ((window >> 8) & 255) if window & 65536 else HEIGHT
        if wy < 0:
            raise ValueError("invalid scanline window row")
        bg, plane = background(
            vram,
            lcd & 0x79,
            (control >> 8) & 255,
            (control >> 16) & 255,
            palettes & 255,
            wy,
            window & 255,
        )
        out[y * WIDTH : (y + 1) * WIDTH] = plane[y * WIDTH : (y + 1) * WIDTH]
        if lcd & 2:
            height = 16 if lcd & 4 else 8
            visible = [i for i in range(0xFE00, 0xFEA0, 4) if 0 <= y + 16 - ram[i] < height][:10]
            objects(ram, out, bg, visible, y, height, (palettes >> 8) & 255, (palettes >> 16) & 255)
    return bytes(out)


def pgm(ram, raster=None):
    frame = pixels(ram) if raster is None else scanlines(ram, raster)
    return b"P5\n160 144\n255\n" + bytes(255 - 85 * color for color in frame)
