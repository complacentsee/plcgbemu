"""Execute translated blocks off-device, with the same scan and request limits."""

from . import romcode, timer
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
        self, rom, schedule=DEFAULT.schedule, *, eager_flags=False, runtime=False, rom_aot=False
    ):
        if rom_aot and not runtime:
            raise ValueError("ROM translation requires runtime mode")
        self.schedule = schedule
        rom = bytes(rom)
        self.runtime = runtime
        if runtime:
            engine.validate(rom)
            self.code = {}
        else:
            self.code = compile_rom(rom, eager_flags=eager_flags)
        self.state = dict.fromkeys(SCALARS, 0)
        self.state.update(reset_registers(rom[0x14D]))
        if runtime:
            self.state.update(dict.fromkeys(engine.TAGS, 0))
            if rom_aot:
                image = romcode.compile_image(rom)
                self.state.update(image.tables())
                self.actions = image.step()
            else:
                self.actions = engine.step()
        self.state.update(dict.fromkeys(timer.TAGS, 0))
        self.mem = bytearray(65536)
        self.mem[:32768] = rom[:32768]
        self.state.update(GbRom=rom, GbOffset=0)
        for address, byte in IO.items():
            self.mem[address] = byte
        self.state["GbMem"] = self.mem
        self.scans = self.blocks = 0
        self.visited = set()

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
                    self.visited.add(pc)
                    for action in actions:
                        action.run(state)
                    if state["GbFault"]:
                        raise RuntimeError(f"fault {state['GbFault']} at ${pc:04X}")
                    if state["GbYield"]:
                        return
        state["GbFault"] = 5
        raise RuntimeError("runtime scan limit exceeded")
