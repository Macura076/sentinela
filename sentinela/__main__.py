"""Linha de comando."""

import argparse
import logging
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .checks import check
from .config import Config, ConfigError, load
from .demo import demo_config
from .monitor import Monitor
from .storage import Storage
from .web import PanelServer


def run_check(config: Config) -> int:
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(check, config.services))
    width = max(len(s.name) for s in config.services)
    for service, r in zip(config.services, results):
        print(f"{'OK   ' if r.ok else 'FALHA'}  {service.name:<{width}}  {r.ms:6.0f} ms  {r.detail}")
    return 0 if all(r.ok for r in results) else 1


def run_monitor(config: Config, host: str, port: int) -> int:
    storage = Storage(config.database)
    monitor = Monitor(config, storage)
    try:
        server = PanelServer((host, port), monitor)
    except OSError as e:
        storage.close()
        print(f"sentinela: não foi possível usar {host}:{port}: {e}", file=sys.stderr)
        return 2
    monitor.start()
    print(f"Painel em http://{host}:{port}  (Ctrl+C para sair)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Encerrando...")
    finally:
        server.server_close()
        monitor.stop()
        storage.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    # no Windows, a saída redirecionada pode não aceitar acentos e emojis
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    parser = argparse.ArgumentParser(prog="sentinela", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="monitora e abre o painel")
    once = commands.add_parser("check", help="verifica uma vez; sai com 1 se algo falhar")
    demo = commands.add_parser("demo", help="painel com serviços simulados")
    for p in (run, once):
        p.add_argument("-c", "--config", type=Path, default=Path("config.toml"))
    for p in (run, demo):
        p.add_argument("--host", default="127.0.0.1", help="padrão: só este computador")
        p.add_argument("--porta", type=int, default=8080)
    args = parser.parse_args(argv)

    if args.command == "demo":
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            return run_monitor(demo_config(Path(folder)), args.host, args.porta)
    try:
        config = load(args.config)
    except ConfigError as e:
        print(f"sentinela: {e}", file=sys.stderr)
        return 2
    if args.command == "check":
        return run_check(config)
    return run_monitor(config, args.host, args.porta)


if __name__ == "__main__":
    sys.exit(main())
