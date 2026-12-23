"""Histórico em SQLite."""

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from .checks import Result

SCHEMA = """
CREATE TABLE IF NOT EXISTS checks (
    service TEXT NOT NULL,
    at      REAL NOT NULL,
    ok      INTEGER NOT NULL,
    ms      REAL NOT NULL,
    detail  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS checks_service_at ON checks (service, at);
CREATE TABLE IF NOT EXISTS incidents (
    id      INTEGER PRIMARY KEY,
    service TEXT NOT NULL,
    started REAL NOT NULL,
    ended   REAL,
    reason  TEXT NOT NULL
);
-- no máximo um incidente aberto por serviço
CREATE UNIQUE INDEX IF NOT EXISTS one_open_incident
    ON incidents (service) WHERE ended IS NULL;
"""


class Storage:
    """Uma conexão compartilhada entre as threads, protegida por um lock."""

    def __init__(self, path: Path | str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _write(self, sql: str, args: tuple) -> int:
        with self._lock, self._db:
            return self._db.execute(sql, args).rowcount

    def _read(self, sql: str, args: tuple) -> list[dict]:
        with self._lock, closing(self._db.execute(sql, args)) as cursor:
            return [dict(row) for row in cursor]

    def add_check(self, service: str, at: float, result: Result) -> None:
        self._write(
            "INSERT INTO checks VALUES (?, ?, ?, ?, ?)",
            (service, at, result.ok, result.ms, result.detail),
        )

    def last_checks(self, service: str, limit: int) -> list[dict]:
        """As verificações mais recentes, da mais antiga para a mais nova."""
        rows = self._read(
            "SELECT at, ok, ms, detail FROM checks WHERE service = ? "
            "ORDER BY at DESC LIMIT ?",
            (service, limit),
        )
        return [{**r, "ok": bool(r["ok"])} for r in reversed(rows)]

    def summary(self, service: str, since: float) -> dict:
        """Disponibilidade (%) e p95 da latência (ms); None quando não há dados."""
        rows = self._read(
            "SELECT ok, ms FROM checks WHERE service = ? AND at >= ?", (service, since)
        )
        latencies = sorted(r["ms"] for r in rows if r["ok"])
        # posto mais próximo: menor valor com pelo menos 95% das amostras até ele
        rank = -(-95 * len(latencies) // 100)
        return {
            "uptime": 100 * len(latencies) / len(rows) if rows else None,
            "p95": latencies[rank - 1] if latencies else None,
        }

    def open_incident(self, service: str, started: float, reason: str) -> None:
        self._write(
            "INSERT INTO incidents (service, started, reason) VALUES (?, ?, ?)",
            (service, started, reason),
        )

    def close_incident(self, service: str, ended: float) -> None:
        self._write(
            "UPDATE incidents SET ended = ? WHERE service = ? AND ended IS NULL",
            (ended, service),
        )

    def current_incident(self, service: str) -> dict | None:
        rows = self._read(
            "SELECT * FROM incidents WHERE service = ? AND ended IS NULL", (service,)
        )
        return rows[0] if rows else None

    def recent_incidents(self, limit: int) -> list[dict]:
        return self._read(
            "SELECT * FROM incidents ORDER BY started DESC LIMIT ?", (limit,)
        )

    def prune(self, before: float) -> int:
        return self._write("DELETE FROM checks WHERE at < ?", (before,))
