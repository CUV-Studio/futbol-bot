"""Circuit breakers por pilar y por destino (§10.3)."""

from __future__ import annotations

from datetime import datetime, timedelta

from .clock import iso, parse_iso
from .context import Context
from .state.models import Breaker


def _get(ctx: Context, name: str) -> Breaker:
    return ctx.state.circuit_breakers.setdefault(name, Breaker())


def is_open(ctx: Context, name: str, now: datetime | None = None) -> bool:
    b = ctx.state.circuit_breakers.get(name)
    if b is None or not b.open_until:
        return False
    until = parse_iso(b.open_until)
    return until is not None and (now or ctx.now) < until


def success(ctx: Context, name: str) -> None:
    b = _get(ctx, name)
    b.consecutive_failures = 0


def failure(ctx: Context, name: str, reason: str) -> None:
    cfg = ctx.settings.section("breakers")
    b = _get(ctx, name)
    b.consecutive_failures += 1
    if b.consecutive_failures < int(cfg.get("failures_to_open", 3)):
        return
    now = ctx.now
    if b.opens_date_py != ctx.today_py:
        b.opens_today, b.opens_date_py = 0, ctx.today_py
    b.opens_today += 1
    b.consecutive_failures = 0
    if b.opens_today >= int(cfg.get("max_opens_per_day", 3)):
        tomorrow = ctx.clock.local_at(ctx.clock.today_local() + timedelta(days=1), "00:00")
        b.open_until = iso(tomorrow)
        ctx.notifier.send("CRITICAL", f"Breaker {name} abierto hasta mañana (3 aperturas hoy). Último error: {reason}",
                          state=ctx.state, alert_key=f"breaker_day:{name}", now=now)
    else:
        b.open_until = iso(now + timedelta(hours=float(cfg.get("open_hours", 2))))
        ctx.notifier.send("WARN", f"Breaker {name} abierto 2 h tras 3 fallos seguidos. Último error: {reason}",
                          state=ctx.state, alert_key=f"breaker:{name}", now=now)
