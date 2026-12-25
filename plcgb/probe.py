"""Original logo-free DMG test cartridge. No boot ROM or assembler needed."""


def cartridge(program, *, title=b"PLCPULSE", vblank=None):
    if not 1 <= len(program) <= 32768 - 0x150:
        raise ValueError("invalid program length")
    image = bytearray(32768)
    image[0x100:0x103] = bytes.fromhex("c3 50 01")  # JP 0150
    if not 1 <= len(title) <= 15:
        raise ValueError("expected a title of 1–15 bytes")
    image[0x134 : 0x134 + len(title)] = title
    if vblank is not None:
        image[0x40:0x43] = b"\xc3" + vblank.to_bytes(2, "little")
    image[0x150 : 0x150 + len(program)] = program
    image[0x14D] = (-sum(image[0x134:0x14D]) - 25) & 255
    image[0x14E:0x150] = (sum(image) & 65535).to_bytes(2, "big")
    return bytes(image)


def pulse():
    code = bytearray()

    def emit(hex_bytes):
        code.extend(bytes.fromhex(hex_bytes))

    def label():
        return (0x150 + len(code)).to_bytes(2, "little")

    def wait(branch):
        here = label()
        emit("fa 44 ff fe 90 " + branch)
        code.extend(here)

    wait("da")  # Wait for VBlank, then disable LCD
    emit("af ea 40 ff")
    emit("21 10 80")  # Draw one 8x8 object tile
    for row in (24, 24, 24, 255, 255, 24, 24, 24):
        emit(f"3e {row:02x} 22 22")
    emit("21 00 fe 3e 54 22 3e 54 22 3e 01 22 af 22")
    emit("3e e4 ea 47 ff ea 48 ff 3e 93 ea 40 ff")
    loop = label()
    wait("d2")  # Publish on leaving VBlank
    wait("da")
    emit("fa 00 c0 3c ea 00 c0")  # Increment WRAM heartbeat, modulo 256
    emit("3e 20 e0 00 f0 00 e6 01")  # Active-low right key
    emit("20 07 fa 01 fe 3c ea 01 fe")
    emit("f0 00 e6 02")  # Active-low left key
    emit("20 07 fa 01 fe 3d ea 01 fe")
    emit("c3")
    code.extend(loop)
    return cartridge(code)
