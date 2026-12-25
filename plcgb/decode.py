"""Discover reachable basic blocks without mistaking tile data for code."""

from collections import deque
from dataclasses import dataclass

ENTRY = 0x100
BANK = 0x4000
MAX_BLOCK = 12
MAX_INSNS = 1024
# Pseudo-ops replace exact, side-effect-free LY polling loops.
ENTER_BLANK, LEAVE_BLANK = 0x10000, 0x10001
HALT, RETI, VBLANK, TIMER = 0x76, 0xD9, 0x40, 0x50
# An HRAM subroutine is only eligible if the runtime bytes match this
# LDH [DMA],A / LD A,40 / DEC A / JR NZ,-3 / RET sequence.
DMA_STUB = bytes.fromhex("e0 46 3e 28 3d 20 fd c9")
JP = {0xC3, 0xC2, 0xCA, 0xD2, 0xDA}
JR = {0x18, 0x20, 0x28, 0x30, 0x38}
RET = {RETI, 0xC9, 0xC0, 0xC8, 0xD0, 0xD8}
CALL = 0xCD
CALLS = {CALL, 0xC4, 0xCC, 0xD4, 0xDC}
RST = set(range(0xC7, 0x100, 8))
ENDS = JP | JR | RET | CALLS | RST | {ENTER_BLANK, LEAVE_BLANK, HALT}
PUSH = {0xC5, 0xD5, 0xE5}
POP = {0xC1, 0xD1, 0xE1}
PAIR_INDIRECT = {0x02, 0x0A, 0x12, 0x1A, 0x22, 0x2A, 0x32, 0x3A}
PAIR_STEP = {0x03, 0x0B, 0x13, 0x1B, 0x23, 0x2B}
ROTATE_A = {0x07, 0x0F, 0x17, 0x1F}
# The same three-bit operation field selects the accumulator ALU family.
ALU_REG = range(0x80, 0xC0)
ALU_IMM = range(0xC6, 0x100, 8)
SIZES = {
    1: {0, 0x09, 0x19, 0x29, 0x39, 0x27, 0xF1, 0xF5, 0x2F, 0x37, 0x3F, 0xF3, 0xFB, HALT}
    | RST
    | PUSH
    | POP
    | PAIR_INDIRECT
    | PAIR_STEP
    | ROTATE_A
    | set(range(0x04, 0x40, 8))  # INC r8
    | set(range(0x05, 0x40, 8))  # DEC r8
    | set(ALU_REG)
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
        0xE0,
        0xF0,
        0xCB,
    }
    | set(ALU_IMM)
    | JR,
    3: {0x01, 0x11, 0x21, 0x31, 0xEA, 0xFA} | JP | CALLS,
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

    @property
    def dma_call(self):
        return self.op in CALLS and 0xFF80 <= self.arg <= 0xFFFF - len(DMA_STUB)

    def successors(self):
        if self.op == HALT:
            yield VBLANK
        elif self.op in JP | JR | CALLS | RST and not self.dma_call:
            yield self.arg
        if self.op not in (0xC3, 0x18, 0xC9, RETI):
            # Include CALL continuations, and the not-taken arm of a RET cc.
            yield self.end


def decode(rom, pc):
    if not (ENTRY <= pc < len(rom) or 0 <= pc < VBLANK + 8 or TIMER <= pc < TIMER + 8):
        raise Unsupported(f"control flow outside cartridge program: ${pc:04X}")
    # Assemble the idiom from decoded instructions so absolute and short
    # addressing, and JP/JR back edges, use exactly the same checks.
    load = single(rom, pc)
    if (
        load.op in (0xFA, 0xF0)
        and load.arg == 0xFF44
        and rom[load.end : load.end + 2] == b"\xfe\x90"
    ):
        branch = single(rom, load.end + 2)
        if branch.arg == pc and branch.op in (0xDA, 0xD2, 0x38, 0x30):
            op = ENTER_BLANK if branch.op in (0xDA, 0x38) else LEAVE_BLANK
            return Instruction(pc, op, 0, branch.end - pc)
    return load


def single(rom, pc):
    if pc >= len(rom):
        raise Unsupported(f"truncated instruction at ${pc:04X}")
    op = rom[pc]
    size = SIZE.get(op)
    if not size or pc + size > len(rom):
        raise Unsupported(f"unsupported or truncated opcode ${op:02X} at ${pc:04X}")
    arg = int.from_bytes(rom[pc + 1 : pc + size], "little")
    if op in RST:
        arg = op & 0x38
    if op in JR:
        arg = pc + size + int.from_bytes(rom[pc + 1 : pc + size], "little", signed=True)
    if op == 0xCB:
        op = 0xCB00 | arg
    if op in (0xF0, 0xE0):
        arg += 0xFF00
    return Instruction(pc, op, arg, size)


