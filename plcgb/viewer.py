"""Single-session, loopback-only viewer for the offline block model."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .display import pixels
from .model import Machine
from .target import DEFAULT

PAGE = Path(__file__).with_name("viewer.html")


def server(rom, port, schedule=DEFAULT.schedule):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, mime, body, **headers):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
                "script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            for key, value in headers.items():
                self.send_header(key, str(value))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != self.server.host:
                return self.send_error(403)
            if self.path != "/":
                return self.send_error(404)
            self.respond("text/html; charset=utf-8", PAGE.read_bytes())

        def do_POST(self):
            if (
                self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
            ):
                return self.send_error(403)
            if self.path not in ("/step", "/reset") or self.headers.get("Content-Length") != "1":
                return self.send_error(400)
            data = self.rfile.read(1)
            if not data:
                return self.send_error(400)
            if self.path == "/reset":
                self.server.machine = Machine(rom, schedule)
            machine = self.server.machine
            try:
                machine.frame(data[0])
                body = pixels(machine.mem)
            except (ValueError, RuntimeError) as err:
                return self.send_error(422, str(err))
            self.respond(
                "application/octet-stream", body, Blocks=machine.blocks, Scans=machine.scans
            )

    machine = Machine(rom, schedule)
    srv = HTTPServer(("127.0.0.1", port), Handler)
    srv.host = f"127.0.0.1:{srv.server_port}"
    srv.machine = machine
    return srv


def serve(rom, port, schedule=DEFAULT.schedule):
    with server(rom, port, schedule) as srv:
        print(f"Offline model: http://{srv.host}/   Ctrl+C to stop", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
