"""Single-session, loopback-only viewer for the model or the live CIP client."""

from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from .model import Machine
from .target import DEFAULT, Schedule

PAGE = Path(__file__).with_name("viewer.html")


@dataclass(frozen=True)
class Cartridge:
    title: str
    controls: str
    rom: bytes
    schedule: Schedule
    reset_keys: int = 0
    # Pinned offline PyBoy agreement counts. Never live telemetry.
    matches: tuple[int, int, int, int] | None = None
    reset_frames: int = 1


def library_page(games, current):
    game = games[current]
    tabs = []
    rows = []
    for slug, item in games.items():
        active = ' aria-current="page"' if slug == current else ""
        tabs.append(f'<a href="/game/{escape(slug)}"{active}>{escape(item.title)}</a>')
        if item.matches:
            cells = "".join(f"<td>{n}</td>" for n in item.matches)
            rows.append(f'<tr><th scope="row">{escape(item.title)}</th>{cells}</tr>')
    matrix = ""
    if rows:
        matrix = (
            "<details><summary>Game support matrix</summary>"
            "<p>Matches with PyBoy across 600 recorded updates per game. Gameplay compares "
            "selected game state. A pixel match requires the entire screen to agree. "
            "These are offline baselines. Physical PLC playback is untested.</p>"
            '<div class="table-wrap"><table><thead><tr><th>Game</th><th>Gameplay</th>'
            "<th>Pixels</th><th>Memory</th><th>Registers</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div></details>"
        )
    nav = f'<nav aria-label="Cartridges" data-route="/game/{escape(current)}">{"".join(tabs)}</nav>'
    page = PAGE.read_text().replace("<!--games-->", nav).replace("<!--matrix-->", matrix)
    return (
        page.replace("Offline monitor", escape(game.title)).replace(
            "<!--hint-->", escape(game.controls) + " "
        )
    ).encode()


def server(
    rom,
    port,
    schedule=DEFAULT.schedule,
    bridge=None,
    *,
    runtime=False,
    rom_aot=False,
    games=None,
    clocked=False,
    skip_idle=False,
):
    if games is not None and (not games or bridge or rom is not None):
        raise ValueError("a game library requires an offline session without a separate ROM")
    routes = {f"/game/{slug}": slug for slug in games} if games else {}
    machines = {}
    startup = {}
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
            if "Transfer-Encoding" in self.headers or self.headers.get_all(
                "Content-Length", []
            ) not in ([], ["0"]):
                return self.send_error(400)
            if games:
                slug = next(iter(games)) if self.path == "/" else routes.get(self.path)
                if slug is None:
                    return self.send_error(404)
                return self.respond("text/html; charset=utf-8", library_page(games, slug))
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
            slug = None
            if games:
                route, _, action = self.path.rpartition("/")
                slug = routes.get(route)
                if slug is None:
                    return self.send_error(404)
                self.path = "/" + action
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
                self.frame(data, slug)

        def frame(self, data, slug):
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
            key = data[0]
            if games:
                if self.path == "/reset":
                    cart = games[slug]
                    machines[slug] = Machine(
                        cart.rom,
                        cart.schedule,
                        runtime=True,
                        rom_aot=True,
                        clocked=clocked,
                        skip_idle=skip_idle,
                    )
                    startup[slug] = cart.reset_frames
                if slug not in machines:
                    return self.send_error(409, "Reset to start the cartridge")
                machine = machines[slug]
                if startup[slug] > 0:
                    key = games[slug].reset_keys
                    startup[slug] -= 1
            else:
                if self.path == "/reset":
                    self.server.machine = Machine(
                        rom,
                        schedule,
                        runtime=runtime,
                        rom_aot=rom_aot,
                        clocked=clocked,
                        skip_idle=skip_idle,
                    )
                machine = self.server.machine
            try:
                machine.frame(key)
                body = machine.pixels()
            except (ValueError, RuntimeError) as err:
                return self.send_error(422, str(err))
            self.respond(
                "application/octet-stream", body, Blocks=machine.blocks, Scans=machine.scans
            )

    machine = (
        None
        if bridge or games
        else Machine(
            rom, schedule, runtime=runtime, rom_aot=rom_aot, clocked=clocked, skip_idle=skip_idle
        )
    )
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.host = f"127.0.0.1:{srv.server_port}"
    srv.machine = machine
    return srv


def serve(
    rom,
    port,
    schedule=DEFAULT.schedule,
    bridge=None,
    *,
    runtime=False,
    rom_aot=False,
    games=None,
    clocked=False,
    skip_idle=False,
):
    with server(
        rom,
        port,
        schedule,
        bridge,
        runtime=runtime,
        rom_aot=rom_aot,
        games=games,
        clocked=clocked,
        skip_idle=skip_idle,
    ) as srv:
        source = "Live CIP" if bridge else "Offline model"
        print(f"{source}: http://{srv.host}/   Ctrl+C to stop", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
