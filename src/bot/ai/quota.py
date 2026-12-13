"""Cupo gratis de Gemini: qué modelo usar para cada tarea, cuánto se gastó hoy y cuándo parar.

[SUPUESTO, verificar en aistudio.google.com → Rate limits] Plan gratuito (dic-2026, lecturas de terceros):
gemini-3.8-flash 5 pedidos/min y 20/día; gemini-3.5-flash-lite 15/min y 500/día. Cada modelo tiene su propio
cupo y el diario se reinicia a la medianoche del Pacífico (05:00 en Paraguay). Un 429 "PerDay" no se arregla
esperando: hay que pasar al siguiente modelo. Un 429 "PerMinute" sí: se espera lo que pide Google.

El reparto divide el cupo diario de cada modelo entre redacción, clasificación y audio, para que una tarea no
se coma el cupo de las otras (ej.: muchas noticias para clasificar no dejan sin redacción a la historia del día).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

PURPOSES = ("redaccion", "clasificacion", "audio")
PACIFIC = ZoneInfo("America/Los_Angeles")

DEFAULT_MODELS: dict[str, dict[str, Any]] = {
    "gemini-3.8-flash": {"rpd": 20, "rpm": 5, "reparto": {"redaccion": 0.7, "audio": 0.3}},
    "gemini-3.5-flash-lite": {"rpd": 500, "rpm": 15,
                              "reparto": {"clasificacion": 0.5, "redaccion": 0.4, "audio": 0.1}},
}
HISTORY_DAYS = 30


def today_pacific() -> str:
    return datetime.now(UTC).astimezone(PACIFIC).date().isoformat()


def parse_429(body: str) -> tuple[bool, float]:
    """(es_diario, segundos_a_esperar) a partir del cuerpo de un 429 de Gemini.

    Diario: quotaId con PerDay/Daily, 'limit: 0' o una espera de más de 5 minutos (criterio de Gemini CLI)."""
    low = body.lower()
    wait = 0.0
    m = re.search(r'"retrydelay"\s*:\s*"([\d.]+)s"', low) or re.search(r"retry in ([\d.]+)\s*s", low)
    if m:
        try:
            wait = float(m.group(1))
        except ValueError:
            wait = 0.0
    daily = ("perday" in low or "daily" in low or "limit: 0" in low or '"quotavalue": "0"' in low
             or wait > 300)
    return daily, wait


class GeminiQuota:
    """Contador diario por modelo y tarea. Vive en state.ai_quota (persiste entre corridas)."""

    def __init__(self, cfg: dict[str, Any], store: dict[str, Any] | None = None,
                 today: Callable[[], str] = today_pacific,
                 history: list[dict[str, Any]] | None = None) -> None:
        self.store: dict[str, Any] = store if store is not None else {}
        self.history: list[dict[str, Any]] = history if history is not None else []
        self.today = today
        models: dict[str, dict[str, Any]] = {}
        raw = cfg.get("gemini_modelos") or DEFAULT_MODELS
        preferred = str(cfg.get("model_gemini", "") or "")
        if preferred and preferred not in raw:   # GEMINI_MODEL apunta a otro modelo: va primero para redacción/audio
            models[preferred] = {"rpd": int(cfg.get("gemini_rpd_default", 20)), "rpm": 5,
                                 "reparto": {"redaccion": 0.7, "audio": 0.3}}
        for mid, spec in raw.items():
            models[str(mid)] = dict(spec)
        self.models = models
        self._rollover()

    # ---- estado del día --------------------------------------------------------------
    def _rollover(self) -> None:
        day = self.today()
        if self.store.get("dia") == day:
            return
        if self.store.get("dia"):   # cierre del día anterior: queda en el historial (últimos 30)
            self.history.append(self.snapshot())
            del self.history[:-HISTORY_DAYS]
        self.store.clear()
        self.store.update({"dia": day, "usado": {}, "agotado": {}, "eventos": {}})

    def snapshot(self) -> dict[str, Any]:
        return {"dia": self.store.get("dia"), "usado": dict(self.store.get("usado", {})),
                "agotado": dict(self.store.get("agotado", {})), "eventos": dict(self.store.get("eventos", {}))}

    def used(self, model: str, purpose: str | None = None) -> int:
        self._rollover()
        per = self.store["usado"].get(model, {})
        return int(per.get(purpose, 0)) if purpose else sum(int(v) for v in per.values())

    def cap(self, model: str, purpose: str) -> int:
        spec = self.models.get(model, {})
        share = float((spec.get("reparto") or {}).get(purpose, 0))
        return int(int(spec.get("rpd", 0)) * share)

    def rpm(self, model: str) -> int:
        return int(self.models.get(model, {}).get("rpm", 5)) or 5

    def chain(self, purpose: str) -> list[str]:
        """Modelos disponibles para la tarea, en orden de preferencia (el de mejor calidad primero)."""
        self._rollover()
        out = []
        for mid in self.models:
            if self.store["agotado"].get(mid):
                continue
            if self.used(mid) >= int(self.models[mid].get("rpd", 0)):
                continue
            if self.used(mid, purpose) >= self.cap(mid, purpose):
                continue
            out.append(mid)
        return out

    def count(self, model: str, purpose: str) -> None:
        self._rollover()
        per = self.store["usado"].setdefault(model, {})
        per[purpose] = int(per.get(purpose, 0)) + 1

    def exhaust(self, model: str, reason: str) -> None:
        self._rollover()
        self.store["agotado"][model] = reason

    def event(self, name: str, n: int = 1) -> None:
        """Contadores del día: 429_minuto, 429_dia, plantilla, heuristica, cache, error."""
        self._rollover()
        ev = self.store["eventos"]
        ev[name] = int(ev.get(name, 0)) + n

    def summary_line(self) -> str:
        self._rollover()
        by_purpose = {p: sum(int(v.get(p, 0)) for v in self.store["usado"].values()) for p in PURPOSES}
        total = sum(by_purpose.values())
        cap = sum(int(s.get("rpd", 0)) for s in self.models.values())
        ev = self.store["eventos"]
        parts = [f"IA Gemini (día de Google, desde las 05:00 PY): {total}/{cap} pedidos",
                 f"redacción {by_purpose['redaccion']} · clasificación {by_purpose['clasificacion']}"
                 f" · audio {by_purpose['audio']}"]
        extra = [f"{k} {v}" for k, v in sorted(ev.items()) if v]
        if extra:
            parts.append("eventos: " + ", ".join(extra))
        if self.store["agotado"]:
            parts.append("sin cupo: " + ", ".join(sorted(self.store["agotado"])))
        return "\n  · ".join(parts)
