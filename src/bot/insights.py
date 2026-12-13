"""Reporte semanal por Telegram con métricas de Instagram (estrategia 100k, sección 7).

Métrica principal: envíos por alcance (shares / reach) por pilar.
[SUPUESTO] Nombres de métricas de IG Media Insights vigentes: reach, saved, shares, likes, comments,
total_interactions. Si Meta cambia alguno, el reporte lo omite y sigue.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import timedelta
from typing import Any

from .clock import parse_iso
from .context import Context
from .publish.errors import MetaError

log = logging.getLogger(__name__)
METRICS = ["reach", "saved", "shares", "likes", "comments"]


def media_insights(ctx: Context, media_id: str) -> dict[str, int]:
    assert ctx.ig is not None
    out: dict[str, int] = {}
    try:
        data = ctx.ig.g.get(f"{media_id}/insights", {"metric": ",".join(METRICS)}, context="ig.insights")
    except MetaError as exc:
        log.info("insights %s: %s", media_id, exc)
        return out
    for m in data.get("data", []):
        vals = m.get("values") or [{}]
        v = m.get("total_value", {}).get("value", vals[0].get("value", 0))
        if isinstance(v, int | float):
            out[str(m.get("name"))] = int(v)
    return out


def weekly_report(ctx: Context) -> str:
    now = ctx.now
    pubs = [r for r in ctx.store.read_published()
            if r.get("ig_media_id") and (t := parse_iso(r.get("published_at"))) and now - t < timedelta(days=7)]
    lines = [f"📈 Reporte semanal ({len(pubs)} publicaciones en IG)"]
    if not pubs or ctx.ig is None:
        lines.append("Sin datos de Instagram esta semana.")
        return "\n".join(lines)
    by: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    best: list[tuple[float, str, dict[str, int]]] = []
    for r in pubs:
        ins = media_insights(ctx, str(r["ig_media_id"]))
        if not ins:
            continue
        p = str(r.get("pillar"))
        by[p]["n"] += 1
        for k, v in ins.items():
            by[p][k] += v
        if ins.get("reach"):
            best.append((ins.get("shares", 0) / ins["reach"], str(r.get("title", "")), ins))
    for p, agg in sorted(by.items(), key=lambda kv: -kv[1].get("reach", 0)):
        reach = agg.get("reach", 0) or 1
        lines.append(f"• {p} ({agg['n']}): alcance {agg.get('reach', 0)} · envíos/alcance "
                     f"{agg.get('shares', 0) / reach:.1%} · guardados/alcance {agg.get('saved', 0) / reach:.1%}")
    best.sort(reverse=True)
    if best:
        lines.append(f"🏆 Más enviado: {best[0][1][:60]} ({best[0][0]:.1%})")
        lines.append(f"🔻 Menos enviado: {best[-1][1][:60]} ({best[-1][0]:.1%})")
    lines.append("Regla: duplicar el formato con más envíos y rehacer el peor (un cambio a la vez).")
    return "\n".join(lines)


def effective_cap(ctx: Context, cfg: dict[str, Any]) -> int:
    """Tope diario con calentamiento de cuenta nueva: 3 → 5 → 8 solo en días de partido."""
    base = int(cfg.get("daily_cap", 8))
    ramp = cfg.get("cap_ramp") or []
    launch = ctx.settings.env.get("LAUNCH_DATE") or ctx.state.first_live_date_py
    if not ramp or not launch or ctx.settings.dry_run:
        days = 0 if not ctx.settings.dry_run else 10_000
    else:
        from datetime import date
        days = (ctx.clock.today_local() - date.fromisoformat(launch)).days
    cap = base
    for step in sorted(ramp, key=lambda s: int(s["from_day"])):
        if days >= int(step["from_day"]):
            cap = int(step["cap"])
    match_after = int(cfg.get("match_day_cap_after_day", 14))
    match_day = any(f.date_py == ctx.today_py and f.priority == "high" for f in ctx.state.fixtures.values())
    if match_day and days >= match_after:
        cap = base
    return min(cap, base) if ramp else base
