"""Serviços locais simulados, para ver o painel funcionando sem configurar nada."""

import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import Config, Service


class _Fake(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        status = 200
        if self.path == "/loja":
            time.sleep(random.uniform(0.02, 0.06))
        elif self.path == "/api":
            time.sleep(random.choice([0.03, 0.05, 0.08, 0.2]))
        elif self.path == "/pagamentos" and time.time() % 40 > 28:
            status = 503  # fica fora do ar 12 s a cada 40 s
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args) -> None:
        pass


def demo_config(folder: Path) -> Config:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Fake)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    def http(name: str, path: str) -> Service:
        return Service(name, "http", interval=1, timeout=2, url=base + path)

    return Config(
        services=(
            http("Loja (simulada)", "/loja"),
            http("API (simulada)", "/api"),
            http("Pagamentos (simulado)", "/pagamentos"),
            Service("Banco de dados (simulado)", "tcp", 1, 2,
                    host="127.0.0.1", port=server.server_port),
        ),
        database=folder / "demo.db",
    )
