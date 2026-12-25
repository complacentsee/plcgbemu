"""Compare DAA for all A/N/H/C combinations, including stack flag packing."""

from pathlib import Path
from tempfile import TemporaryDirectory

from plcgb.compiler import lower
from plcgb.decode import Instruction
from plcgb.model import Machine
from plcgb.probe import cartridge, pulse
from tools.compare_alu import run


def vectors(subtract):
    code = bytearray.fromhex("21 00 c0")
    expected = bytearray()
    m = Machine(pulse())
    # Push BC, pop AF, adjust, push AF, pop BC. The unused bits in F
    # must be discarded. HL points to the output buffer in the reference.
    ops = bytes.fromhex("c5 f1 27 f5 c1")
    actions = [act for op in ops for act in lower(Instruction(0x150, op, 0, 1))]
    for a in range(256):
        for flags in range(4):
            f = (subtract << 6) | (flags << 4) | 0x8F
            code.extend([1, f, a, *ops, 0x78, 0x22, 0x79, 0x22])
            m.state.update(GbB=a, GbC=f)
            for action in actions:
                action.run(m.state)
            expected.extend([m.state["GbB"], m.state["GbC"]])
    code.extend(bytes.fromhex("3e 01 ea ff cf 18 fe"))
    return cartridge(code), expected


if __name__ == "__main__":
    for n in (0, 1):
        with TemporaryDirectory() as tmp:
            run(Path(tmp), lambda n=n: vectors(n), f"DAA N={n}")
