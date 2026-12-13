"""Resumen diario por Telegram (23:30 PY)."""

from __future__ import annotations

from collections import Counter

from .clock import parse_iso
from .context import Context


def build_summary(ctx: Context) -> str:
    today = ctx.clock.today_local()
    pubs = [
        r for r in ctx.store.read_published()
        if (t := parse_iso(r.get("published_at"))) is not None and ctx.clock.to_local(t).date() == today
    ]
    by_pillar = Counter(r.get("pillar") for r in pubs)
    ig_ok = sum(1 for r in pubs if r.get("ig_status") == "DONE")
    fb_ok = sum(1 for r in pubs if r.get("fb_status") == "DONE")
    reasons = Counter(d.get("reason", "")[:60] for d in ctx.state.daily.discarded)
    degraded = [n for n, f in ctx.state.feeds.items() if f.status == "degraded"]
    lines = [
        f"📊 Resumen {today.isoformat()}" + (" (DRY_RUN)" if ctx.settings.dry_run else ""),
        f"Publicaciones: {len(pubs)} (IG {ig_ok} · FB {fb_ok})",
    ]
    lines += [f"  · {p}: {n}" for p, n in by_pillar.most_common()]
    lines.append(f"Descartes: {len(ctx.state.daily.discarded)}")
    lines += [f"  · {r}: {n}" for r, n in reasons.most_common(5)]
    from . import learning
    learned = learning.summary_line(ctx)
    if learned:
        lines.append(learned)
    lines.append(f"API-Football restantes: {ctx.state.daily.apifootball_remaining}")
    from .ai import usage
    try:
        lines.append(usage.reporte(ctx.store.read_ai_usage(), today, compacto=True))
    except Exception:  # noqa: BLE001 - el resumen sale igual
        lines.append(f"IA: costo real {ctx.state.daily.anthropic_cost_usd:.3f} USD")
    if ctx.state.ai_quota.get("dia"):
        from .ai.quota import GeminiQuota
        lines.append(GeminiQuota(ctx.settings.section("ai"), ctx.state.ai_quota,
                                 history=ctx.state.ai_usage_history).summary_line())
    if ctx.stats.get("ig_quota"):
        lines.append(f"Cupo IG usado: {ctx.stats['ig_quota']}")
    if degraded:
        lines.append(f"Feeds degradados: {', '.join(degraded)}")
    if ctx.state.collab_pending:
        lines.append(f"Invitaciones de collab pendientes: {ctx.state.collab_pending}")
    from .notify import auto_approval
    if auto_approval.enabled(ctx):
        auto_approval.sync(ctx)
        lines.append(auto_approval.status_text(ctx))
    lines.append(f"En cola: {len(ctx.state.queue)}")
    return "\n".join(lines)
