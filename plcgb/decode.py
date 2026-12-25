"""Discover reachable basic blocks without mistaking tile data for code."""

from collections import deque
from dataclasses import dataclass

ENTRY = 0x100
MAX_BLOCK = 12
MAX_INSNS = 1024
# Pseudo-ops replace exact, side-effect-free LY polling loops.
ENTER_BLANK, LEAVE_BLANK = 0x10000, 0x10001
JP = {0xC3, 0xC2, 0xCA, 0xD2, 0xDA}
JR = {0x18, 0x20, 0x28, 0x30, 0x38}
RET = {0xC9, 0xC0, 0xC8, 0xD0, 0xD8}
CALL = 0xCD
ENDS = JP | JR | RET | {CALL, ENTER_BLANK, LEAVE_BLANK}
SIZES = {
    1: {
        0,
        0x1A,
        0x22,
        0x0B,
        0x13,
        0x23,
        0x2B,
        0x29,
        0x09,
        0x05,
        0x3D,
        0x3C,
        0x80,
        0x85,
        0x8C,
        0x95,
        0xA0,
        0xA8,
        0xAF,
        0xB1,
        0xB8,
    }
    | RET
    | (set(range(0x40, 0x80)) - {0x76}),
    2: {
        0x06,
        0x0E,
        0x16,
        0x1E,
        0x26,
        0x2E,
        0x36,
        0x3E,
        0xC6,
        0xD6,
        0xE6,
        0xF6,
        0xFE,
        0xE0,
        0xF0,
        0xCB,
    }
    | JR,
    3: {0x01, 0x11, 0x21, 0xEA, 0xFA, CALL} | JP,
}
SIZE = {op: size for size, ops in SIZES.items() for op in ops}


class Unsupported(ValueError):
    pass


@dataclass(frozen=True)
class Instruction:
    pc: int
    op: int
    arg: int
    size: int

    @property
    def end(self):
        return self.pc + self.size

    def successors(self):
        if self.op in JP | JR | {CALL}:
            yield self.arg
        if self.op not in (0xC3, 0x18, 0xC9):
            # Include CALL continuations, and the not-taken arm of a RET cc.
            yield self.end


def decode(rom, pc):
    if not ENTRY <= pc < len(rom):
        raise Unsupported(f"control flow outside cartridge program: ${pc:04X}")
    seq = rom[pc : pc + 8]
    if (
        seq[:5] == bytes.fromhex("fa 44 ff fe 90")
        and len(seq) == 8
        and seq[5] in (0xDA, 0xD2)
        and seq[6:] == pc.to_bytes(2, "little")
    ):
        return Instruction(pc, ENTER_BLANK if seq[5] == 0xDA else LEAVE_BLANK, 0, 8)
    op = rom[pc]
    size = SIZE.get(op)
    if not size or pc + size > len(rom):
        raise Unsupported(f"unsupported or truncated opcode ${op:02X} at ${pc:04X}")
    arg = int.from_bytes(rom[pc + 1 : pc + size], "little")
    if op in JR:
        arg = pc + size + int.from_bytes(rom[pc + 1 : pc + size], "little", signed=True)
    if op == 0xCB:
        if arg not in (0x37, 0x3F):
            raise Unsupported(f"unsupported CB ${arg:02X} at ${pc:04X}")
        op = 0xCB00 | arg
    if op in (0xF0, 0xE0):
        arg += 0xFF00
    return Instruction(pc, op, arg, size)


def discover(rom):
    if len(rom) != 32768 or any(rom[0x147:0x14A]) or rom[0x143] == 0xC0:
        raise Unsupported("expected a 32 KiB DMG ROM-only image without cartridge RAM")
    queue, leaders = deque([ENTRY]), {ENTRY}
    instructions, occupied = {}, set()
    while queue:
        pc = queue.popleft()
        if pc in instructions:
            continue
        ins = decode(rom, pc)
        span = range(pc, ins.end)
        if occupied.intersection(span):
            raise Unsupported(f"overlapping instructions near ${pc:04X}")
        occupied.update(span)
        instructions[pc] = ins
        if len(instructions) > MAX_INSNS:
            raise Unsupported("program exceeds the prototype instruction limit")
        for successor in ins.successors():
            queue.append(successor)
            if ins.op in ENDS:
                leaders.add(successor)
    blocks, block = {}, []
    for pc, ins in sorted(instructions.items()):
        if pc in leaders or len(block) == MAX_BLOCK:
            block = blocks[pc] = []
        block.append(ins)
    return blocks
