"""Reporte semanal por Telegram con métricas de Instagram y Facebook (estrategia 100k, sección 7).

Métrica principal: envíos por alcance (shares / reach). Solo usa la Graph API con el token que ya tiene el bot
(gratis). Lo que no se pueda leer por falta de permisos se informa en el propio reporte con cómo pedirlo.

Permisos (Facebook Login, token de Página):
- seguidores IG: instagram_basic · seguidores FB: pages_read_engagement
- métricas por pieza de IG (alcance, envíos, guardados): instagram_manage_insights (+ instagram_basic,
  pages_read_engagement)
- envíos/reacciones/comentarios de posts de FB: pages_read_engagement · alcance de posts de FB: read_insights
[SUPUESTO] Métricas de IG Media vigentes (dic-2026): reach, shares, saved, likes, comments, views
(`impressions` está obsoleta para medios nuevos). Los datos pueden tardar hasta 48 h.
[SUPUESTO] Alcance de posts de FB: se prueba primero `post_total_media_view_unique` (reemplazo de 2025) y
después `post_impressions_unique`; si ninguna responde, el reporte sigue sin el alcance de FB.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .clock import iso, parse_iso
from .context import Context
from .publish.errors import ErrorKind, MetaError

log = logging.getLogger(__name__)
METRICS = ["reach", "shares", "saved", "likes", "comments"]
FB_REACH_METRICS = ["post_total_media_view_unique", "post_impressions_unique"]
INSIGHT_SCOPES = {"instagram_manage_insights": "alcance, envíos y guardados de Instagram",
                  "read_insights": "alcance de los posts de Facebook"}
PILLAR_NAMES = {"POST_PARTIDO": "resultados", "JORNADA": "jornada", "PREVIA": "previas", "AGENDA": "agenda",
                "NOTICIA": "noticias", "HISTORIA_DATO": "historias", "HISTORIA": "historias",
                "DATO": "datos curiosos", "DATO_CURIOSO": "datos curiosos", "LEGIONARIOS": "legionarios"}


@dataclass
class Piece:
    title: str
    pillar: str
    ig: dict[str, int] = field(default_factory=dict)
    fb: dict[str, int] = field(default_factory=dict)

    @property
    def reach(self) -> int:
        return self.ig.get("reach", 0) + self.fb.get("reach", 0)

    @property
    def shares(self) -> int:
        return self.ig.get("shares", 0) + self.fb.get("shares", 0)

    @property
    def saved(self) -> int:
        return self.ig.get("saved", 0)

    @property
    def share_rate(self) -> float:
        return self.shares / self.reach if self.reach else 0.0

    @property
    def save_rate(self) -> float:
        return self.saved / self.reach if self.reach else 0.0


@dataclass
class WeeklyData:
    start: datetime
    end: datetime
    followers: dict[str, int | None] = field(default_factory=dict)        # ig / fb
    prev_followers: dict[str, int] = field(default_factory=dict)
    pieces: list[Piece] = field(default_factory=list)
    published: int = 0
    missing_scopes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ---- lectura de la Graph API -------------------------------------------------------------
def _num(v: Any) -> int | None:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def media_insights(graph: Any, media_id: str) -> dict[str, int]:
    """Insights de un medio de IG. Lanza MetaError de permisos para que el reporte lo informe."""
    data = graph.get(f"{media_id}/insights", {"metric": ",".join(METRICS)}, context="ig.insights")
    out: dict[str, int] = {}
    for m in data.get("data", []):
        vals = m.get("values") or [{}]
        v = _num((m.get("total_value") or {}).get("value", vals[0].get("value")))
        if v is not None:
            out[str(m.get("name"))] = v
    return out


def fb_post_stats(graph: Any, post_id: str, reach_metric: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        d = graph.get(post_id, {"fields": "shares,reactions.summary(total_count).limit(0),"
                                          "comments.summary(total_count).limit(0)"}, context="fb.post")
        out["shares"] = _num((d.get("shares") or {}).get("count")) or 0
        out["reactions"] = _num(((d.get("reactions") or {}).get("summary") or {}).get("total_count")) or 0
        out["comments"] = _num(((d.get("comments") or {}).get("summary") or {}).get("total_count")) or 0
    except MetaError as exc:
        log.info("post FB %s: %s", post_id, exc)
    for metric in list(reach_metric):
        try:
            d = graph.get(f"{post_id}/insights", {"metric": metric}, context="fb.insights")
        except MetaError as exc:
            log.info("insights FB %s (%s): %s", post_id, metric, exc)
            reach_metric.remove(metric)   # no reintentar una métrica que no existe o no tiene permiso
            continue
        for m in d.get("data", []):
            v = _num(((m.get("values") or [{}])[0]).get("value"))
            if v is not None:
                out["reach"] = v
        if "reach" in out:
            break
    return out


def token_scopes(graph: Any, token: str) -> set[str] | None:
    try:
        data = graph.get("debug_token", {"input_token": token}, context="debug_token").get("data", {})
    except MetaError as exc:
        log.info("debug_token: %s", exc)
        return None
    return {str(s) for s in data.get("scopes", []) or []}


def collect(ctx: Context, graph: Any) -> WeeklyData:
    s = ctx.settings
    now = ctx.now
    wd = WeeklyData(start=now - timedelta(days=7), end=now)
    prev = ctx.state.weekly_followers or {}
    wd.prev_followers = {k: int(v) for k, v in prev.items() if k in ("ig", "fb") and isinstance(v, int)}

    scopes = token_scopes(graph, s.meta_token)
    if scopes is not None:
        wd.missing_scopes = [sc for sc in INSIGHT_SCOPES if sc not in scopes]

    ig_id, fb_id = s.secret("IG_USER_ID"), s.secret("FB_PAGE_ID")
    if ig_id:
        try:
            wd.followers["ig"] = _num(graph.get(ig_id, {"fields": "followers_count"},
                                                context="ig.user").get("followers_count"))
        except MetaError as exc:
            wd.notes.append(f"No se pudieron leer los seguidores de IG (código {exc.code}).")
    if fb_id:
        try:
            d = graph.get(fb_id, {"fields": "followers_count,fan_count"}, context="fb.page")
            wd.followers["fb"] = _num(d.get("followers_count")) or _num(d.get("fan_count"))
        except MetaError as exc:
            wd.notes.append(f"No se pudieron leer los seguidores de FB (código {exc.code}).")

    pubs = [r for r in ctx.store.read_published()
            if (r.get("ig_media_id") or r.get("fb_post_id"))
            and (t := parse_iso(r.get("published_at"))) is not None and now - t < timedelta(days=7)]
    wd.published = len(pubs)
    ig_blocked = False
    fb_reach_metrics = list(FB_REACH_METRICS)
    for r in pubs:
        piece = Piece(title=str(r.get("title") or r.get("dedupe_key") or "?"), pillar=str(r.get("pillar") or "?"))
        if r.get("ig_media_id") and not ig_blocked:
            try:
                piece.ig = media_insights(graph, str(r["ig_media_id"]))
            except MetaError as exc:
                if exc.kind in (ErrorKind.PERMISSION, ErrorKind.TOKEN):
                    ig_blocked = True
                    if "instagram_manage_insights" not in wd.missing_scopes:
                        wd.missing_scopes.insert(0, "instagram_manage_insights")
                log.info("insights IG %s: %s", r.get("ig_media_id"), exc)
        if r.get("fb_post_id"):
            piece.fb = fb_post_stats(graph, str(r["fb_post_id"]), fb_reach_metrics)
        wd.pieces.append(piece)
    return wd


# ---- armado del texto --------------------------------------------------------------------
def _fmt_n(n: int | None) -> str:
    return "?" if n is None else f"{n:,}".replace(",", ".")


def _delta(now: int | None, prev: int | None) -> str:
    if now is None or prev is None:
        return ""
    d = now - prev
    return f" ({'+' if d >= 0 else ''}{_fmt_n(d)} en la semana)"


def _pillar(p: str) -> str:
    return PILLAR_NAMES.get(p.upper(), p.lower())


def _line(p: Piece) -> str:
    title = p.title if len(p.title) <= 42 else p.title[:41] + "…"
    return (f"{title} [{_pillar(p.pillar)}] · alc {_fmt_n(p.reach)} · env {p.shares} "
            f"({p.share_rate:.1%}) · guard {p.saved}")


def recommendation(wd: WeeklyData) -> str:
    measured = [p for p in wd.pieces if p.reach > 0]
    if wd.published == 0:
        return ("Esta semana no hubo publicaciones reales. Prioridad: que salgan las primeras piezas "
                "(revisá aprobaciones pendientes y DRY_RUN).")
    if not measured:
        if "instagram_manage_insights" in wd.missing_scopes:
            return "Sin alcance no hay ranking: sumá el permiso instagram_manage_insights (ver abajo)."
        return "Todavía no hay alcance medido (Meta tarda hasta 48 h). Repetí el reporte el jueves."
    by: dict[str, list[Piece]] = defaultdict(list)
    for p in measured:
        by[p.pillar].append(p)

    def rate(ps: list[Piece], attr: str) -> float:
        reach = sum(p.reach for p in ps) or 1
        return float(sum(getattr(p, attr) for p in ps)) / reach

    ranked = sorted(by, key=lambda k: rate(by[k], "shares"), reverse=True)
    best = ranked[0]
    parts = [f"Duplicá {_pillar(best)} ({rate(by[best], 'shares'):.1%} de envíos por alcance)"]
    if len(ranked) > 1 and len(by[ranked[-1]]) >= 2 and ranked[-1] != best:
        parts.append(f"rehacé el gancho de {_pillar(ranked[-1])} (portada y primera línea, un cambio a la vez)")
    saves = max(by, key=lambda k: rate(by[k], "saved"))
    if rate(by[saves], "saved") >= 0.02 and saves != best:
        parts.append(f"{_pillar(saves)} se guarda mucho: probalo en carrusel")
    return "; ".join(parts) + "."


def format_report(wd: WeeklyData) -> str:
    lines = [f"📈 Reporte semanal Cancha Sur · {wd.start:%d/%m} al {wd.end:%d/%m}"]
    ig, fb = wd.followers.get("ig"), wd.followers.get("fb")
    lines.append(f"👥 Seguidores: IG {_fmt_n(ig)}{_delta(ig, wd.prev_followers.get('ig'))} · "
                 f"FB {_fmt_n(fb)}{_delta(fb, wd.prev_followers.get('fb'))}")
    measured = [p for p in wd.pieces if p.reach > 0]
    tot_reach = sum(p.reach for p in measured)
    tot_sh = sum(p.shares for p in wd.pieces)
    tot_sv = sum(p.saved for p in wd.pieces)
    lines.append(f"📝 Publicaciones: {wd.published} · alcance total {_fmt_n(tot_reach)} · envíos {tot_sh} · "
                 f"guardados {tot_sv}")
    if tot_reach:
        lines.append(f"⭐ Envíos por alcance (métrica nº1): {tot_sh / tot_reach:.2%}")
    if measured:
        ranked = sorted(measured, key=lambda p: (p.share_rate, p.save_rate, p.reach), reverse=True)
        top = ranked[:3]
        bottom = [p for p in ranked[::-1] if p not in top][:3]
        lines.append("\n🏆 Mejores 3 (envíos/alcance):")
        lines += [f"{i}. {_line(p)}" for i, p in enumerate(top, 1)]
        if bottom:
            lines.append("\n🔻 Peores 3:")
            lines += [f"{i}. {_line(p)}" for i, p in enumerate(bottom, 1)]
    if len(wd.pieces) > len(measured):
        lines.append(f"\n({len(wd.pieces) - len(measured)} piezas sin alcance todavía; Meta tarda hasta 48 h)")
    lines.append(f"\n💡 Para esta semana: {recommendation(wd)}")
    if wd.missing_scopes:
        falta = "; ".join(f"{sc} ({INSIGHT_SCOPES[sc]})" for sc in wd.missing_scopes)
        lines.append(f"\n🔑 Falta permiso: {falta}. Gratis: generá un token corto en el Explorador de la "
                     "Graph API sumando ese permiso y corré el workflow meta-setup (README, sección 3b).")
    lines += [f"ℹ️ {n}" for n in wd.notes]
    return "\n".join(lines)


def save_followers(ctx: Context, wd: WeeklyData) -> None:
    snap: dict[str, Any] = {k: v for k, v in wd.followers.items() if v is not None}
    if snap:
        snap["at"] = iso(wd.end)
        ctx.state.weekly_followers = snap


def weekly_report(ctx: Context, graph: Any = None, save: bool = True) -> str:
    s = ctx.settings
    if not s.meta_token:
        return "📈 Reporte semanal: no hay token de Meta configurado." + gasto_semana(ctx)
    if graph is None:
        from .publish.graph import GraphClient
        graph = GraphClient(s.meta_token, str(s.get("meta", "graph_version", "v24.0")))
    wd = collect(ctx, graph)
    if save:
        save_followers(ctx, wd)
    return format_report(wd) + gasto_semana(ctx)


def gasto_semana(ctx: Context) -> str:
    """Sección de gasto de IA por tipo de pieza (últimos 7 días) para el reporte semanal."""
    from .ai import usage
    try:
        recs = ctx.store.read_ai_usage()
        hoy = ctx.clock.today_local()
        semana = usage.por_dia(recs, hoy - timedelta(days=6), hoy)
        return "\n\n" + "\n".join(usage.bloque("🤖 Gasto de IA, últimos 7 días", semana))
    except Exception:  # noqa: BLE001 - el reporte sale igual
        log.exception("sección de gasto de IA falló")
        return ""


def sample_report(now: datetime) -> str:
    """Reporte con datos inventados para ver el formato antes de tener publicaciones."""
    data = [("Olimpia campeón del Clausura", "POST_PARTIDO", 5400, 210, 95), ("Almirón y su primer gol", "LEGIONARIOS",
             3100, 140, 60), ("Paraguay 2010: los penales", "HISTORIA_DATO", 2800, 90, 160),
            ("Previa Cerro vs Libertad", "PREVIA", 1900, 22, 10), ("Mercado: rumor en Brasil", "NOTICIA", 2600, 18, 4),
            ("¿Sabías que…? Arsenal invicto", "HISTORIA_DATO", 1500, 31, 70), ("Agenda del finde", "AGENDA", 900, 3, 12)]
    pieces = [Piece(t, p, ig={"reach": r, "shares": sh, "saved": sv}) for t, p, r, sh, sv in data]
    wd = WeeklyData(start=now - timedelta(days=7), end=now, followers={"ig": 1240, "fb": 860},
                    prev_followers={"ig": 1050, "fb": 830}, pieces=pieces, published=len(pieces))
    return "[MUESTRA con datos inventados]\n" + format_report(wd)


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
