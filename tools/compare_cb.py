"""Compare each CB encoding with PyBoy using a generated diagnostic ROM."""

from pathlib import Path
from tempfile import TemporaryDirectory

from plcgb.compiler import REGS, lower
from plcgb.decode import Instruction
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from tools.compare_alu import run


def vectors():
    expected = bytearray()
    code = bytearray()
    state = Machine(pulse()).state
    for op in range(256):
        reg = op & 7
        # Seed all four combinations of Z and C independently of the operand.
        for operand, z, carry in (
            (0, True, 0),
            (0x81, False, 1),
            (0x7E, False, 0),
            (0xFF, True, 1),
        ):
            code.extend([0xAF])  # XOR A
            if not z:
                code.append(0x3C)  # INC A
            if carry:
                code.append(0x37)
            state.update(GbNH=0, GbCarry=carry, GbNZ=int(not z), GbFault=0)
            if reg == 6:
                state.update(GbH=0xD0, GbL=0)
                state["GbMem"][0xD000] = operand
                code.extend([0x21, 0, 0xD0, 0x36, operand])
            else:
                state[REGS[reg]] = operand
                code.extend([0x06 + 8 * reg, operand])
            code.extend([0xCB, op, 0x78 + reg])  # CB op, then LD A, operand
            for action in lower(Instruction(0x150, 0xCB00 | op, op, 2)):
                action.run(state)
            value = state[REGS[reg]] if reg != 6 else state["GbMem"][0xD000]
            pos = 0xC000 + len(expected)
            # Store A, then snapshot the flags with reference-only instructions.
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
                [value, (state["GbNZ"] == 0) * 128 + state["GbCarry"] * 16 + state["GbNH"]]
            )
    code.extend(bytes.fromhex("3e 01 ea ff cf 18 fe"))
    return cartridge(code), expected


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        run(Path(tmp), vectors, "CB")
