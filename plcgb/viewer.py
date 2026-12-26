"""Single-session, loopback-only viewer for the model or the live CIP client."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from .display import pixels
from .model import Machine
from .target import DEFAULT

PAGE = Path(__file__).with_name("viewer.html")


def server(rom, port, schedule=DEFAULT.schedule, bridge=None, *, runtime=False, rom_aot=False):
    session_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        # Reuse the loopback socket and handler thread between button samples.
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True
        timeout = 10

        def log_message(self, *args):
            pass

        def respond(self, mime, body, **headers):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; connect-src 'self'; img-src data:; style-src 'unsafe-inline'; "
                "script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            for key, value in headers.items():
                self.send_header(key, str(value))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != self.server.host:
                return self.send_error(403)
            if (
                "Transfer-Encoding" in self.headers
                or self.headers.get_all("Content-Length", []) not in ([], ["0"])
            ):
                return self.send_error(400)
            if self.path != "/":
                return self.send_error(404)
            page = PAGE.read_bytes()
            if bridge:
                page = page.replace(b"OFFLINE MODEL", b"LIVE CIP").replace(
                    b"Offline monitor", b"Live monitor"
                )
            self.respond("text/html; charset=utf-8", page)

        def do_POST(self):
            if (
                self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
            ):
                return self.send_error(403)
            allowed = ("/step", "/reset", "/snapshot") if bridge else ("/step", "/reset")
            if (
                self.path not in allowed
                or "Transfer-Encoding" in self.headers
                or self.headers.get_all("Content-Length") != ["1"]
            ):
                return self.send_error(400)
            data = self.rfile.read(1)
            if not data:
                return self.send_error(400)
            with session_lock:
                self.frame(data)

        def frame(self, data):
            if bridge:
                key = None
                if self.path != "/snapshot":
                    if self.headers.get("If-Match") != str(bridge.headers["Command"]):
                        return self.send_error(409, "Session changed. Reload this tab.")
                    key = -1 if self.path == "/reset" else data[0]
                try:
                    image, headers = bridge.snapshot(key)
                except (ValueError, RuntimeError, OSError) as err:
                    print(f"Live display stopped. {err}", flush=True)
                    return self.send_error(503, "CIP display stopped. Check the terminal.")
                return self.respond("application/octet-stream", image, **headers)
            if self.path == "/reset":
                self.server.machine = Machine(rom, schedule, runtime=runtime, rom_aot=rom_aot)
            machine = self.server.machine
            try:
                machine.frame(data[0])
                body = pixels(machine.mem)
            except (ValueError, RuntimeError) as err:
                return self.send_error(422, str(err))
            self.respond(
                "application/octet-stream", body, Blocks=machine.blocks, Scans=machine.scans
            )

    machine = None if bridge else Machine(rom, schedule, runtime=runtime, rom_aot=rom_aot)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.host = f"127.0.0.1:{srv.server_port}"
    srv.machine = machine
    return srv


def serve(rom, port, schedule=DEFAULT.schedule, bridge=None, *, runtime=False, rom_aot=False):
    with server(rom, port, schedule, bridge, runtime=runtime, rom_aot=rom_aot) as srv:
        source = "Live CIP" if bridge else "Offline model"
        print(f"{source}: http://{srv.host}/   Ctrl+C to stop", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
