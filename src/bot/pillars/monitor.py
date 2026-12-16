"""Skill de monitoreo del fútbol paraguayo: el bot mira los medios por su cuenta y propone piezas.

Tres pasadas por día (settings.schedule.monitor_slots). En cada una lee los titulares recientes de cada club
(config/paraguay.yaml, fuentes públicas y gratis), agrupa por club y tema (fichajes, polémica, rendimiento, club) y
propone como máximo `max_propuestas_por_dia` piezas. Un tema es «caliente» si lo cuentan al menos `min_fuentes`
medios distintos. Cada pieza usa SOLO esos titulares con el medio citado (nada inventado), nunca se publica sola
(siempre ✅/❌ en Telegram) y no toca el tope diario de resultados: prioridad normal.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

from ..context import Context
from ..sources import monitor
from . import alerta as alerta_mod
from . import calendario, pedido
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)
PREFIX = "MONITOR:"


def proposals_today(ctx: Context) -> int:
    day = ctx.clock.to_local(ctx.now).strftime("%Y%m%d")
    keys = [*ctx.state.jobs.keys(), *(q.dedupe_key for q in ctx.state.queue)]
    return sum(1 for k in keys if k.startswith(PREFIX) and k.endswith(f":{day}"))


def purgar_ruido(ctx: Context) -> int:
    """Baja de la cola las propuestas del monitoreo que el filtro anti-ruido hoy no dejaría pasar (policía, clima…)."""
    n = 0
    for item in list(ctx.state.queue):
        if not item.dedupe_key.startswith(PREFIX):
            continue
        d = (item.candidate or {}).get("data") or {}
        textos = [str((item.candidate or {}).get("title", "")), str(d.get("tema", "")), *[str(f) for f in d.get("facts") or []]]
        if any(monitor.es_ruido(ctx, t) for t in textos):
            ctx.state.queue.remove(item)
            ctx.discard(item.dedupe_key, "no es fútbol (filtro anti-ruido)")
            log.info("monitoreo: %s dado de baja de la cola (no es fútbol)", item.dedupe_key)
            n += 1
    return n


def hot_clusters(ctx: Context) -> list[dict[str, Any]]:
    """[{club, tema, hits, fuentes}] ordenado por calor (medios distintos, cantidad, frescura)."""
    c = monitor.cfg(ctx)
    min_src = int(c.get("min_fuentes", 2))
    out: list[dict[str, Any]] = []
    for club in monitor.clubs(ctx):
        groups: dict[str, list[monitor.Hit]] = {}
        for h in monitor.club_hits(ctx, club):
            h.topic = monitor.classify(ctx, h)
            if h.topic and h.topic != "no_funcionaron":
                groups.setdefault(h.topic, []).append(h)
        for topic, hits in groups.items():
            srcs = {h.source for h in hits if h.source}
            if len(srcs) >= min_src:   # un solo medio, aunque saque varias notas, no es un tema caliente
                newest = max((h.published.timestamp() for h in hits if h.published), default=0)
                out.append({"club": club, "tema": topic, "hits": hits, "fuentes": sorted(srcs), "newest": newest})
    out.sort(key=lambda g: (-len(g["fuentes"]), -len(g["hits"]), -g["newest"]))
    return out


OFICIAL_RE = re.compile(r"oficializ|presentó|presento|anunci|firmó|firmo|confirm[oó]|ya es (?:jugador|nuevo)", re.I)
ALERTA_TOPICS = ("rumores", "fichajes")


def person_in(ctx: Context, titles: list[str]) -> str:
    """Nombre de persona (2-3 palabras con mayúscula) que aparece en los titulares; nunca un club ni un medio."""
    medios = [str(m["label"]) for m in [*monitor.cfg(ctx).get("medios", []), *monitor.cfg(ctx).get("medios_mundo", [])]]
    for t in titles:
        for m in alerta_mod._NAME.finditer(t):
            name = m.group(0)
            if alerta_mod._NOT_PERSON.search(name) or monitor.find_club(ctx, name) or \
                    any(monitor.has_word(name, x) for x in medios):
                continue
            return name
    return ""


def alerta_request(ctx: Context, club: str, topic: str, hits: list[monitor.Hit], facts: list[str],
                   fuentes: list[str]) -> dict[str, str] | None:
    """Pedido interno con formato «alerta» si el tema es mercado, hay 2+ medios y se identifica al jugador.

    Rumor por defecto; «confirmado» solo si algún titular lo dice como oficial. La cifra la lee la plantilla del
    texto (nunca se inventa). Devuelve None si no corresponde (sale el carrusel de siempre)."""
    if topic not in ALERTA_TOPICS or len(fuentes) < 2 or not hits:
        return None
    name = person_in(ctx, [h.title for h in hits])
    if not name:
        return None
    oficial = any(OFICIAL_RE.search(h.title) for h in hits)
    return {"tema": hits[0].title, "texto": " | ".join(facts), "formato": "alerta", "equipo": club,
            "fuente": ", ".join(fuentes), "jugador": name, "estado": "confirmado" if oficial else "rumor",
            "etiqueta": "Alerta de mercado"}


def build(ctx: Context, group: dict[str, Any]) -> Candidate:
    club = group["club"]["nombre"]
    topic = group["tema"]
    etiqueta = str(monitor.temas(ctx)[topic].get("etiqueta", "Club"))
    chosen: list[monitor.Hit] = []
    for h in sorted(group["hits"], key=lambda x: x.published.timestamp() if x.published else 0, reverse=True):
        if all(h.source != o.source for o in chosen) or len(chosen) < 2:
            chosen.append(h)
    chosen = chosen[:4]
    facts = [h.fact for h in chosen]
    fuentes = sorted({h.source for h in chosen if h.source})
    rumor = topic == "rumores"
    req = {"tema": f"{club}: rumor de mercado (sin confirmar)" if rumor else f"{club}: {etiqueta.lower()} en los medios",
           "texto": " | ".join(facts), "formato": "carrusel", "equipo": club, "fuente": ", ".join(fuentes),
           "etiqueta": etiqueta}
    alerta = alerta_request(ctx, club, topic, chosen, facts, fuentes)
    cand = None
    if alerta is not None:
        try:   # fichaje / rumor con jugador identificado y 2 medios: sale como «Alerta de mercado»
            cand = pedido.build_candidate(ctx, alerta, "monitor")
        except pedido.PedidoInvalido as exc:
            log.info("monitoreo: la alerta de %s no se pudo armar (%s): sale como carrusel", club, exc)
    cand = cand or pedido.build_candidate(ctx, req, "monitor")
    day = ctx.clock.to_local(ctx.now).strftime("%Y%m%d")
    cand.dedupe_key = f"{PREFIX}{pedido.slug(club)}:{topic}:{day}"
    cand.priority_score = int(monitor.cfg(ctx).get("prioridad", 62))
    cand.expires_at = ctx.now + timedelta(hours=float(monitor.cfg(ctx).get("vence_horas", 14)))
    cand.topic_key = f"py-{pedido.slug(club)}-{topic}"
    cand.data.update({"monitor": True, "monitor_tema": topic, "links": [h.link for h in chosen],
                      "fuentes": fuentes, "topic_key": cand.topic_key,
                      "rumor": rumor or bool(cand.data.get("rumor"))})
    return cand


def scan(ctx: Context, force: bool = False) -> int:
    """Una pasada de monitoreo. Devuelve cuántas piezas se propusieron (encoladas)."""
    c = monitor.cfg(ctx)
    if not c.get("activo", True) or not monitor.clubs(ctx):
        return 0
    prune_topics(ctx)
    room = int(c.get("max_propuestas_por_dia", 2)) - proposals_today(ctx)
    if room <= 0 and not force:
        log.info("monitoreo: ya se propusieron las piezas del día")
        return 0
    n = 0
    limit = max(room, 1 if force else 0)
    # Calendario de torneos (fixture): se detecta solo y se propone antes que los temas sueltos (comparte el tope)
    n += calendario.scan(ctx, limit)
    wk = calendario.weekly(ctx) if n < limit else None
    if wk is not None and enqueue(ctx, wk):
        n += 1
    for g in hot_clusters(ctx):
        if n >= limit:
            break
        key = f"py-{pedido.slug(g['club']['nombre'])}-{g['tema']}"
        if key in ctx.state.topics and not force:   # ese club y tema ya se propusieron hace poco
            continue
        try:
            cand = build(ctx, g)
        except pedido.PedidoInvalido as exc:
            log.info("monitoreo: %s descartado (%s)", key, exc)
            continue
        if enqueue(ctx, cand):
            ctx.state.topics[key] = ctx.today_py
            n += 1
            log.info("monitoreo: propuesta %s (%d medios: %s)", cand.dedupe_key, len(g["fuentes"]),
                     ", ".join(g["fuentes"]))
    if n == 0:
        log.info("monitoreo: nada caliente en esta pasada")
    return n


def prune_topics(ctx: Context, days: int = 3) -> None:
    """Los temas del monitoreo se pueden volver a proponer a los `days` días."""
    from ..clock import parse_iso
    now = ctx.now
    for k, v in list(ctx.state.topics.items()):
        if k.startswith("py-") and (t := parse_iso(f"{v}T00:00:00+00:00")) and now - t > timedelta(days=days):
            del ctx.state.topics[k]

