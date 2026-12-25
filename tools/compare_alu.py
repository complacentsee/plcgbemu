"""Compare translated accumulator results and observable flags against PyBoy."""

from pathlib import Path
from tempfile import TemporaryDirectory

from pyboy import PyBoy

from plcgb.compiler import REGS, lower
from plcgb.decode import ALU_IMM, ALU_REG, decode
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse


def vectors():
    code = bytearray()
    expected = bytearray()
    state = Machine(pulse()).state
    for opcode in (*ALU_REG, *ALU_IMM):
        for a, b in [(0, 255), (255, 1), (128, 128), (65, 64), (0, 0)]:
            for carry in (0, 1):
                code.extend([0xAF, 0x3E, a])  # XOR A clears carry. LD A preserves it.
                if carry:
                    code.append(0x37)
                state.update(GbA=a, GbCarry=carry)
                operand = opcode & 7
                if opcode in ALU_IMM:
                    encoded = bytes([opcode, b])
                else:
                    encoded = bytes([opcode])
                    if operand == 6:
                        code.extend([0x21, 0, 0xD0, 0x36, b])
                        state.update(GbH=0xD0, GbL=0)
                        state["GbMem"][0xD000] = b
                    elif operand != 7:
                        code.extend([6 + 8 * operand, b])
                        state[REGS[operand]] = b
                code.extend(encoded)
                for action in lower(decode(cartridge(encoded), 0x150)):
                    action.run(state)
                # Reference-only instrumentation saves A and the upper bits of F.
                pos = 0xC000 + len(expected)
                code.extend(
                    [
                        0xEA,
                        pos & 255,
                        pos >> 8,
                        0xF5,
                        0xC1,
                        0x79,
                        0xE6,
                        0xF0,
                        0xEA,
                        (pos + 1) & 255,
                        (pos + 1) >> 8,
                    ]
                )
                expected.extend(
                    [
                        state["GbA"],
                        (state["GbNZ"] == 0) * 128 + state["GbCarry"] * 16 + state["GbNH"],
                    ]
                )
    code.extend(bytes.fromhex("3e 01 ea ff cf 18 fe"))
    return cartridge(code), expected


def run(folder, generate=vectors, family="accumulator"):
    rom, expected = generate()
    image = folder / "alu.gb"
    image.write_bytes(rom)
    boot = bytearray(256)
    boot[0xFC:] = bytes.fromhex("3e 01 e0 50")
    boot[:3] = bytes.fromhex("31 fe ff")
    shim = folder / "entry.bin"
    shim.write_bytes(boot)
    ref = PyBoy(str(image), window="null", bootrom=str(shim), sound_emulated=False)
    try:
        ref.set_emulation_speed(0)
        ref.tick(8, False)
        if ref.memory[0xCFFF] != 1:
            raise AssertionError("reference did not finish the diagnostic")
        got = bytes(ref.memory[0xC000 : 0xC000 + len(expected)])
        if got != expected:
            i = next(i for i, x in enumerate(got) if x != expected[i])
            raise AssertionError(
                f"case {i // 2}, byte {i % 2}: PyBoy {got[i]}, model {expected[i]}"
            )
        print(f"Matched {len(expected) // 2} {family} and flag cases")
    finally:
        ref.stop(False)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        run(Path(tmp))
