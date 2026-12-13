"""Utilidades compartidas por los pilares."""

from __future__ import annotations

from ..clock import iso
from ..context import Context
from ..state.models import QueueItem
from .base import Candidate


def enqueue(ctx: Context, cand: Candidate) -> bool:
    """Agrega el candidato a la cola si no está ya (por dedupe_key). Devuelve True si se agregó."""
    if any(q.dedupe_key == cand.dedupe_key for q in ctx.state.queue) or cand.dedupe_key in ctx.state.jobs:
        return False
    ctx.state.queue.append(
        QueueItem(
            dedupe_key=cand.dedupe_key,
            pillar=cand.pillar,
            priority_score=cand.priority_score,
            expires_at=iso(cand.expires_at) or "",
            high=cand.high,
            candidate=cand.model_dump(mode="json"),
        )
    )
    return True


def queue_has_urgent(ctx: Context) -> bool:
    return any((q.pillar == "POST_PARTIDO" and q.high) or (q.pillar == "NOTICIA" and q.priority_score >= 90)
               for q in ctx.state.queue)
