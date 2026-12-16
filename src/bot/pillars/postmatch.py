"""Pilar C: resultados post-partido (y carrusel 'Resultados de la jornada')."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..clock import iso, parse_iso
from ..context import Context
from ..sources.apifootball import (
    DISCARD_STATUSES,
    FINAL_STATUSES,
    ApiFootballError,
    extract_events,
    extract_stats,
    extract_yellows,
    normalize_fixture,
    standings_rows,
)
from ..state.models import FixtureState
from ..women import WOMEN_PENALTY, title_prefix
from . import match_facts
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)


def _in_window(ctx: Context, f: FixtureState, now: datetime) -> bool:
    cfg = ctx.settings.section("postmatch")
    kick = parse_iso(f.kickoff_utc)
    if kick is None:
        return False
    start = kick + timedelta(minutes=int(cfg.get("poll_from_minutes", 100)))
    end = kick + timedelta(minutes=int(cfg.get("poll_until_minutes", 180)))
    return start <= now <= end


def _standings(ctx: Context, league_id: int, season: int | None, team_ids: set[int]) -> list[dict[str, Any]]:
    if ctx.api is None or not season:
        return []
    key = str(league_id)
    cached = ctx.state.standings_cache.get(key)
    if cached and cached.get("date_py") == ctx.today_py:
        raw = cached.get("raw", [])
    else:
        try:
            raw = ctx.api.standings(league_id, season)
        except ApiFootballError as exc:
            log.warning("standings %s no disponibles: %s", league_id, exc)
            raw = []
        ctx.state.standings_cache[key] = {"date_py": ctx.today_py, "raw": raw}
    rows = standings_rows(raw, team_ids)
    if not rows:
        return []
    # recorta alrededor de los equipos destacados (máx. 8 filas)
    idx = [i for i, r in enumerate(rows) if r["highlight"]]
    start = max(0, min(idx) - 3) if idx else 0
    return rows[start : start + 8]


def _build_data(ctx: Context, raw: dict[str, Any]) -> dict[str, Any]:
    tz = ZoneInfo(ctx.settings.timezone)
    data = normalize_fixture(raw, tz)
    detail = raw
    # [SUPUESTO] fixtures?id= trae events y statistics en una sola respuesta
    if ("events" not in raw or "statistics" not in raw) and ctx.api is not None:
        try:
            detail = ctx.api.fixture(int(data["fixture_id"])) or raw
        except ApiFootballError as exc:
            log.warning("detalle del partido no disponible: %s", exc)
    data["events"] = extract_events(detail)
    data["yellows"] = extract_yellows(detail)
    data["stats"] = extract_stats(detail)
    team_ids = {t for t in (data["home"].get("id"), data["away"].get("id")) if t}
    data["standings"] = _standings(ctx, int(data["league"]["id"]), data["league"].get("season"), team_ids)
    data["next"] = None
    # Legionarios en el partido (goles, asistencias, tarjetas) y solo los slides que tienen datos reales.
    from .legionarios import load_players
    data["paraguayos"] = match_facts.paraguayos(data, load_players())
    data["plan"] = match_facts.plan(data)
    return data


def _every(cfg: dict[str, Any], f: FixtureState) -> timedelta:
    """Cada cuánto se sondea un partido en ventana: paraguayos más seguido, normales menos."""
    every = cfg.get("poll_every_minutes") or {}
    tier = "paraguayo" if f.paraguayo else f.priority
    return timedelta(minutes=int(every.get(tier, {"paraguayo": 10, "high": 15, "normal": 30}[tier])))


def poll(ctx: Context) -> int:
    """Consulta en bloque los partidos en ventana y encola los terminados y estables."""
    cfg = ctx.settings.section("postmatch")
    now = ctx.now
    stabilize = timedelta(minutes=int(cfg.get("stabilize_minutes", 5)))
    expire = timedelta(hours=float(cfg.get("expire_hours_after_ft", 6)))
    in_window: list[str] = []
    due: list[str] = []
    stable: list[str] = []
    for fid, f in ctx.state.fixtures.items():
        if f.post != "PENDING":
            continue
        kick = parse_iso(f.kickoff_utc)
        if kick is None:
            continue
        seen = parse_iso(f.finished_seen_at)
        if seen is not None:
            if now - seen > expire:
                f.post = "EXPIRED"
                ctx.discard(f"POST:{fid}", "caducado (FT + 6 h)")
            elif now - seen >= stabilize:
                stable.append(fid)        # terminado y estable: va en el mismo pedido en bloque
            continue
        if _in_window(ctx, f, now):
            if ctx.api_budget_ok(high=f.priority == "high", paraguayo=f.paraguayo):
                in_window.append(fid)
                last = parse_iso(f.last_poll_at)
                if last is None or now - last >= _every(cfg, f):
                    due.append(fid)
        elif now > kick + timedelta(minutes=int(cfg.get("poll_until_minutes", 180))):
            f.post = "EXPIRED"
            ctx.discard(f"POST:{fid}", "sin resultado final dentro de la ventana de sondeo")

    # Una consulta trae hasta 20 partidos: si alguno toca, se suman gratis los demás en ventana y los ya terminados.
    to_poll = list(dict.fromkeys(stable + due + (in_window if due else []))) if (due or stable) else []
    for fid in to_poll:
        ctx.state.fixtures[fid].last_poll_at = iso(now)
    raws: dict[str, dict[str, Any]] = {}
    if to_poll and ctx.api is not None:
        per = int(cfg.get("ids_per_call", 20))
        for i in range(0, len(to_poll), per):
            try:
                for r in ctx.api.fixtures_by_ids([int(x) for x in to_poll[i : i + per]]):
                    raws[str((r.get("fixture") or {}).get("id"))] = r
            except ApiFootballError as exc:
                log.warning("sondeo post-partido falló: %s", exc)

    ready: list[tuple[str, dict[str, Any]]] = []
    for fid, raw in raws.items():
        maybe = ctx.state.fixtures.get(fid)
        if maybe is None:
            continue
        f = maybe
        status = str(((raw.get("fixture") or {}).get("status") or {}).get("short", ""))
        f.status = status
        if status in DISCARD_STATUSES:
            f.post = "SKIPPED"
            ctx.discard(f"POST:{fid}", f"partido {status}")
            continue
        if status not in FINAL_STATUSES:
            continue
        if f.finished_seen_at is None:
            f.finished_seen_at = iso(now)
            if stabilize.total_seconds() > 0:
                continue   # se publica en el próximo run (o tras 5 min) para que API-Football consolide
        ready.append((fid, raw))

    # Terminados que el pedido en bloque no devolvió: se piden de a uno
    for fid in stable:
        fx = ctx.state.fixtures[fid]
        if fx.post == "PENDING" and fid not in raws and fid not in {r[0] for r in ready}:
            if ctx.api is None:
                continue
            try:
                raw_one = ctx.api.fixture(int(fid))
            except ApiFootballError:
                continue
            if raw_one is not None:
                ready.append((fid, raw_one))

    return _enqueue_results(ctx, ready)


def _enqueue_results(ctx: Context, ready: list[tuple[str, dict[str, Any]]]) -> int:
    cfg = ctx.settings.section("postmatch")
    prio_cfg = ctx.settings.get("planner", "priority", {})
    expire = timedelta(hours=float(cfg.get("expire_hours_after_ft", 6)))
    by_league: dict[int, list[tuple[str, dict[str, Any]]]] = {}
    for fid, raw in ready:
        f = ctx.state.fixtures[fid]
        by_league.setdefault(f.league_id, []).append((fid, raw))

    n = 0
    threshold = int(cfg.get("jornada_threshold", 2))
    for league_id, items in by_league.items():
        items.sort(key=lambda x: (bool(ctx.state.fixtures[x[0]].data.get("women")),
                                  ctx.state.fixtures[x[0]].priority != "high", x[0]))
        individual = items if len(items) <= threshold else items[:1]
        grouped = [] if len(items) <= threshold else items[1:]
        for fid, raw in individual:
            f = ctx.state.fixtures[fid]
            data = _build_data(ctx, raw)
            seen = parse_iso(f.finished_seen_at) or ctx.now
            high = f.priority == "high"
            cand = Candidate(
                dedupe_key=f"POST:{fid}",
                pillar="POST_PARTIDO",
                priority_score=int(prio_cfg.get("POST_PARTIDO_high" if high else "POST_PARTIDO_normal", 60))
                - (WOMEN_PENALTY if data.get("women") else 0),
                expires_at=seen + expire,
                title=f"{title_prefix(data)}{data['home']['name']} {data['goals']['home']}-{data['goals']['away']} {data['away']['name']}",
                high=high,
                template="post_partido",
                data=data,
                n_slides=len(data["plan"]),
                meta={"fixture_id": int(fid)},
            )
            if enqueue(ctx, cand):
                f.post = "QUEUED"
                n += 1
        if grouped:
            tz = ZoneInfo(ctx.settings.timezone)
            fixtures = [normalize_fixture(raw, tz) for _, raw in grouped]
            # {n} = id del primer partido del grupo: único y estable entre runs
            key = f"JORNADA:{league_id}:{ctx.today_py}:{min(int(fid) for fid, _ in grouped)}"
            cand = Candidate(
                dedupe_key=key,
                pillar="JORNADA",
                priority_score=int(prio_cfg.get("JORNADA", 65)),
                expires_at=ctx.now + expire,
                title=f"Resultados · {fixtures[0]['league']['name']}",   # ya dice «Femenino · …» si lo es
                template="jornada",
                data={"fecha_py": fixtures[0]["fecha_py"], "fixtures": fixtures,
                      "league": fixtures[0]["league"], "bajada": "Así terminaron los partidos"},
                n_slides=1,
                meta={"fixture_ids": [int(fid) for fid, _ in grouped]},
            )
            if enqueue(ctx, cand):
                for fid, _ in grouped:
                    ctx.state.fixtures[fid].post = "IN_JORNADA"
                n += 1
    return n
