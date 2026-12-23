"""Leitura e validação do arquivo de configuração."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class ConfigError(Exception):
    """Problema na configuração, com mensagem pronta para mostrar ao usuário."""


@dataclass(frozen=True)
class Service:
    name: str
    kind: str  # "http" ou "tcp"
    interval: float
    timeout: float
    url: str = ""
    status: int = 200
    contains: str = ""
    host: str = ""
    port: int = 0

    @property
    def target(self) -> str:
        return self.url if self.kind == "http" else f"{self.host}:{self.port}"


@dataclass(frozen=True)
class Config:
    services: tuple[Service, ...]
    failures_to_alert: int = 3
    history_days: int = 30
    database: Path = Path("sentinela.db")
    webhook: str = ""


def _take(table: dict, key: str, kind: type, default, where: str):
    """Remove `key` da tabela conferindo o tipo; default=None torna obrigatória."""
    value = table.pop(key, default)
    if value is None:
        raise ConfigError(f"{where}: falta '{key}'")
    # bool é subclasse de int: "porta = true" não pode passar por número
    accepted = (int, float) if kind is float else kind
    if isinstance(value, bool) or not isinstance(value, accepted):
        raise ConfigError(f"{where}: valor inválido em '{key}': {value!r}")
    if kind in (int, float) and not 0 < value < float("inf"):
        raise ConfigError(f"{where}: '{key}' deve ser maior que zero")
    return value


def _reject_unknown(table: dict, where: str) -> None:
    if table:
        raise ConfigError(f"{where}: opção desconhecida '{next(iter(table))}'")


def _http_url(url: str, where: str) -> str:
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname
        parts.port  # levanta ValueError se a porta for inválida
    except ValueError:
        valid = False
    if not valid or any(c.isspace() for c in url):
        raise ConfigError(f"{where}: endereço inválido")
    return url


def _service(raw: dict, number: int, interval: float, timeout: float) -> Service:
    name = _take(raw, "nome", str, None, f"serviço {number}")
    where = f"serviço '{name}'"
    kind = _take(raw, "tipo", str, "http", where)
    common = {
        "name": name,
        "kind": kind,
        "interval": _take(raw, "intervalo", float, interval, where),
        "timeout": _take(raw, "timeout", float, timeout, where),
    }
    if kind == "http":
        service = Service(
            **common,
            url=_http_url(_take(raw, "url", str, None, where), where),
            status=_take(raw, "status", int, 200, where),
            contains=_take(raw, "contem", str, "", where),
        )
    elif kind == "tcp":
        service = Service(
            **common,
            host=_take(raw, "host", str, None, where),
            port=_take(raw, "porta", int, None, where),
        )
        if service.port > 65535:
            raise ConfigError(f"{where}: porta fora do intervalo")
    else:
        raise ConfigError(f"{where}: tipo deve ser 'http' ou 'tcp'")
    _reject_unknown(raw, where)
    return service


def parse(data: dict, base: Path = Path(".")) -> Config:
    data = dict(data)
    where = "configuração"
    interval = _take(data, "intervalo", float, 30, where)
    timeout = _take(data, "timeout", float, 5, where)
    raw_services = data.pop("servico", [])
    if not isinstance(raw_services, list) or not raw_services:
        raise ConfigError(f"{where}: defina pelo menos um [[servico]]")

    services = tuple(
        _service(dict(raw), i, interval, timeout)
        for i, raw in enumerate(raw_services, 1)
    )
    names = [s.name for s in services]
    for name in names:
        if names.count(name) > 1:
            raise ConfigError(f"{where}: há dois serviços chamados '{name}'")

    webhook = _take(data, "webhook", str, "", where)
    webhook = os.environ.get("SENTINELA_WEBHOOK") or webhook
    config = Config(
        services=services,
        failures_to_alert=_take(data, "falhas_para_alerta", int, 3, where),
        history_days=_take(data, "dias_historico", int, 30, where),
        database=base / _take(data, "banco", str, "sentinela.db", where),
        webhook=_http_url(webhook, "webhook") if webhook else "",
    )
    _reject_unknown(data, where)
    return config


def load(path: Path) -> Config:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f"arquivo não encontrado: {path}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None
    return parse(data, path.parent)
