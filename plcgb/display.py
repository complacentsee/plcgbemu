"""DMG snapshot viewer. No timing, window, raster effects or sound."""

from functools import lru_cache

WIDTH, HEIGHT = 160, 144


def tile_pixel(ram, base, x, y):
    p = base + 2 * y
    bit = 7 - x
    return ((ram[p] >> bit) & 1) | (((ram[p + 1] >> bit) & 1) << 1)


def shade(palette, index):
    return (palette >> (index * 2)) & 3


@lru_cache(maxsize=2)
def background(vram, lcd, scroll_y, scroll_x, palette):
    """Reuse both shade and priority planes while only object RAM changes."""
    indices = bytearray(WIDTH * HEIGHT)
    if not lcd & 1:
        return bytes(indices), bytes(indices)
    base = 0x1C00 if lcd & 8 else 0x1800
    for y in range(HEIGHT):
        row = (scroll_y + y) & 255
        for x in range(WIDTH):
            col = (scroll_x + x) & 255
            tile = vram[base + (row // 8) * 32 + col // 8]
            if not lcd & 16 and tile < 128:
                tile += 256
            indices[WIDTH * y + x] = tile_pixel(vram, 16 * tile, col % 8, row % 8)
    shades = bytes(shade(palette, i) for i in range(4)) + bytes(252)
    return bytes(indices), bytes(indices.translate(shades))


def pixels(ram):
    lcd = ram[0xFF40]
    if not lcd & 128:
        return bytes(WIDTH * HEIGHT)
    if lcd & 0x20:
        raise ValueError("window is outside the snapshot profile")
    bg, plane = background(
        bytes(ram[0x8000:0xA000]), lcd & 0x19, ram[0xFF42], ram[0xFF43], ram[0xFF47]
    )
    if not lcd & 2:
        return plane
    height = 16 if lcd & 4 else 8
    out = bytearray(plane)
    for y in range(HEIGHT):
        visible = [i for i in range(0xFE00, 0xFEA0, 4) if 0 <= y + 16 - ram[i] < height][:10]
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
                        out[WIDTH * y + x] = shade(ram[0xFF49 if flags & 16 else 0xFF48], index)
    return bytes(out)


def pgm(ram):
    return b"P5\n160 144\n255\n" + bytes(255 - 85 * color for color in pixels(ram))
