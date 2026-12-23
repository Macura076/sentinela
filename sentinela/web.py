"""Servidor do painel: uma página e um endpoint JSON, ambos só de leitura."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from .monitor import Monitor

CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'"


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    # no Windows, SO_REUSEADDR deixaria dois programas usarem a mesma porta
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, address: tuple[str, int], monitor: Monitor):
        self.monitor = monitor
        self.page = files(__package__).joinpath("painel.html").read_bytes()
        super().__init__(address, PanelHandler)


class PanelHandler(BaseHTTPRequestHandler):
    server: PanelServer

    def do_GET(self) -> None:
        path = self.path.partition("?")[0]
        if path == "/":
            self._send(200, "text/html", self.server.page)
        elif path == "/api/status":
            body = json.dumps(self.server.monitor.snapshot(), ensure_ascii=False)
            self._send(200, "application/json", body.encode())
        else:
            self._send(404, "text/plain", "não encontrado".encode())

    def _send(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass  # o painel se atualiza sozinho e encheria o terminal
