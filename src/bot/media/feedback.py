"""Aprendizaje de imágenes con las respuestas de Telegram.

Cada pieza guarda de dónde salió su portada (Job.visual_source: propia, partido, persona, club, bosquejo).
Al aprobarla o rechazarla, se suma a State.visual_feedback:
- "ok": aprobadas.
- "foto": rechazadas con motivo "foto" (la imagen no convenció).
- "otro": rechazadas por otro motivo (diseño, texto, tema): no cuentan contra la fuente.
Una fuente con al menos `min_n` respuestas y más de `max_rate` de rechazos por la foto se saltea y el bot pasa a la
siguiente (la cascada termina siempre en el bosquejo con escudos, que nunca se saltea). Las fotos cargadas a mano
tampoco se saltean.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..state.models import Job, State

log = logging.getLogger(__name__)

NEVER_AVOID = {"propia", "bosquejo", ""}
REASONS = {
    "foto": ("foto", "imagen", "fondo", "📷"),
    "diseno": ("diseño", "diseno", "plantilla", "colores", "letra", "🎨"),
    "texto": ("texto", "titulo", "título", "redaccion", "redacción", "error", "dato", "✍"),
    "tema": ("tema", "noticia", "interesa", "repetida", "vieja", "🗑"),
}


def parse_reason(text: str) -> str:
    low = (text or "").lower()
    for reason, words in REASONS.items():
        if any(w in low for w in words):
            return reason
    return ""


def record(state: State, job: Job) -> None:
    """Suma la decisión de una pieza a las estadísticas de su fuente de imagen (una sola vez por pieza)."""
    src = job.visual_source or ""
    if not src or job.approval not in ("APPROVED", "REJECTED"):
        return
    stats = state.visual_feedback.setdefault(src, {"ok": 0, "foto": 0, "otro": 0})
    if job.approval == "APPROVED":
        stats["ok"] = stats.get("ok", 0) + 1
    elif job.reject_reason == "foto":
        stats["foto"] = stats.get("foto", 0) + 1
    else:
        stats["otro"] = stats.get("otro", 0) + 1
    log.info("feedback de imagen %s: %s", src, stats)


def change_reason(state: State, job: Job, reason: str) -> None:
    """El motivo llega después del ❌: mueve la pieza de "otro" a "foto" si corresponde."""
    src = job.visual_source or ""
    old = job.reject_reason
    job.reject_reason = reason
    if not src or job.approval != "REJECTED" or old == reason:
        return
    stats = state.visual_feedback.setdefault(src, {"ok": 0, "foto": 0, "otro": 0})
    if reason == "foto" and old != "foto":
        stats["otro"] = max(0, stats.get("otro", 0) - 1)
        stats["foto"] = stats.get("foto", 0) + 1
    elif old == "foto" and reason != "foto":
        stats["foto"] = max(0, stats.get("foto", 0) - 1)
        stats["otro"] = stats.get("otro", 0) + 1


def avoided(state: State, min_n: int = 4, max_rate: float = 0.6) -> set[str]:
    out: set[str] = set()
    for src, st in state.visual_feedback.items():
        if src in NEVER_AVOID:
            continue
        n = st.get("ok", 0) + st.get("foto", 0)
        if n >= min_n and st.get("foto", 0) / n > max_rate:
            out.add(src)
    return out