def compare_returns(block):
    """CP n / RET Z pairs, optionally ending in CP n / RET."""
    return (
        len(block) >= 2
        and len(block) % 2 == 0
        and all(i.op == 0xFE for i in block[::2])
        and all(i.op == 0xC8 for i in block[1:-1:2])
        and block[-1].op in (0xC8, 0xC9)
    )


def discover(rom, *, combine=True):
    if len(rom) not in (32768, 65536):
        raise Unsupported(f"expected a 32 or 64 KiB image, got {len(rom)} bytes")
    banked = len(rom) == 65536
    if rom[0x143] == 0xC0:
        raise Unsupported("color-only cartridge")
    expected = (1, 1, 0) if banked else (0, 0, 0)
    for offset, field in enumerate(("cartridge type", "ROM size", "cartridge RAM"), 0x147):
        if rom[offset] != expected[offset - 0x147]:
            raise Unsupported(f"unsupported {field} code ${rom[offset]:02X} at ${offset:04X}")
    # Keys are physical ROM offsets. Instruction operands and guest return
    # addresses stay logical. A fixed-bank entry must decode in every bank.
    views = [rom[:BANK] + rom[b : b + BANK] for b in range(BANK, len(rom), BANK)]
    queue, leaders = deque([ENTRY]), {ENTRY}
    instructions, occupied = {}, set()
    protected = {ENTRY, VBLANK, TIMER}
    timed = False
    while queue:
        pc = queue.popleft()
        if pc in instructions:
            continue
        offset = max(0, pc // BANK - 1) * BANK
        ins = decode(views[offset // BANK], pc - offset)
        if banked and ins.pc < BANK < ins.end:
            raise Unsupported("instruction crosses a bank boundary")
        if pc < ENTRY and ins.op in (HALT, LEAVE_BLANK):
            raise Unsupported("frame boundaries must be outside interrupt vectors")
        if ins.op == HALT:
            # The next request resumes at HALT without replaying its prefix.
            leaders.add(pc)
            if not any(rom[VBLANK : VBLANK + 8]):
                raise Unsupported(f"HALT $76 at ${pc:04X} needs a VBlank handler")
        if not timed and ins.op in (0xE0, 0xEA) and ins.arg == 0xFF07:
            timed = True
            queue.append(TIMER)
            leaders.add(TIMER)
        if pc < ENTRY and ins.end > (pc & ~7) + 8:
            if pc < VBLANK:
                raise Unsupported("instruction crosses a restart vector")
            raise Unsupported("instruction crosses the interrupt vector")
        span = range(pc, pc + ins.size)
        if occupied.intersection(span):
            raise Unsupported(f"overlapping instructions near ${pc:04X}")
        occupied.update(span)
        instructions[pc] = ins
        if len(instructions) > MAX_INSNS:
            raise Unsupported("program exceeds the prototype instruction limit")
        for successor in ins.successors():
            if not 0 <= successor < 2 * BANK:
                raise Unsupported(f"control flow outside cartridge program: ${successor:04X}")
            targets = (successor,)
            if banked and successor >= BANK:
                targets = (successor + offset,) if pc >= BANK else range(successor, len(rom), BANK)
            for target in targets:
                queue.append(target)
                if ins.op in ENDS or (banked and ins.pc < BANK <= successor):
                    leaders.add(target)
                    if ins.op != 0xC8 or (banked and ins.pc < BANK <= successor):
                        protected.add(target)
    if TIMER in instructions and not timed:
        raise Unsupported("timer vector requires direct TAC configuration")
    operations = {ins.op for ins in instructions.values()}
    if HALT in operations and LEAVE_BLANK in operations:
        raise Unsupported("cannot mix HALT and end-of-VBlank polling boundaries")
    if HALT not in operations and (timed or operations.intersection({0xFB, RETI})):
        raise Unsupported("interrupts require a reachable HALT boundary")
    blocks, block = {}, []
    for pc, ins in sorted(instructions.items()):
        if pc in leaders or len(block) == MAX_BLOCK:
            block = blocks[pc] = []
        block.append(ins)
    if combine:
        # Only a RET Z fallthrough can enter the interior of a group. Keep
        # branch destinations and CALL continuations independently dispatchable.
        for pc in list(blocks):
            block = blocks.get(pc)
            if not block or not compare_returns(block):
                continue
            while block[-1].op == 0xC8 and len(block) + 2 <= MAX_BLOCK:
                nxt = pc + block[-1].end - block[0].pc
                pair = blocks.get(nxt, [])
                if nxt in protected or len(pair) != 2 or not compare_returns(pair):
                    break
                block.extend(blocks.pop(nxt))
    return blocks
