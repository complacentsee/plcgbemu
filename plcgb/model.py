"""Execute translated blocks off-device, with the same scan and request limits."""

from . import cycle, romcode, timer
from . import runtime as engine
from .compiler import SCALARS, compile_rom
from .decode import ENTRY
from .target import DEFAULT

RESET = {
    "GbA": 1,
    "GbB": 0,
    "GbC": 19,
    "GbD": 0,
    "GbE": 216,
    "GbH": 1,
    "GbL": 77,
    "GbSP": 65534,
    "GbPC": ENTRY,
}
IO = {0xFF00: 0, 0xFF40: 145, 0xFF47: 252, 0xFF48: 255, 0xFF49: 255}


def reset_registers(checksum):
    # On DMG the final header addition leaves H and C set together.
    return dict(RESET, GbNH=32 if checksum else 0, GbCarry=int(bool(checksum)))


class Machine:
    def __init__(
        self,
        rom,
        schedule=DEFAULT.schedule,
        *,
        eager_flags=False,
        runtime=False,
        rom_aot=False,
        clocked=False,
        skip_idle=False,
        clock_blocks=(),
        clock_visits=None,
    ):
        if clock_blocks and not (clocked and skip_idle and rom_aot):
            raise ValueError("clocked blocks require clocked ROM-AOT with idle skipping")
        if skip_idle and not clocked:
            raise ValueError("idle skipping requires clocked execution")
        self.clocked = clocked
        if clocked and not runtime:
            raise ValueError("clocked execution requires runtime mode")
        if rom_aot and not runtime:
            raise ValueError("ROM translation requires runtime mode")
        self.schedule = schedule
        rom = bytes(rom)
        self.runtime = runtime
        if runtime:
            engine.validate(rom, clocked=clocked)
            self.code = {}
        else:
            self.code = compile_rom(rom, eager_flags=eager_flags)
        self.state = dict.fromkeys(SCALARS, 0)
        self.state.update(reset_registers(rom[0x14D]))
        if runtime:
            self.state.update(dict.fromkeys(engine.TAGS, 0))
            if clocked:
                self.state.update(dict.fromkeys(cycle.TAGS, 0))
                if skip_idle:
                    self.state.update(cycle.coverage_tables(), GbSampleKeys=-1, GbCover=-1)
                self.state.update(cycle.tables(rom, rom_aot), GbRaster=[0] * 432)
                from .cycle_eval import compile_step

                banked = len(rom) == 65536
                blocks = ()
                if clock_blocks:
                    from .clockcode import link

                    blocks = link(rom, clock_blocks, self.state, visits=clock_visits)
                self.cycle_step = compile_step(rom_aot, skip_idle, banked, blocks)
                self.actions = cycle.step(rom_aot, skip_idle, banked, blocks)
            elif rom_aot:
                image = romcode.compile_image(rom)
                self.state.update(image.tables())
                self.actions = image.step()
            else:
                self.actions = engine.step()
        self.state.update(dict.fromkeys(timer.TAGS, 0))
        if clocked:
            self.state.update(cycle.RESET)
        self.mem = bytearray(65536)
        self.mem[:32768] = rom[:32768]
        self.state.update(GbRom=rom, GbOffset=0)
        for address, byte in (IO | cycle.IO if clocked else IO).items():
            self.mem[address] = byte
        self.state["GbMem"] = self.mem
        self.scans = self.blocks = 0
        self.visited = set()

    def pixels(self):
        from .display import pixels, scanlines

        if self.clocked:
            return scanlines(self.mem, self.state["GbRaster"])
        return pixels(self.mem)

    def frame(self, keys=0, *, on_step=None):
        """Run until the guest's next frame boundary. First call initializes."""
        s = self.state
        if not 0 <= keys <= 255:
            raise ValueError("expected an 8-bit joypad mask")
        if s["GbFault"]:
            raise RuntimeError("fault latched")
        s.update(GbYield=0, GbKeys=keys)
        self.blocks = 0
        if self.runtime:
            return self._run_dynamic(on_step)
        for scan in range(1, self.schedule.max_scans + 1):
            self.scans = scan
            for _ in range(self.schedule.blocks_per_scan):
                pc = s["GbPC"]
                if 0x4000 <= pc < 0x8000:
                    pc += s["GbOffset"]
                elif pc >= 0x8000:
                    s["GbFault"] = 1
                    raise RuntimeError(f"fault 1 in block ${pc:04X}")
                self.visited.add(pc)
                self.blocks += 1
                if pc not in self.code:
                    s["GbFault"] = 1
                else:
                    for action in self.code[pc]:
                        action.run(s)
                if s["GbFault"]:
                    raise RuntimeError(f"fault {s['GbFault']} in block ${pc:04X}")
                if s["GbYield"]:
                    return
        s["GbFault"] = 5
        raise RuntimeError("frame scan limit exceeded")

    def _run_dynamic(self, on_step):
        state = self.state
        actions = self.actions
        for scan in range(1, self.schedule.max_scans + 1):
            self.scans = scan
            for _ in range(self.schedule.blocks_per_scan):
                self.blocks += 1
                for _ in range(engine.BATCH):
                    if on_step is not None:
                        on_step(state)
                    pc = state["GbPC"]
                    if not self.clocked or not state["GbWait"]:
                        self.instruction_pc = pc
                        self.visited.add(pc)
                    if self.clocked:
                        self.cycle_step(state)
                    else:
                        for action in actions:
                            action.run(state)
                    if state["GbFault"]:
                        raise RuntimeError(
                            f"fault {state['GbFault']} at ${self.instruction_pc:04X}"
                        )
                    if state["GbYield"]:
                        return
        state["GbFault"] = 5
        raise RuntimeError("runtime scan limit exceeded")
