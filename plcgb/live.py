"""Local transport to the Go CIP client. The PLC owns the guest machine."""

import base64
import json
import subprocess
from pathlib import Path
from time import monotonic

from .display import pixels, scanlines

# Concatenation order in live/video.go. Neither ROM nor WRAM goes to the browser.
DISPLAY = (
    (0x8000, 0xA000),
    (0xFE00, 0xFEA0),
    (0xFF40, 0xFF41),
    (0xFF42, 0xFF44),
    (0xFF47, 0xFF4A),
)


def unpack(video):
    raw = base64.b64decode(video, validate=True)
    size = sum(b - a for a, b in DISPLAY)
    window = len(raw) >= size and raw[size - 6] & 0x20
    if len(raw) != size + (2 if window else 0):
        raise ValueError("incomplete display image")
    memory = bytearray(65536)
    offset = 0
    for start, end in DISPLAY:
        memory[start:end] = raw[offset : offset + end - start]
        offset += end - start
    if window:
        memory[0xFF4A:0xFF4C] = raw[size:]
    return memory


class Bridge:
    def __init__(
        self, controller, slot, rom, executable, *, fast_cip=False, data_table=False, buffered=False, clocked=False
    ):
        if len(rom) not in (32768, 65536) or not controller or not 0 <= slot <= 255:
            raise ValueError("live mode needs a controller, a valid slot and a 32 or 64 KiB ROM")
        if not executable.is_file():
            raise ValueError(
                "build the CIP client first with (cd live && go build -o ../build/live .)"
            )
        print("Checking the controller and cartridge over CIP…", flush=True)
        self.clocked = clocked
        self.buffered = buffered
        self._video = None
        self.proc = subprocess.Popen(
            [Path(executable).resolve(), "-controller", controller, "-slot", str(slot), "-stream"]
            + (["-mbc1"] if len(rom) == 65536 else [])
            + (["-fast-cip"] if fast_cip else [])
            + (["-data-table"] if data_table else [])
            + (["-clocked"] if clocked else [])
            + (["-buffered"] if buffered else []),
            # Let the parent turn Ctrl+C into EOF so the Go client can
            # release its registered table before disconnecting.
            start_new_session=data_table or buffered,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self.exchange(rom)
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        finally:
            self.proc.stdout.close()

    def exchange(self, request):
        start = monotonic()
        self.proc.stdin.write(request)
        self.proc.stdin.flush()
        data = self.proc.stdout.readline()
        if not data:
            raise RuntimeError("CIP client stopped. Check the terminal before reconnecting.")
        elapsed = round((monotonic() - start) * 1_000_000)
        packet = json.loads(data)
        # Many updates advance the guest clock or rewrite identical display
        # bytes. Reuse the render only on an exact display match. Telemetry
        # and the next input still advance independently of pixel changes.
        video = packet["Video"]
        if not video or not isinstance(video, str):
            raise ValueError("missing display image")
        raster = packet.get("Raster") if self.clocked else None
        if self.clocked and not isinstance(raster, list):
            raise ValueError("missing scanline record")
        if (video, raster) != self._video:
            memory = unpack(video)
            self.image = scanlines(memory, raster) if self.clocked else pixels(memory)
            self._video = video, raster
        self.headers = {
            k: packet[k]
            for k in ("Command", "Blocks", "Scans", "FrameUs", "Changes", "Requests", "Full")
        }
        if self.buffered:
            self.headers["Buffered"] = True
        self.headers["LinkUs"] = elapsed

    def snapshot(self, key=None):
        if self.proc.poll() is not None:
            raise RuntimeError("CIP link closed. Check the terminal before reconnecting.")
        if key is not None:
            self.exchange(f"{key}\n".encode("ascii"))
        return self.image, self.headers
