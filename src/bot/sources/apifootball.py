"""Cliente de API-Football v3 con control de presupuesto y normalización de datos."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ..clock import iso, parse_iso
from ..women import apply_women

log = logging.getLogger(__name__)

FINAL_STATUSES = {"FT", "AET", "PEN"}
DISCARD_STATUSES = {"PST", "CANC", "ABD", "AWD", "WO"}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

STAT_LABELS = {
    "Ball Possession": "Posesión",
    "Total Shots": "Tiros",
    "Shots on Goal": "Tiros al arco",
    "Corner Kicks": "Córners",
    "Fouls": "Faltas",
    "Offsides": "Fuera de juego",
}


class ApiFootballError(RuntimeError):
    pass


class BudgetExhausted(ApiFootballError):
    pass


class ApiFootball:
    def __init__(
        self,
        key: str,
        base_url: str = "https://v3.football.api-sports.io",
        client: httpx.Client | None = None,
        on_remaining: Callable[[int], None] | None = None,
    ) -> None:
        self.key = key
        self.base = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=20)
        self.on_remaining = on_remaining
        self.remaining: int | None = None
        self.calls = 0

    def get(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        r = self.client.get(f"{self.base}/{path.lstrip('/')}", params=params, headers={"x-apisports-key": self.key})
        self.calls += 1
        rem = r.headers.get("x-ratelimit-requests-remaining")
        if rem is not None and rem.lstrip("-").isdigit():
            self.remaining = int(rem)
            if self.on_remaining:
                self.on_remaining(self.remaining)
        if r.status_code == 429:
            raise BudgetExhausted("API-Football 429: límite por minuto o diario")
        if r.status_code != 200:
            raise ApiFootballError(f"API-Football HTTP {r.status_code}")
        body = r.json()
        errors = body.get("errors")
        if errors:
            text = str(errors)
            if "limit" in text.lower() or "requests" in text.lower():
                raise BudgetExhausted(text[:300])
            raise ApiFootballError(text[:300])
        return list(body.get("response", []))

    # ---- endpoints ----------------------------------------------------------------
    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        return self.get("fixtures", {"date": day.isoformat(), "timezone": tz})

    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]:
        return self.get("fixtures", {"ids": "-".join(str(i) for i in ids)})

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        res = self.get("fixtures", {"id": fixture_id})
        return res[0] if res else None

    def standings(self, league_id: int, season: int) -> list[dict[str, Any]]:
        return self.get("standings", {"league": league_id, "season": season})

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        res = self.get("fixtures", {"team": team_id, "last": 1})
        return res[0] if res else None

    def next_fixture(self, team_id: int) -> dict[str, Any] | None:
        res = self.get("fixtures", {"team": team_id, "next": 1})
        return res[0] if res else None


# ---- normalización --------------------------------------------------------------------
def fecha_py(dt: datetime, tz: ZoneInfo) -> str:
    loc = dt.astimezone(tz)
    return f"{DIAS[loc.weekday()]} {loc.day:02d}/{loc.month:02d}"


def normalize_fixture(raw: dict[str, Any], tz: ZoneInfo) -> dict[str, Any]:
    fx = raw.get("fixture", {})
    lg = raw.get("league", {})
    teams = raw.get("teams", {})
    kickoff = parse_iso(fx.get("date")) or datetime.fromtimestamp(int(fx.get("timestamp", 0)), tz=ZoneInfo("UTC"))
    venue = fx.get("venue") or {}
    return apply_women({
        "fixture_id": int(fx.get("id", 0)),
        "status": (fx.get("status") or {}).get("short", "NS"),
        "kickoff_utc": iso(kickoff),
        "hora_py": kickoff.astimezone(tz).strftime("%H:%M"),
        "fecha_py": fecha_py(kickoff, tz),
        "date_py": kickoff.astimezone(tz).date().isoformat(),
        "venue": venue.get("name"),
        "city": venue.get("city"),
        "league": {
            "id": int(lg.get("id", 0)),
            "name": lg.get("name", ""),
            "logo": lg.get("logo"),
            "round": lg.get("round"),
            "season": lg.get("season"),
            "country": lg.get("country"),
        },
        "home": {"id": (teams.get("home") or {}).get("id"), "name": (teams.get("home") or {}).get("name", ""),
                 "logo": (teams.get("home") or {}).get("logo")},
        "away": {"id": (teams.get("away") or {}).get("id"), "name": (teams.get("away") or {}).get("name", ""),
                 "logo": (teams.get("away") or {}).get("logo")},
        "goals": raw.get("goals") or {"home": None, "away": None},
        "penalties": ((raw.get("score") or {}).get("penalty") or None),
    })


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    s = str(value).replace("%", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def extract_events(raw: dict[str, Any]) -> list[dict[str, Any]]:
    home_id = ((raw.get("teams") or {}).get("home") or {}).get("id")
    out = []
    for e in raw.get("events", []) or []:
        etype, detail = e.get("type"), e.get("detail", "")
        kind = None
        if etype == "Goal" and detail != "Missed Penalty":
            kind = {"Own Goal": "own_goal", "Penalty": "penalty"}.get(detail, "goal")
        elif etype == "Card" and detail in ("Red Card", "Second Yellow card"):
            kind = "red"
        if kind is None:
            continue
        t = e.get("time") or {}
        minute = str(t.get("elapsed", ""))
        if t.get("extra"):
            minute += f"+{t['extra']}"
        ev = {
            "minute": minute,
            "type": kind,
            "player": (e.get("player") or {}).get("name", ""),
            "team": "home" if (e.get("team") or {}).get("id") == home_id else "away",
        }
        assist = str((e.get("assist") or {}).get("name") or "").strip()
        if kind in ("goal", "penalty") and assist:
            ev["assist"] = assist
        out.append(ev)
    return out


def extract_yellows(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Amarillas del partido (las rojas ya van en extract_events)."""
    home_id = ((raw.get("teams") or {}).get("home") or {}).get("id")
    out = []
    for e in raw.get("events", []) or []:
        if e.get("type") == "Card" and e.get("detail") == "Yellow Card":
            t = e.get("time") or {}
            out.append({"minute": str(t.get("elapsed", "")), "player": (e.get("player") or {}).get("name", ""),
                        "team": "home" if (e.get("team") or {}).get("id") == home_id else "away"})
    return out


def extract_stats(raw: dict[str, Any]) -> list[dict[str, Any]]:
    stats = raw.get("statistics") or []
    if len(stats) < 2:
        return []
    home = {s["type"]: s.get("value") for s in stats[0].get("statistics", [])}
    away = {s["type"]: s.get("value") for s in stats[1].get("statistics", [])}
    out = []
    for key, label in STAT_LABELS.items():
        if key in home and key in away and home[key] is not None and away[key] is not None:
            out.append({"label": label, "home": str(home[key]), "away": str(away[key]),
                        "home_num": _num(home[key]), "away_num": _num(away[key])})
    return out


def standings_rows(raw: list[dict[str, Any]], highlight_ids: set[int]) -> list[dict[str, Any]]:
    if not raw:
        return []
    groups = ((raw[0].get("league") or {}).get("standings")) or []
    for group in groups:
        ids = {(row.get("team") or {}).get("id") for row in group}
        if highlight_ids & ids or len(groups) == 1:
            return [{
                "rank": row.get("rank"),
                "team": (row.get("team") or {}).get("name", ""),
                "team_id": (row.get("team") or {}).get("id"),
                "points": row.get("points"),
                "played": (row.get("all") or {}).get("played"),
                "highlight": (row.get("team") or {}).get("id") in highlight_ids,
            } for row in group]
    return []
