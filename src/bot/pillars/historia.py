"""Pilar D: historias y curiosidades desde el banco curado config/historias.yaml (sin datos inventados)."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from ..context import Context
from .base import Candidate
from .common import enqueue, queue_has_urgent

log = logging.getLogger(__name__)


def _blocked(last: str | None, today: date, days: int) -> bool:
    if not last:
        return False
    try:
        return (today - date.fromisoformat(last)).days < days
    except ValueError:
        return False


def pick_topic(ctx: Context) -> dict[str, Any] | None:
    cfg = ctx.settings.section("historia")
    today = ctx.clock.today_local()
    mmdd = today.strftime("%m-%d")
    options = []
    for h in ctx.settings.historias:
        if not h.get("verified") or not h.get("facts"):
            continue
        if f"HIST:{h['topic_key']}:{ctx.today_py}" in ctx.state.jobs:
            continue   # ya se armó hoy (pendiente, rechazada o publicada)
        if _blocked(ctx.state.topics.get(h["topic_key"]), today, int(cfg.get("topic_block_days", 60))):
            continue
        if h.get("entity") and _blocked(ctx.state.entities.get(h["entity"]), today, int(cfg.get("entity_block_days", 14))):
            continue
        options.append(h)
    if not options:
        return None
    # primero las efemérides de hoy, después la que hace más tiempo que no sale
    options.sort(key=lambda h: (h.get("on_this_day") != mmdd, ctx.state.topics.get(h["topic_key"], "")))
    return options[0]


def historia_candidate(ctx: Context, slot_task: str, slot_hhmm: str) -> int:
    cfg = ctx.settings.section("historia")
    if queue_has_urgent(ctx):
        log.info("slot %s saltado: hay contenido urgente", slot_task)
        return 0
    if not ctx.ai_budget_ok():
        log.info("slot %s saltado: presupuesto de IA agotado", slot_task)
        return 0
    topic = pick_topic(ctx)
    if topic is None:
        ctx.notifier.send("WARN", "El banco de historias (config/historias.yaml) está agotado o bloqueado: "
                          "agregá temas verificados.", state=ctx.state, alert_key="historias_agotadas", now=ctx.now)
        return 0
    window = int(ctx.settings.get("schedule", "historia_window_minutes", 90))
    start = ctx.clock.local_at(ctx.clock.today_local(), slot_hhmm)
    expires = start + timedelta(minutes=window)
    facts = list(topic["facts"])
    n_slides = max(int(cfg.get("min_slides", 4)), min(int(cfg.get("max_slides", 6)), len(facts) + 1))
    cand = Candidate(
        dedupe_key=f"HIST:{topic['topic_key']}:{ctx.today_py}",
        pillar="HISTORIA_DATO",
        priority_score=int(ctx.settings.get("planner", "priority", {}).get("HISTORIA_DATO", 40)),
        expires_at=expires,
        title=str(topic.get("title", topic["topic_key"])),
        topic_key=str(topic["topic_key"]),
        entity=topic.get("entity"),
        template="historia",
        data={"tema": topic.get("title"), "facts": facts, "fuente": topic.get("source"),
              "foto": topic.get("foto"), "equipo": topic.get("equipo"), "entity": topic.get("entity")},
        n_slides=n_slides,
    )
    return 1 if enqueue(ctx, cand) else 0
