"""Planificador editorial: cola única, caducidad, cooldown, tope diario, reserva y horas de silencio."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .clock import Clock, parse_iso
from .state.models import QueueItem, State


@dataclass
class PlanResult:
    selected: list[QueueItem] = field(default_factory=list)
    keep: list[QueueItem] = field(default_factory=list)
    expired: list[QueueItem] = field(default_factory=list)
    duplicates: list[QueueItem] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)


def is_post_high(item: QueueItem) -> bool:
    return item.pillar == "POST_PARTIDO" and item.high


def plan(
    queue: list[QueueItem],
    state: State,
    now: datetime,
    clock: Clock,
    cfg: dict[str, Any],
    blocked_keys: set[str],
    blocked_pillars: set[str] | None = None,
) -> PlanResult:
    res = PlanResult()
    blocked_pillars = blocked_pillars or set()
    seen: set[str] = set()
    live: list[QueueItem] = []
    for item in queue:
        exp = parse_iso(item.expires_at)
        if item.dedupe_key in blocked_keys or item.dedupe_key in seen:
            res.duplicates.append(item)
            continue
        seen.add(item.dedupe_key)
        if exp is None or exp <= now:
            res.expired.append(item)
            continue
        live.append(item)

    live.sort(key=lambda i: (-i.priority_score, i.expires_at))

    cap = int(cfg.get("daily_cap", 8))
    extra_high = int(cfg.get("extra_post_high", 2))   # el resultado de un grande no se pierde por el tope
    reserve = int(cfg.get("reserve_post_high", 2))
    reserve_until = int(cfg.get("reserve_until_hour_py", 18))
    cooldown = timedelta(minutes=float(cfg.get("cooldown_minutes", 45)))
    cooldown_high = timedelta(minutes=float(cfg.get("cooldown_minutes_post_high", 10)))
    max_run = int(cfg.get("max_per_run", 1))
    max_run_high = int(cfg.get("max_per_run_post_high", 2))
    quiet = cfg.get("quiet_hours_py")
    active = cfg.get("active_hours_py")   # [inicio, fin): fuera de ese horario solo salen piezas de prioridad alta
    off_min = int(cfg.get("off_hours_min_priority", 85))

    local = clock.to_local(now)
    count = state.daily.published_count
    high_done = state.daily.published_high_post
    last = parse_iso(state.daily.last_published_at)
    in_quiet = quiet is not None and len(quiet) == 2 and int(quiet[0]) <= local.hour < int(quiet[1])
    in_off_hours = active is not None and len(active) == 2 and not int(active[0]) <= local.hour < int(active[1])
    reserve_left = max(0, reserve - high_done) if local.hour < reserve_until else 0

    for item in live:
        high = is_post_high(item)
        reason = ""
        if item.pillar in blocked_pillars:
            reason = "breaker abierto o presupuesto agotado"
        elif count >= cap and not (high and count < cap + extra_high):
            reason = "tope diario"
        elif not high and count >= cap - reserve_left:
            reason = "cupo reservado para POST_PARTIDO high"
        elif in_quiet and not high:
            reason = "horas de silencio"
        elif in_off_hours and not high and item.priority_score < off_min:
            reason = "fuera del horario activo (solo noticias grandes)"
        elif len(res.selected) >= max_run and not (
            high and all(is_post_high(s) for s in res.selected) and len(res.selected) < max_run_high
        ):
            reason = "máximo por ejecución"
        elif last is not None and now - last < (cooldown_high if high else cooldown):
            reason = "cooldown"
        if reason:
            res.reasons[item.dedupe_key] = reason
            res.keep.append(item)
            continue
        res.selected.append(item)
        count += 1
        if high:
            high_done += 1
            in_off_hours = active is not None and len(active) == 2 and not int(active[0]) <= local.hour < int(active[1])
    reserve_left = max(0, reserve_left - 1)
    return res
