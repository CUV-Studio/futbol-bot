"""Avisos por Telegram con niveles y anti-spam por alert_key (máx. 1 cada N horas)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Literal

import httpx

from ..clock import iso, parse_iso
from ..logging_setup import mask
from ..state.models import State

log = logging.getLogger(__name__)
Level = Literal["INFO", "WARN", "CRITICAL"]


class Notifier:
    def __init__(
        self,
        token: str,
        chat_id: str,
        dedupe_hours: float = 6,
        client: httpx.Client | None = None,
        dry_run: bool = False,
    ) -> None:
        self.token = token
        self.chat_id = chat_id
        self.dedupe = timedelta(hours=dedupe_hours)
        self.client = client or httpx.Client(timeout=15)
        self.dry_run = dry_run
        self.sent: list[tuple[Level, str]] = []   # útil en tests y para el resumen

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(
        self,
        level: Level,
        text: str,
        *,
        state: State | None = None,
        alert_key: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        if alert_key and state is not None and now is not None:
            last = parse_iso(state.alerts.get(alert_key))
            if last is not None and now - last < self.dedupe:
                log.info("alerta %s suprimida (anti-spam)", alert_key)
                return False
            state.alerts[alert_key] = iso(now) or ""
        prefix = {"INFO": "", "WARN": "⚠️ ", "CRITICAL": "🚨 "}[level]
        if self.dry_run:
            prefix = "[DRY_RUN] " + prefix
        body = mask(prefix + text)[:4000]
        self.sent.append((level, body))
        log.info("telegram %s: %s", level, body[:200])
        if not self.enabled:
            return False
        try:
            r = self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": body,
                    "disable_notification": level == "INFO",
                    "disable_web_page_preview": True,
                },
            )
            if r.status_code != 200:
                log.warning("telegram respondió %s", r.status_code)
                return False
            return True
        except httpx.HTTPError as exc:
            log.warning("telegram no disponible: %s", type(exc).__name__)
            return False
