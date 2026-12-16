"""Pilar B: previas (y cartelera 'Agenda del día')."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from ..clock import parse_iso
from ..context import Context
from ..sources.apifootball import DISCARD_STATUSES, ApiFootballError, normalize_fixture
from ..state.models import FixtureState
from ..women import WOMEN_PENALTY, title_prefix
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)


def has_paraguayo(ctx: Context, data: dict[str, Any]) -> bool:
    """Juega un equipo paraguayo (liga PY, selección) o el club de un legionario de config/legionarios.yaml."""
    from .legionarios import load_players
    from .match_facts import _same_team

    if data.get("women"):
        return False   # el club de un legionario varón no hace «paraguayo» al partido femenino
    if str(data["league"].get("country", "")).lower() == "paraguay":
        return True
    names = [str(data["home"].get("name", "")), str(data["away"].get("name", ""))]
    if "Paraguay" in names:
        return True
    clubs = {str(p.get("team", "")) for p in load_players() if p.get("team")}
    return any(_same_team(c, n) for c in clubs for n in names)


def _priority(ctx: Context, data: dict[str, Any]) -> Literal["high", "normal"] | None:
    prio = _priority_base(ctx, data)
    # Femenino: nunca «high» (el masculino va primero); entra como «normal» solo si hay lugar.
    return "normal" if prio and data.get("women") else prio


def _priority_base(ctx: Context, data: dict[str, Any]) -> Literal["high", "normal"] | None:
    league = ctx.settings.league(int(data["league"]["id"]))
    if league is None:
        # Liga fuera de config/leagues.yaml: entra solo si juega un paraguayo (gratis: viene en la misma consulta del día).
        return "high" if has_paraguayo(ctx, data) else None
    from ..media.photos import fold

    names = {fold(str(data["home"].get("name", ""))), fold(str(data["away"].get("name", "")))}
    if any(fold(t) in n for t in ctx.settings.high_priority_teams for n in names):
        return "high"
    return "high" if league.get("priority") == "high" else "normal"


def load_daily_fixtures(ctx: Context, refresh: bool = False) -> int:
    """Una petición: fixtures de hoy (hora PY), filtrados por config/leagues.yaml."""
    assert ctx.api is not None
    tz = ZoneInfo(ctx.settings.timezone)
    raw = ctx.api.fixtures_by_date(ctx.clock.today_local(), ctx.settings.timezone)
    added = 0
    for r in raw:
        data = normalize_fixture(r, tz)
        prio = _priority(ctx, data)
        if prio is None:
            continue
        fid = str(data["fixture_id"])
        existing = ctx.state.fixtures.get(fid)
        if existing is not None:
            existing.kickoff_utc = str(data["kickoff_utc"])
            existing.status = str(data["status"])
            existing.data = data
            if prio == "high":
                existing.priority = "high"   # p. ej. se sumó un equipo grande a la lista
            existing.paraguayo = has_paraguayo(ctx, data)
            continue
        ctx.state.fixtures[fid] = FixtureState(
            league_id=int(data["league"]["id"]),
            league_name=str(data["league"]["name"]),
            priority=prio,
            paraguayo=has_paraguayo(ctx, data),
            kickoff_utc=str(data["kickoff_utc"]),
            status=str(data["status"]),
            home=str(data["home"]["name"]),
            away=str(data["away"]["name"]),
            date_py=str(data["date_py"]),
            data=data,
        )
        added += 1
    log.info("fixtures del día: %s nuevos (refresh=%s)", added, refresh)
    if not refresh:
        _maybe_agenda(ctx)
    return added


def _maybe_agenda(ctx: Context) -> None:
    cfg = ctx.settings.section("previa")
    today = ctx.today_py
    todays = [
        (fid, f) for fid, f in ctx.state.fixtures.items()
        if f.date_py == today and f.previa == "PENDING" and f.status == "NS"
        and (f.priority == "high" or cfg.get("agenda_includes_normal", True))
    ]
    if len(todays) <= int(cfg.get("agenda_threshold", 3)):
        return
    # primero los de prioridad alta, después por horario; la cartelera muestra hasta 12
    todays.sort(key=lambda x: (bool(x[1].data.get("women")), x[1].priority != "high", x[1].kickoff_utc))
    todays = sorted(todays[:12], key=lambda x: x[1].kickoff_utc)
    first_kick = parse_iso(todays[0][1].kickoff_utc)
    assert first_kick is not None
    expires = first_kick - timedelta(minutes=int(cfg.get("expires_minutes_before", 15)))
    if expires <= ctx.now:
        return
    fixtures = [f.data for _, f in todays]
    cand = Candidate(
        dedupe_key=f"AGENDA:{today}",
        pillar="AGENDA",
        priority_score=int(ctx.settings.get("planner", "priority", {}).get("AGENDA", 72)),
        expires_at=expires,
        title="Agenda del día",
        template="agenda",
        data={"fecha_py": fixtures[0].get("fecha_py", today), "fixtures": fixtures,
              "bajada": f"{len(fixtures)} partidos para seguir hoy"},
        n_slides=1,
        meta={"fixture_ids": [fid for fid, _ in todays]},
    )
    if enqueue(ctx, cand):
        for _, f in todays:
            f.previa = "IN_AGENDA"


def previa_candidates(ctx: Context) -> int:
    cfg = ctx.settings.section("previa")
    due = timedelta(minutes=int(cfg.get("due_minutes_before", 120)))
    exp = timedelta(minutes=int(cfg.get("expires_minutes_before", 15)))
    include_normal = bool(cfg.get("include_normal", False))
    now = ctx.now
    n = 0
    for fid, f in ctx.state.fixtures.items():
        if f.previa != "PENDING" or (f.priority != "high" and not include_normal):
            continue
        kick = parse_iso(f.kickoff_utc)
        if kick is None:
            continue
        if now >= kick - exp:
            f.previa = "EXPIRED"
            continue
        if now < kick - due:
            continue
        cand = Candidate(
            dedupe_key=f"PREVIA:{fid}",
            pillar="PREVIA",
            priority_score=int(ctx.settings.get("planner", "priority", {}).get("PREVIA", 70))
            - (WOMEN_PENALTY if f.data.get("women") else 0),
            expires_at=kick - exp,
            title=f"{title_prefix(f.data)}{f.home} vs {f.away}",
            high=f.priority == "high",
            template="previa",
            data=f.data,
            n_slides=1,
            meta={"fixture_id": int(fid)},
        )
        if enqueue(ctx, cand):
            f.previa = "QUEUED"
            n += 1
    return n


def confirm_previa(ctx: Context, fixture_id: int) -> bool:
    """Reconsulta el partido antes de publicar. False si no hay que publicar ahora."""
    if ctx.api is None:
        return True
    f = ctx.state.fixtures.get(str(fixture_id))
    try:
        raw = ctx.api.fixture(fixture_id)
    except ApiFootballError as exc:
        log.warning("no se pudo reconfirmar %s: %s", fixture_id, exc)
        return True   # mejor publicar con los datos del día que perder la previa
    if raw is None:
        return False
    data = normalize_fixture(raw, ZoneInfo(ctx.settings.timezone))
    status = str(data["status"])
    if f is not None:
        f.status = status
    if status in DISCARD_STATUSES:
        if f is not None:
            f.previa = "SKIPPED"
        ctx.discard(f"PREVIA:{fixture_id}", f"partido {status}")
        return False
    if status != "NS":
        if f is not None:
            f.previa = "EXPIRED"
        return False
    if f is not None and data["kickoff_utc"] != f.kickoff_utc:
        log.info("partido %s cambió de hora: se replanifica", fixture_id)
        f.kickoff_utc = str(data["kickoff_utc"])
        f.data = data
        f.previa = "PENDING"
        return False
    return True
