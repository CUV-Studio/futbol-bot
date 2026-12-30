"""Pilar D: historias (config/historias.yaml) y datos curiosos (config/curiosidades.yaml y números de la
jornada calculados con los partidos ya cargados). Nunca hay datos inventados: solo los de "facts"."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from ..context import Context
from . import series as series_mod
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


def pick_topic(ctx: Context, formato: str | None = "historia", *, solo_hoy: bool = False,
               preferir_vom: bool = False) -> dict[str, Any] | None:
    """formato None = cualquiera. solo_hoy: solo efemérides de hoy. preferir_vom: primero las que traen
    bloque verdad_o_mentira. Las entradas con solo_efemeride: true solo salen el día de su on_this_day."""
    cfg = ctx.settings.section("historia")
    today = ctx.clock.today_local()
    mmdd = today.strftime("%m-%d")
    options = []
    for h in ctx.settings.historias:
        if not h.get("verified") or not h.get("facts"):
            continue
        if formato is not None and str(h.get("formato", "historia")) != formato:
            continue
        if (solo_hoy or h.get("solo_efemeride")) and h.get("on_this_day") != mmdd:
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
    options.sort(key=lambda h: (h.get("on_this_day") != mmdd, preferir_vom and not h.get("verdad_o_mentira"),
                                ctx.state.topics.get(h["topic_key"], "")))
    return options[0]


def jornada_numbers(ctx: Context, dias: int = 1, min_partidos: int = 4) -> dict[str, Any] | None:
    """Dato calculado con los partidos terminados en los últimos `dias` días (sin contar hoy; fuente: el
    proveedor de resultados). dias=2 un lunes = el fin de semana. None si hay pocos."""
    today = ctx.clock.today_local()
    fechas = {(today - timedelta(days=i)).isoformat() for i in range(1, max(1, dias) + 1)}
    yesterday = (today - timedelta(days=1)).isoformat()
    desde = min(fechas)
    games = []
    for fx in ctx.state.fixtures.values():
        d = fx.data or {}
        g = d.get("goals") or {}
        if fx.date_py not in fechas or g.get("home") is None or g.get("away") is None:
            continue
        if str(fx.status) not in ("FT", "AET", "PEN"):
            continue
        games.append((fx.league_name, str((d.get("home") or {}).get("name") or fx.home),
                      str((d.get("away") or {}).get("name") or fx.away), int(g["home"]), int(g["away"])))
    if len(games) < min_partidos:
        return None
    goals = sum(h + a for _, _, _, h, a in games)
    big = max(games, key=lambda x: (abs(x[3] - x[4]), x[3] + x[4]))
    most = max(games, key=lambda x: (x[3] + x[4], abs(x[3] - x[4])))
    draws = sum(1 for g in games if g[3] == g[4])
    cuando = "Ayer" if dias <= 1 else "El fin de semana"
    facts = [f"{cuando} se jugaron {len(games)} partidos en las ligas que seguimos y hubo {goals} goles.",
             f"El partido con más goles fue {most[1]} {most[3]}-{most[4]} {most[2]} ({most[0]})."]
    if big != most and abs(big[3] - big[4]) >= 3:
        facts.append(f"La victoria más amplia fue {big[1]} {big[3]}-{big[4]} {big[2]} ({big[0]}).")
    if draws:
        facts.append(f"Hubo {draws} {'empate' if draws == 1 else 'empates'}.")
    key = f"jornada-{yesterday}" if dias <= 1 else f"fecha-{desde}-{yesterday}"
    return {"topic_key": key, "title": "Los números de la jornada" if dias <= 1 else "Los números de la fecha",
            "facts": facts, "desde": desde, "hasta": yesterday,
            "source": "resultados oficiales cargados por el bot", "formato": "dato", "equipo": most[1]}


def _topic_de_serie(ctx: Context, serie: str) -> dict[str, Any] | None:
    if serie == "numeros_de_la_fecha":
        sc = series_mod.serie_cfg(ctx, serie)
        t = jornada_numbers(ctx, dias=int(sc.get("dias_atras", 2)), min_partidos=int(sc.get("min_partidos", 4)))
        return t if t and f"HIST:{t['topic_key']}:{ctx.today_py}" not in ctx.state.jobs else None
    if serie == "verdad_o_mentira":
        return pick_topic(ctx, "dato", preferir_vom=True)
    if serie == "tal_dia_como_hoy":
        return pick_topic(ctx, None, solo_hoy=True)
    return None


def historia_candidate(ctx: Context, slot_task: str, slot_hhmm: str, formato: str = "historia",
                       serie: str | None = None) -> int:
    cfg = ctx.settings.section("historia")
    if queue_has_urgent(ctx):
        log.info("slot %s saltado: hay contenido urgente", slot_task)
        return 0
    if not ctx.ai_budget_ok():
        log.info("slot %s saltado: presupuesto de IA agotado", slot_task)
        return 0
    topic = None
    serie = serie or series_mod.serie_del_slot(ctx, slot_task)
    if serie:
        topic = _topic_de_serie(ctx, serie)
        if topic is None:
            log.info("serie %s sin material verificado hoy: el slot %s sale como siempre", serie, slot_task)
            serie = None
        else:
            formato = "historia" if serie == "tal_dia_como_hoy" else "dato"
    if topic is None and formato == "dato":
        numbers = jornada_numbers(ctx)
        if numbers and f"HIST:{numbers['topic_key']}:{ctx.today_py}" not in ctx.state.jobs:
            topic = numbers
    topic = topic or pick_topic(ctx, formato)
    if topic is None:
        bank = "config/curiosidades.yaml" if formato == "dato" else "config/historias.yaml"
        ctx.notifier.send("WARN", f"El banco {bank} está agotado o bloqueado: agregá temas verificados.",
                          state=ctx.state, alert_key=f"banco_agotado_{formato}", now=ctx.now)
        return 0
    window = int(ctx.settings.get("schedule", "historia_window_minutes", 90))
    start = ctx.clock.local_at(ctx.clock.today_local(), slot_hhmm)
    expires = start + timedelta(minutes=window)
    facts = list(topic["facts"])
    extra: dict[str, Any] = {}
    if serie:
        extra = {"serie": serie, "etiqueta": series_mod.ETIQUETAS[serie]}
        if serie == "verdad_o_mentira":
            texto, es_verdad = series_mod.afirmacion(topic)
            extra["vom"] = {"afirmacion": texto, "es_verdad": es_verdad}
        elif serie == "tal_dia_como_hoy":
            extra["fecha_larga"] = series_mod.fecha_larga(ctx.clock.today_local().strftime("%m-%d"))
        elif serie == "numeros_de_la_fecha":
            extra["desde"], extra["hasta"] = topic.get("desde"), topic.get("hasta")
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
              "foto": topic.get("foto"), "equipo": topic.get("equipo"), "equipos": list(topic.get("equipos") or []),
              "entity": topic.get("entity"),
              "formato": formato, "fondos": list(topic.get("fondos") or []),
              "fotos_commons": list(topic.get("fotos_commons") or []),
              "paginas_web": list(topic.get("paginas_web") or []) if ctx.settings.get(
                  "fotos", "web_con_credito", True) else [],
              "topic_key": str(topic["topic_key"]), **extra},
        n_slides=n_slides if formato == "historia" else max(2, min(4, len(facts) + 1)),
    )
    return 1 if enqueue(ctx, cand) else 0
