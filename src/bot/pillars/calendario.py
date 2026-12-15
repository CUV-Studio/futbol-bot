"""Calendario de torneos: el bot detecta solo cuándo se publica el fixture y propone las piezas, sin que lo tipees.

Fuentes (gratis, públicas y citadas):
1. Notas de medios paraguayos (ABC, La Nación, D10, Tigo Sports, APF…): se lee el TEXTO de la nota (no capturas de
   Instagram). Una fecha se acepta si 2 medios distintos listan exactamente los mismos partidos.
2. TheSportsDB (plan gratis, `eventsseason`) como fuente de proveedor, si responde y trae el torneo.

Piezas que propone (siempre ✅/❌ y dentro del tope de 2 de monitoreo por día): un carrusel con el diseño de la agenda por
cada bloque de fechas de la liga, uno por club grande cuando ya hay `min_fechas_club` partidos conocidos y una pieza
«próximos partidos» semanal. Nada se inventa: lo que no está en una fuente no sale."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import timedelta
from typing import Any

from ..context import Context
from ..sources import monitor
from . import fixture as fixture_mod
from . import pedido
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)
PREFIX = "MONITOR:cal-"
HEAD_RE = re.compile(r"\b(?:fecha|jornada)\s*(?:n[º°.]?\s*)?(\d{1,2})\b|\bprimera\s+fecha\b", re.I)
TORNEO_RE = re.compile(r"\b(apertura|clausura)\b\s*(\d{4})?", re.I)
START_RE = re.compile(r"(?:comienza|arranca|inicia|empieza|debuta)\w*[^.]{0,40}?\b(\d{1,2})\s+de\s+(enero|febrero|marzo|abril|"
                      r"mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)", re.I)
MESES = {m: i for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                     "septiembre", "octubre", "noviembre", "diciembre"], 1)}
MESES["setiembre"] = 9
VS_RE = re.compile(r"\b(?:vs|v|contra)\b\.?,?|\sx\s", re.I)
STRIP_RE = re.compile(r"^(?:club|deportivo|sportivo|cd|fc)\s+|\s+(?:fc|sc|cd)$", re.I)


def cfg(ctx: Context) -> dict[str, Any]:
    return dict((ctx.settings.paraguay or {}).get("calendario", {}) or {})


def canon(ctx: Context, name: str) -> str:
    """Nombre canónico del club (el de config/paraguay.yaml); si no es conocido, el texto limpio."""
    raw = " ".join(re.sub(r"[.,;:]+$", "", name or "").split())
    club = monitor.find_club(ctx, raw)
    return str(club["nombre"]) if club else raw


def key_of(name: str) -> str:
    return STRIP_RE.sub("", monitor.fold(name)).strip()


def parse_rounds(ctx: Context, lines: list[str], default_torneo: str = "",
                 default_round: int = 0) -> dict[str, dict[int, list[tuple[str, str]]]]:
    """Líneas de una nota → {torneo: {n: [(local, visitante)]}}. Un partido cuenta solo bajo un encabezado de fecha."""
    out: dict[str, dict[int, list[tuple[str, str]]]] = {}
    torneo, n = default_torneo, default_round
    for raw in lines:
        line = re.sub(r"\bvs,", "vs.", raw)
        th = TORNEO_RE.search(line)
        if th and len(line) < 90 and not VS_RE.search(line):
            year = th.group(2) or (default_torneo.split()[-1] if default_torneo else "")
            torneo = f"{th.group(1).capitalize()} {year}".strip()
        hh = HEAD_RE.search(line)
        if hh and len(line) < 90 and not VS_RE.search(line):
            n = int(hh.group(1) or 1)
            continue
        if not n or not torneo or len(line) > 75:
            continue
        rows = fixture_mod.parse_lines([re.sub(r"^\W+", "", line)])
        if rows and not rows[0]["n"]:
            r = rows[0]
            out.setdefault(torneo, {}).setdefault(n, []).append((canon(ctx, r["home"]), canon(ctx, r["away"])))
    return {t: {k: v for k, v in rr.items() if len(v) >= 2} for t, rr in out.items()}


def _sig(matches: list[tuple[str, str]]) -> frozenset[tuple[str, str]]:
    return frozenset((key_of(a), key_of(b)) for a, b in matches)


def store(ctx: Context, torneo: str) -> dict[str, Any]:
    return ctx.state.calendarios.setdefault(torneo, {"fechas": {}, "inicio": "", "propuestos": []})


def merge(ctx: Context, torneo: str, n: int, matches: list[tuple[str, str]], source: str) -> bool:
    """Suma lo que contó una fuente; la fecha queda «confirmada» con 2 medios idénticos (o el proveedor). True si cambió."""
    st = store(ctx, torneo)
    cur = st["fechas"].setdefault(str(n), {"fuentes": {}, "partidos": []})
    if source in cur["fuentes"] and _sig(matches) == _sig([tuple(x) for x in cur["fuentes"][source]]):
        return False
    cur["fuentes"][source] = [list(m) for m in matches]
    sigs: dict[frozenset[tuple[str, str]], list[str]] = {}
    for src, ms in cur["fuentes"].items():
        sigs.setdefault(_sig([tuple(x) for x in ms]), []).append(src)
    agreed = [(sig, srcs) for sig, srcs in sigs.items() if len(srcs) >= 2 or "TheSportsDB" in srcs]
    if not agreed:
        return True
    sig, srcs = max(agreed, key=lambda x: len(x[1]))
    first = next(cur["fuentes"][s] for s in srcs)
    cur["partidos"] = first
    cur["confirmada_por"] = sorted(srcs)
    return True


def read_notes(ctx: Context) -> int:
    """Busca las notas del fixture, lee su texto y suma las fechas listadas. Devuelve cuántas fechas cambiaron."""
    c = cfg(ctx)
    changed = 0
    seen: set[str] = set()
    hits: list[monitor.Hit] = []
    for q in c.get("busquedas", []) or []:
        hits += monitor.search(ctx, q, hours=24 * int(c.get("ventana_dias", 21)))
    hits.sort(key=lambda h: h.published.timestamp() if h.published else 0, reverse=True)
    for h in hits[: int(c.get("max_notas", 6)) * 3]:
        if len(seen) >= int(c.get("max_notas", 6)):
            break
        if h.link in seen or not monitor.matches(h, ["fixture", "fecha 1", "primera fecha", "calendario", "sorteo"]):
            continue
        seen.add(h.link)
        lines = monitor.page_lines(ctx, h.link)
        th = TORNEO_RE.search(h.title)
        dt = f"{th.group(1).capitalize()} {th.group(2)}" if th and th.group(2) else ""
        title_round = 1 if re.search(r"\bfecha\s*1\b|primera fecha", h.title, re.I) else 0
        for torneo, rounds in parse_rounds(ctx, lines, dt, title_round).items():
            for n, ms in rounds.items():
                changed += merge(ctx, torneo, n, ms, h.source or "medio")
            start = START_RE.search(" ".join(lines))
            if start and not store(ctx, torneo).get("inicio"):
                store(ctx, torneo)["inicio"] = f"{int(start.group(1)):02d}/{MESES[start.group(2).lower()]:02d}"
    return changed


def read_provider(ctx: Context) -> int:
    """Calendario de TheSportsDB (si responde): una fuente más, con fecha y hora de cada partido."""
    if not cfg(ctx).get("proveedor", True) or ctx.api is None:
        return 0
    prov = next((p for p in (ctx.api, getattr(ctx.api, "backup", None)) if p is not None
                 and hasattr(p, "season_events")), None)
    if prov is None:
        return 0
    changed = 0
    year = ctx.clock.today_local().year + (1 if ctx.clock.today_local().month >= 11 else 0)
    for lg in ctx.settings.leagues:
        if not lg.get("tsdb_id") or "Paraguay" not in str(lg.get("name", "")):
            continue
        rounds: dict[int, list[tuple[str, str]]] = {}
        for e in prov.season_events(lg["tsdb_id"], str(year)):
            if e.get("intRound") and e.get("strHomeTeam") and e.get("strAwayTeam"):
                rounds.setdefault(int(e["intRound"]), []).append((canon(ctx, e["strHomeTeam"]), canon(ctx, e["strAwayTeam"])))
        for n, ms in rounds.items():
            if len(ms) >= 2:
                changed += merge(ctx, f"Apertura {year}", n, ms, "TheSportsDB")
    return changed


def known_rounds(ctx: Context, torneo: str) -> dict[int, list[tuple[str, str]]]:
    return {int(n): [tuple(m) for m in v["partidos"]]
            for n, v in sorted(store(ctx, torneo)["fechas"].items(), key=lambda kv: int(kv[0])) if v.get("partidos")}


def _lines(rounds: dict[int, list[tuple[str, str]]]) -> list[str]:
    return [f"Fecha {n}: {a} vs {b}" for n, ms in rounds.items() for a, b in ms]


def _candidate(ctx: Context, tema: str, rounds: dict[int, list[tuple[str, str]]], torneo: str, club: str, tag: str,
               fuentes: list[str]) -> Candidate | None:
    req = {"tema": tema, "texto": " | ".join(_lines(rounds)), "formato": "fixture", "equipo": club,
           "fuente": ", ".join(fuentes), "etiqueta": "Fixture"}
    try:
        cand = pedido.build_candidate(ctx, req, "calendario")
    except pedido.PedidoInvalido as exc:
        log.info("calendario: %s no se pudo armar (%s)", tag, exc)
        return None
    day = ctx.clock.to_local(ctx.now).strftime("%Y%m%d")
    cand.dedupe_key = f"{PREFIX}{pedido.slug(tag, 50)}:{day}"
    cand.priority_score = int(cfg(ctx).get("prioridad", 66))
    cand.expires_at = ctx.now + timedelta(hours=float(monitor.cfg(ctx).get("vence_horas", 14)) + 10)
    cand.topic_key = f"py-cal-{pedido.slug(tag, 50)}"
    cand.data.update({"monitor": True, "monitor_tema": "calendario", "torneo": torneo, "fuentes": fuentes})
    return cand


def _sources(ctx: Context, torneo: str, ns: list[int]) -> list[str]:
    st = store(ctx, torneo)
    out: set[str] = set()
    for n in ns:
        out |= set(st["fechas"].get(str(n), {}).get("confirmada_por", []))
    return sorted(out)


def proposals(ctx: Context, room: int) -> list[Candidate]:
    """Piezas pendientes de proponer según lo que ya se sabe del calendario (como mucho `room`)."""
    c = cfg(ctx)
    per = max(1, int(c.get("fechas_por_pieza", 4)))
    out: list[Candidate] = []
    for torneo in list(ctx.state.calendarios):
        st = store(ctx, torneo)
        rounds = known_rounds(ctx, torneo)
        if not rounds:
            continue
        done = set(st["propuestos"])
        # 1) Liga: un carrusel por bloque de `per` fechas; el primero sale apenas hay la fecha 1, el resto cuando el
        #    bloque está completo. Si el bloque 1 crece (llegan más fechas) se vuelve a proponer una sola vez más.
        blocks: dict[int, dict[int, list[tuple[str, str]]]] = {}
        for n, ms in rounds.items():
            blocks.setdefault((n - 1) // per, {})[n] = ms
        for b, rr in sorted(blocks.items()):
            full = len(rr) == per
            tag = f"{torneo}-liga-b{b + 1}-{len(rr)}"
            if not (full or b == 0) or tag in done:
                continue
            if b == 0 and not full and any(t.startswith(f"{torneo}-liga-b1-") for t in done):
                continue
            ns = sorted(rr)
            cand = _candidate(ctx, f"Fixture {torneo}: fechas {ns[0]} a {ns[-1]}" if len(ns) > 1 else
                              f"Fixture {torneo}: así arranca (fecha {ns[0]})", rr, torneo, "", tag, _sources(ctx, torneo, ns))
            if cand is not None:
                cand.data["_tag"] = tag
                out.append(cand)
        # 2) Un club grande con suficientes partidos conocidos
        for name in c.get("grandes", []) or []:
            mine = {n: [m for m in ms if key_of(name) in (key_of(m[0]), key_of(m[1]))] for n, ms in rounds.items()}
            mine = {n: ms for n, ms in mine.items() if ms}
            tag = f"{torneo}-{name}-{len(mine)}"
            if len(mine) < int(c.get("min_fechas_club", 3)) or tag in done or any(
                    t.startswith(f"{torneo}-{name}-") and int(t.rsplit("-", 1)[1]) >= len(mine) for t in done):
                continue
            cand = _candidate(ctx, f"Fixture de {name}: {torneo}", mine, torneo, name, tag, _sources(ctx, torneo, list(mine)))
            if cand is not None:
                cand.data["_tag"] = tag
                out.append(cand)
        if len(out) >= room:
            break
    return out[:room]


def scan(ctx: Context, room: int) -> int:
    """Una pasada: lee notas y proveedor, y encola las piezas de calendario que correspondan. Devuelve cuántas."""
    c = cfg(ctx)
    if not c.get("activo", True) or room <= 0:
        return 0
    try:
        read_notes(ctx)
        read_provider(ctx)
    except Exception:  # noqa: BLE001 - leer calendarios es un extra: nunca tumba el run
        log.exception("calendario: no se pudo leer las fuentes")
    n = 0
    for cand in proposals(ctx, room):
        tag = str(cand.data.pop("_tag", ""))
        if enqueue(ctx, cand):
            torneo = str(cand.data.get("torneo", ""))
            store(ctx, torneo)["propuestos"].append(tag)
            n += 1
            log.info("calendario: propuesta %s (fuentes: %s)", cand.dedupe_key, ", ".join(cand.data.get("fuentes", [])))
    return n


def weekly(ctx: Context) -> Candidate | None:
    """«Próximos partidos»: partidos con fecha de los próximos 7 días (proveedor/estado), solo si hay 3 o más."""
    c = cfg(ctx)
    today = ctx.clock.to_local(ctx.now)
    if today.weekday() != int(c.get("semanal_dia", 0)):
        return None
    key = f"{PREFIX}semana-{today.strftime('%G%V')}"
    if any(q.dedupe_key.startswith(key) for q in ctx.state.queue) or any(k.startswith(key) for k in ctx.state.jobs):
        return None
    rows: list[str] = []
    horizon = ctx.now + timedelta(days=7)
    for f in sorted(ctx.state.fixtures.values(), key=lambda x: x.kickoff_utc):
        kick = monitor_parse(f.kickoff_utc)
        if kick is None or not (ctx.now <= kick <= horizon) or f.status not in ("NS", "TBD", ""):
            continue
        if not any(t in f"{f.home} {f.away}".lower() for t in ctx.settings.high_priority_teams):
            continue
        loc = ctx.clock.to_local(kick)
        rows.append(f"{f.home} vs {f.away} ({['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom'][loc.weekday()]} "
                    f"{loc.strftime('%d/%m %H:%M')})")
    if len(rows) < 3:
        return None
    req = {"tema": "Próximos partidos de la semana", "texto": " | ".join(rows[:12]), "formato": "fixture",
           "fuente": "Calendario oficial (proveedor)", "etiqueta": "Fixture"}
    try:
        cand = pedido.build_candidate(ctx, req, "calendario")
    except pedido.PedidoInvalido:
        return None
    cand.dedupe_key = f"{key}-{hashlib.sha1(' '.join(rows).encode()).hexdigest()[:4]}:{today.strftime('%Y%m%d')}"
    cand.priority_score = int(c.get("prioridad", 66))
    cand.expires_at = ctx.now + timedelta(hours=14)
    cand.data.update({"monitor": True, "monitor_tema": "calendario"})
    return cand


def monitor_parse(value: str) -> Any:
    from ..clock import parse_iso
    return parse_iso(value)
