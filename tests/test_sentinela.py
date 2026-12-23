import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from sentinela.checks import Result, check
from sentinela.config import Config, ConfigError, Service, load, parse
from sentinela.monitor import Monitor
from sentinela.storage import Storage
from sentinela.web import PanelServer

OK = Result(True, 10, "HTTP 200")
FAIL = Result(False, 10, "HTTP 500, esperado 200")
SITE = Service("site", "http", 30, 5, url="http://x")


class Target(BaseHTTPRequestHandler):
    """/<código> responde com aquele código; /lento demora; POST guarda o corpo."""

    received: list[dict] = []
    release = threading.Event()

    def do_GET(self):
        if self.path == "/lento":
            self.release.wait(5)
            return
        body = "olá mundo".encode()
        self.send_response(int(self.path[1:]))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        self.received.append(json.loads(self.rfile.read(size)))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def serve(test, server):
    thread = threading.Thread(target=server.serve_forever)
    thread.start()

    def stop():
        server.shutdown()
        thread.join()
        server.server_close()

    test.addCleanup(stop)
    return f"http://127.0.0.1:{server.server_port}"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CheckTests(unittest.TestCase):
    def setUp(self):
        Target.release.clear()
        self.base = serve(self, ThreadingHTTPServer(("127.0.0.1", 0), Target))
        self.addCleanup(Target.release.set)

    def http(self, path, **kw):
        return check(Service("s", "http", 30, kw.pop("timeout", 5), url=self.base + path, **kw))

    def test_http(self):
        self.assertTrue(self.http("/200").ok)
        self.assertEqual(self.http("/500").detail, "HTTP 500, esperado 200")
        self.assertTrue(self.http("/404", status=404).ok)

    def test_text(self):
        self.assertTrue(self.http("/200", contains="olá").ok)
        self.assertFalse(self.http("/200", contains="tchau").ok)

    def test_timeout(self):
        self.assertEqual(self.http("/lento", timeout=0.2).detail, "tempo esgotado")

    def test_tcp(self):
        port = int(self.base.rpartition(":")[2])
        self.assertTrue(check(Service("s", "tcp", 30, 2, host="127.0.0.1", port=port)).ok)
        self.assertFalse(check(Service("s", "tcp", 30, 1, host="127.0.0.1", port=free_port())).ok)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.storage = Storage(":memory:")
        self.addCleanup(self.storage.close)
        self.messages = []

    def monitor(self):
        return Monitor(Config((SITE,), failures_to_alert=3), self.storage, self.messages.append)

    def feed(self, monitor, *results, start=0):
        for i, result in enumerate(results):
            monitor.record(SITE, start + i * 60, result)

    def test_isolated_failures_do_not_alert(self):
        self.feed(self.monitor(), FAIL, FAIL, OK, FAIL, FAIL, OK)
        self.assertEqual(self.messages, [])
        self.assertEqual(self.storage.recent_incidents(9), [])

    def test_outage_alerts_once_and_recovers(self):
        self.feed(self.monitor(), OK, FAIL, FAIL, FAIL, FAIL, OK, OK)
        self.assertEqual(len(self.messages), 2)
        self.assertIn("fora do ar", self.messages[0])
        self.assertIn("voltou após 4 min", self.messages[1])
        [incident] = self.storage.recent_incidents(9)
        self.assertEqual((incident["started"], incident["ended"]), (60, 300))

    def test_restart_during_outage_does_not_alert_again(self):
        self.feed(self.monitor(), FAIL, FAIL, FAIL)
        self.feed(self.monitor(), FAIL, FAIL, FAIL, OK, start=600)
        self.assertEqual(len(self.messages), 2)
        self.assertEqual(len(self.storage.recent_incidents(9)), 1)

    def test_alert_failure_does_not_stop_monitoring(self):
        broken = mock.Mock(side_effect=OSError("sem rede"))
        monitor = Monitor(Config((SITE,), failures_to_alert=1), self.storage, broken)
        with self.assertLogs("sentinela"):
            self.feed(monitor, FAIL, OK)
        self.assertEqual(broken.call_count, 2)

    def test_webhook(self):
        Target.received.clear()
        base = serve(self, ThreadingHTTPServer(("127.0.0.1", 0), Target))
        config = Config((SITE,), failures_to_alert=1, webhook=base + "/aviso")
        with self.assertLogs("sentinela"):
            self.feed(Monitor(config, self.storage), FAIL)
        self.assertIn("site está fora do ar", Target.received[0]["content"])

    def test_summary(self):
        for i in range(1, 101):
            self.storage.add_check("site", i, Result(True, i, ""))
        self.assertEqual(self.storage.summary("site", 0), {"uptime": 100, "p95": 95})
        self.storage.add_check("site", 200, Result(False, 9999, ""))
        self.assertEqual(self.storage.summary("site", 200), {"uptime": 0, "p95": None})
        self.assertEqual(self.storage.summary("nada", 0), {"uptime": None, "p95": None})

    def test_prune(self):
        self.feed(self.monitor(), OK, OK, OK)
        self.assertEqual(self.storage.prune(60), 1)

    def test_threads_run_and_stop(self):
        monitor = self.monitor()
        done = threading.Event()
        with mock.patch("sentinela.monitor.check", side_effect=lambda s: (done.set(), OK)[1]):
            monitor.start()
            self.assertTrue(done.wait(5))
            monitor.stop()
        self.assertFalse(any(t.is_alive() for t in monitor._threads))


