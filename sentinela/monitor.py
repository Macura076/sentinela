"""Agenda as verificações e decide quando um serviço caiu ou voltou."""

import json
import logging
import threading
import time
import urllib.request
from collections.abc import Callable

from .checks import USER_AGENT, Result, check
from .config import Config, Service
from .storage import Storage

log = logging.getLogger("sentinela")

DAY = 86400
HISTORY = 60  # verificações mostradas em cada gráfico


class Monitor:
    def __init__(
        self,
        config: Config,
        storage: Storage,
        notify: Callable[[str], None] | None = None,
    ):
        self.config = config
        self.storage = storage
        self._notify = notify or self._send_webhook
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        # falhas seguidas de cada serviço: (quantidade, horário da primeira)
        self._streaks: dict[str, tuple[int, float]] = {}

    # ----- ciclo de vida -----

    def start(self) -> None:
        targets = [(self._watch, (s,)) for s in self.config.services]
        targets.append((self._prune_daily, ()))
        for target, args in targets:
            thread = threading.Thread(target=target, args=args, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        limit = max(s.timeout for s in self.config.services) + 2
        deadline = time.monotonic() + limit
        for thread in self._threads:
            thread.join(max(0, deadline - time.monotonic()))

    def _watch(self, service: Service) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.record(service, time.time(), check(service))
            except Exception:
                # um erro inesperado não pode encerrar a vigilância em silêncio
                log.exception("erro ao verificar %s", service.name)
            elapsed = time.monotonic() - started
            self._stop.wait(max(0, service.interval - elapsed))

    def _prune_daily(self) -> None:
        while not self._stop.is_set():
            self.storage.prune(time.time() - self.config.history_days * DAY)
            self._stop.wait(DAY)

    # ----- incidentes -----

    def record(self, service: Service, at: float, result: Result) -> None:
        """Guarda o resultado e abre ou fecha um incidente quando for o caso."""
        name = service.name
        self.storage.add_check(name, at, result)
        incident = self.storage.current_incident(name)

        if result.ok:
            self._streaks.pop(name, None)
            if incident:
                self.storage.close_incident(name, at)
                seconds = at - incident["started"]
                took = f"{seconds:.0f} s" if seconds < 60 else f"{seconds / 60:.0f} min"
                self._alert(f"✅ {name} voltou após {took}")
            return

        count, first = self._streaks.get(name, (0, at))
        count += 1
        self._streaks[name] = (count, first)
        if not incident and count >= self.config.failures_to_alert:
            # a queda começou na primeira falha, não na que confirmou o problema
            self.storage.open_incident(name, first, result.detail)
            self._alert(f"🔴 {name} está fora do ar: {result.detail}")

    def _alert(self, message: str) -> None:
        log.warning(message)
        try:
            self._notify(message)
        except (OSError, ValueError) as e:
            # só o tipo: a mensagem do erro poderia conter o endereço secreto
            log.error("não foi possível enviar o aviso (%s)", type(e).__name__)

    def _send_webhook(self, message: str) -> None:
        if not self.config.webhook:
            return
        request = urllib.request.Request(
            self.config.webhook,
            data=json.dumps({"content": message}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        urllib.request.urlopen(request, timeout=10).close()

    # ----- dados do painel -----

    def snapshot(self) -> dict:
        now = time.time()
        return {
            "now": now,
            "services": [self._describe(s, now) for s in self.config.services],
            "incidents": self.storage.recent_incidents(20),
        }

    def _describe(self, service: Service, now: float) -> dict:
        history = self.storage.last_checks(service.name, HISTORY)
        if not history:
            state = "aguardando"
        elif self.storage.current_incident(service.name):
            state = "fora"
        elif not history[-1]["ok"]:
            state = "instavel"
        else:
            state = "no_ar"
        return {
            "name": service.name,
            "target": service.target,
            "state": state,
            "history": history,
            **self.storage.summary(service.name, now - DAY),
        }
