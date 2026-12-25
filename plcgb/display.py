"""Offline DMG snapshot viewer. No timing, window, raster effects or sound."""

WIDTH, HEIGHT = 160, 144


def tile_pixel(ram, base, x, y):
    p = base + 2 * y
    bit = 7 - x
    return ((ram[p] >> bit) & 1) | (((ram[p + 1] >> bit) & 1) << 1)


def shade(palette, index):
    return (palette >> (index * 2)) & 3


def pixels(ram):
    lcd = ram[0xFF40]
    out = bytearray(WIDTH * HEIGHT)
    if not lcd & 128:
        return bytes(out)
    if lcd & 0x24:
        raise ValueError("window and tall sprites are outside the snapshot profile")
    base = 0x9C00 if lcd & 8 else 0x9800
    for y in range(HEIGHT):
        bg = bytearray(WIDTH)
        if lcd & 1:
            row = (ram[0xFF42] + y) & 255
            for x in range(WIDTH):
                col = (ram[0xFF43] + x) & 255
                tile = ram[base + (row // 8) * 32 + col // 8]
                if not lcd & 16 and tile < 128:
                    tile += 256
                bg[x] = tile_pixel(ram, 0x8000 + 16 * tile, col % 8, row % 8)
                out[WIDTH * y + x] = shade(ram[0xFF47], bg[x])
        if not lcd & 2:
            continue
        visible = [i for i in range(0xFE00, 0xFEA0, 4) if 0 <= y + 16 - ram[i] < 8][:10]
        claimed = set()
        for i in sorted(visible, key=lambda i: ram[i + 1]):
            sy, sx, tile, flags = ram[i : i + 4]
            dy = y + 16 - sy
            for x in range(max(0, sx - 8), min(sx, WIDTH)):
                if x in claimed:
                    continue
                dx = x + 8 - sx
                index = tile_pixel(
                    ram,
                    0x8000 + tile * 16,
                    7 - dx if flags & 32 else dx,
                    7 - dy if flags & 64 else dy,
                )
                if index:
                    claimed.add(x)
                    if not flags & 128 or not bg[x]:
                        out[WIDTH * y + x] = shade(ram[0xFF49 if flags & 16 else 0xFF48], index)
    return bytes(out)


def pgm(ram):
    return b"P5\n160 144\n255\n" + bytes(255 - 85 * color for color in pixels(ram))
