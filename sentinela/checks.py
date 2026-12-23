"""As verificações em si: uma chamada, um resultado."""

import http.client
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import __version__
from .config import Service

USER_AGENT = f"sentinela/{__version__}"
MAX_BODY = 1024 * 1024  # só o primeiro 1 MiB é examinado por `contem`


@dataclass(frozen=True)
class Result:
    ok: bool
    ms: float
    detail: str


def _check_http(service: Service) -> tuple[bool, str]:
    request = urllib.request.Request(service.url, headers={"User-Agent": USER_AGENT})
    try:
        response = urllib.request.urlopen(request, timeout=service.timeout)
    except urllib.error.HTTPError as e:
        response = e  # 4xx e 5xx também são respostas, e podem ser as esperadas
    with response:
        if response.status != service.status:
            return False, f"HTTP {response.status}, esperado {service.status}"
        if service.contains:
            body = response.read(MAX_BODY).decode("utf-8", "replace")
            if service.contains not in body:
                return False, "texto esperado não encontrado"
        return True, f"HTTP {response.status}"


def _check_tcp(service: Service) -> tuple[bool, str]:
    with socket.create_connection((service.host, service.port), service.timeout):
        return True, "porta aberta"


def _explain(error: Exception) -> str:
    if isinstance(error, urllib.error.URLError) and isinstance(error.reason, Exception):
        error = error.reason
    if isinstance(error, TimeoutError):
        return "tempo esgotado"
    if isinstance(error, ConnectionRefusedError):
        return "conexão recusada"
    if isinstance(error, socket.gaierror):
        return "endereço não encontrado (DNS)"
    if isinstance(error, ssl.SSLCertVerificationError):
        return f"certificado inválido: {error.verify_message}"
    return str(error) or type(error).__name__


def check(service: Service) -> Result:
    start = time.perf_counter()
    try:
        ok, detail = (_check_http if service.kind == "http" else _check_tcp)(service)
    except (OSError, http.client.HTTPException, ValueError) as e:
        ok, detail = False, _explain(e)
    return Result(ok, (time.perf_counter() - start) * 1000, detail)
