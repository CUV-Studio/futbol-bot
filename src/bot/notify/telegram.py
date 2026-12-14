"""Avisos por Telegram con niveles y anti-spam por alert_key (máx. 1 cada N horas)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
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

    def send_preview(self, files: list[str], header: str, caption: str,
                     buttons: list[list[dict[str, str]]] | None = None,
                     reply_markup: dict[str, object] | None = None) -> int | None:
        """Vista previa: imágenes (1 foto o álbum de hasta 10) + caption completo aparte (con botones si hay).

        Devuelve el message_id del mensaje del caption (el que lleva los botones) o None si falló."""
        body_header = mask(("[DRY_RUN] " if self.dry_run else "") + header)[:1000]
        self.sent.append(("INFO", body_header))
        if not self.enabled:
            return None
        paths = [Path(f) for f in files if Path(f).is_file()][:10]
        base = f"https://api.telegram.org/bot{self.token}"
        ok = True
        try:
            if len(paths) == 1:
                with paths[0].open("rb") as fh:
                    r = self.client.post(f"{base}/sendPhoto", data={"chat_id": self.chat_id, "caption": body_header,
                                                                    "disable_notification": "true"},
                                         files={"photo": (paths[0].name, fh, "image/jpeg")}, timeout=60)
                ok = r.status_code == 200
            elif paths:
                media = [{"type": "photo", "media": f"attach://f{i}", **({"caption": body_header} if i == 0 else {})}
                         for i in range(len(paths))]
                handles = [p.open("rb") for p in paths]
                try:
                    r = self.client.post(
                        f"{base}/sendMediaGroup",
                        data={"chat_id": self.chat_id, "media": json.dumps(media), "disable_notification": "true"},
                        files={f"f{i}": (p.name, h, "image/jpeg") for i, (p, h) in enumerate(zip(paths, handles, strict=True))},
                        timeout=90,
                    )
                finally:
                    for h in handles:
                        h.close()
                ok = r.status_code == 200
            if not ok:
                log.warning("telegram (imágenes) respondió %s", r.status_code)
            payload: dict[str, object] = {
                "chat_id": self.chat_id, "text": mask("📝 Caption que se publicaría:\n\n" + caption)[:4000],
                "disable_notification": not (buttons or reply_markup), "disable_web_page_preview": True}
            if buttons:
                payload["reply_markup"] = {"inline_keyboard": buttons}
            elif reply_markup:
                payload["reply_markup"] = reply_markup
            r2 = self.client.post(f"{base}/sendMessage", json=payload)
            if not ok or r2.status_code != 200:
                return None
            return int(((r2.json() or {}).get("result") or {}).get("message_id", 0)) or None
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("telegram no disponible: %s", type(exc).__name__)
            return None
