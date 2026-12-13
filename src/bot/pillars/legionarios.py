"""Pilar LEGIONARIOS (estrategia 100k): "¿Cómo les fue a los paraguayos este finde?" (lunes)."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..clock import parse_iso
from ..config import load_yaml
from ..context import Context
from ..sources.apifootball import ApiFootballError, extract_events, normalize_fixture
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)


def load_players() -> list[dict[str, Any]]:
    try:
        return [p for p in (load_yaml("legionarios.yaml").get("legionarios") or []) if p.get("enabled")]
    except FileNotFoundError:
        return []


def _team_id(ctx: Context, p: dict[str, Any]) -> int | None:
    key = "apifootball_team_id" if ctx.settings.sports_provider == "apifootball" else "tsdb_team_id"
    v = p.get(key)
    return int(v) if v else None


def legionarios_candidate(ctx: Context, players: list[dict[str, Any]] | None = None) -> int:
    if ctx.api is None:
        return 0
    players = load_players() if players is None else players
    if not players:
        ctx.notifier.send("WARN", "Pilar LEGIONARIOS sin jugadores activos: completá config/legionarios.yaml.",
                          state=ctx.state, alert_key="legionarios_vacio", now=ctx.now)
        return 0
    tz = ZoneInfo(ctx.settings.timezone)
    since = ctx.now - timedelta(days=4)
    rows: list[dict[str, Any]] = []
    cache: dict[int, dict[str, Any] | None] = {}
    for p in players:
        tid = _team_id(ctx, p)
        if tid is None:
            continue
        if tid not in cache:
            try:
                last = ctx.api.last_fixture(tid)
                cache[tid] = ctx.api.fixture(int((last or {}).get("fixture", {}).get("id") or 0)) if last else None
            except ApiFootballError as exc:
                log.warning("legionario %s: %s", p.get("name"), exc)
                cache[tid] = None
        raw = cache[tid]
        if not raw:
            continue
        d = normalize_fixture(raw, tz)
        kick = parse_iso(str(d["kickoff_utc"]))
        if kick is None or kick < since or d["status"] not in ("FT", "AET", "PEN"):
            continue
        short = str(p.get("short") or str(p["name"]).split()[-1]).lower()
        evs = [e for e in extract_events(raw) if short in str(e.get("player", "")).lower()]
        is_home = str(p.get("team", "")).lower() in str(d["home"]["name"]).lower()
        rival = d["away"] if is_home else d["home"]
        g = d["goals"]
        mine, theirs = (g["home"], g["away"]) if is_home else (g["away"], g["home"])
        res = "G" if (mine or 0) > (theirs or 0) else "P" if (mine or 0) < (theirs or 0) else "E"
        rows.append({
            "player": p["name"], "team": p.get("team") or (d["home"] if is_home else d["away"])["name"],
            "rival": rival["name"], "score": f"{mine}-{theirs}", "result": res,
            "goals": sum(1 for e in evs if e["type"] in ("goal", "penalty")),
            "red": any(e["type"] == "red" for e in evs),
            "league": d["league"]["name"], "logo": (d["home"] if is_home else d["away"]).get("logo"),
        })
    if not rows:
        log.info("legionarios: ningún partido reciente encontrado")
        return 0
    rows.sort(key=lambda r: (-r["goals"], r["result"] != "G", r["player"]))
    week = ctx.clock.today_local().isocalendar()
    cand = Candidate(
        dedupe_key=f"LEGIONARIOS:{week.year}-W{week.week:02d}",
        pillar="LEGIONARIOS",
        priority_score=int(ctx.settings.get("planner", "priority", {}).get("LEGIONARIOS", 90)),
        expires_at=ctx.now + timedelta(hours=14),
        title="Legionarios del finde",
        template="legionarios",
        data={"players": rows, "bajada": "Así les fue a los paraguayos en el exterior",
              "fecha_py": ctx.clock.today_local().strftime("%d/%m")},
        n_slides=1,
    )
    return 1 if enqueue(ctx, cand) else 0