class WebTests(unittest.TestCase):
    def test_panel(self):
        storage = Storage(":memory:")
        self.addCleanup(storage.close)
        monitor = Monitor(Config((SITE,)), storage, lambda m: None)
        base = serve(self, PanelServer(("127.0.0.1", 0), monitor))

        def status():
            with urllib.request.urlopen(base + "/api/status") as r:
                return json.load(r)["services"][0]["state"]

        self.assertEqual(status(), "aguardando")
        for result, expected in [(OK, "no_ar"), (FAIL, "instavel"), (FAIL, "instavel"),
                                 (FAIL, "fora"), (OK, "no_ar")]:
            monitor.record(SITE, 1000 + len(storage.last_checks("site", 99)), result)
            self.assertEqual(status(), expected)
        with urllib.request.urlopen(base) as r:
            self.assertIn(b"Sentinela", r.read())
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(base + "/../config.toml")
        self.assertEqual(caught.exception.code, 404)
        caught.exception.close()


@mock.patch.dict(os.environ, {"SENTINELA_WEBHOOK": ""})
class ConfigTests(unittest.TestCase):
    def test_example_is_valid(self):
        config = load(Path(__file__).parent.parent / "config.exemplo.toml")
        self.assertEqual([s.kind for s in config.services], ["http", "http", "tcp"])
        self.assertEqual([s.interval for s in config.services], [30, 120, 30])

    def test_errors(self):
        good = {"nome": "a", "url": "http://a"}
        cases = {
            "pelo menos um": {},
            "falta 'url'": {"servico": [{"nome": "a"}]},
            "endereço inválido": {"servico": [{"nome": "a", "url": "file:///etc/passwd"}]},
            "opção desconhecida 'intervlo'": {"servico": [{**good, "intervlo": 5}]},
            "maior que zero": {"servico": [{**good, "intervalo": 0}]},
            "valor inválido": {"servico": [{**good, "status": True}]},
            "dois serviços": {"servico": [good, good]},
            "tipo deve ser": {"servico": [{**good, "tipo": "icmp"}]},
            "porta fora": {"servico": [{"nome": "a", "tipo": "tcp", "host": "h", "porta": 70000}]},
        }
        for message, data in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ConfigError, message):
                parse(data)

    def test_broken_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "c.toml"
            with self.assertRaisesRegex(ConfigError, "não encontrado"):
                load(path)
            path.write_text("isto não é toml", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load(path)


if __name__ == "__main__":
    unittest.main()
