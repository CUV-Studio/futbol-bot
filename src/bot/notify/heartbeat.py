"""Ping a un servicio de heartbeat (p. ej. healthchecks.io) al final de cada ejecución."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)


def ping(url: str, fail: bool = False) -> None:
    if not url:
        return
    target = url.rstrip("/") + ("/fail" if fail else "")
    try:
        httpx.get(target, timeout=10)
    except httpx.HTTPError as exc:
        log.warning("heartbeat falló: %s", type(exc).__name__)
