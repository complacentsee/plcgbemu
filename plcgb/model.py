"""Execute translated blocks off-device, with the same scan and request limits."""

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
    "GbCarry": 1,
    "GbSP": 65534,
    "GbPC": ENTRY,
}
IO = {0xFF00: 48, 0xFF40: 145, 0xFF47: 252, 0xFF48: 255, 0xFF49: 255}


class Machine:
    def __init__(self, rom, schedule=DEFAULT.schedule):
        self.schedule = schedule
        self.code = compile_rom(rom)
        self.state = dict.fromkeys(SCALARS, 0)
        self.state.update(RESET)
        self.mem = bytearray(65536)
        self.mem[: len(rom)] = rom
        for address, byte in IO.items():
            self.mem[address] = byte
        self.state["GbMem"] = self.mem
        self.scans = self.blocks = 0
        self.visited = set()

    def frame(self, keys=0):
        """Run until the guest's next falling VBlank wait. First call initializes."""
        s = self.state
        if not 0 <= keys <= 255:
            raise ValueError("expected an 8-bit joypad mask")
        if s["GbFault"]:
            raise RuntimeError("fault latched")
        s.update(GbYield=0, GbKeys=keys)
        self.blocks = 0
        for scan in range(1, self.schedule.max_scans + 1):
            self.scans = scan
            for _ in range(self.schedule.blocks_per_scan):
                pc = s["GbPC"]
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
