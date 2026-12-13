"""Proveedor gratuito ESPN (API pública del sitio, sin clave) para fixtures, resultados, goles y tablas.

No es una API oficial documentada: es la que usa espn.com (site.api.espn.com). Es gratis y sin registro,
pero ESPN puede cambiarla sin aviso; por eso queda con TheSportsDB como respaldo (SPORTS_PROVIDER=auto).
Ligas por `espn_slug` en config/leagues.yaml (p. ej. par.1 = Primera División de Paraguay).
Adapta las respuestas al mismo formato que API-Football para que los pilares no cambien.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .provider import SportsProvider

import logging
from datetime import UTC, date, datetime
from typing import Any

import httpx

from .apifootball import ApiFootballError

log = logging.getLogger(__name__)

SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/soccer"

STATUS_BY_NAME = {
    "STATUS_SCHEDULED": "NS", "STATUS_FIRST_HALF": "1H", "STATUS_HALFTIME": "HT", "STATUS_SECOND_HALF": "2H",
    "STATUS_END_OF_REGULATION": "ET", "STATUS_OVERTIME": "ET", "STATUS_FIRST_HALF_EXTRA_TIME": "ET",
    "STATUS_SECOND_HALF_EXTRA_TIME": "ET", "STATUS_HALFTIME_ET": "ET", "STATUS_END_EXTRA_TIME": "ET",
    "STATUS_SHOOTOUT": "P", "STATUS_FULL_TIME": "FT", "STATUS_FINAL": "FT", "STATUS_FINAL_AET": "AET",
    "STATUS_FINAL_PEN": "PEN", "STATUS_POSTPONED": "PST", "STATUS_CANCELED": "CANC", "STATUS_ABANDONED": "ABD",
    "STATUS_SUSPENDED": "SUSP", "STATUS_DELAYED": "PST",
}
STAT_KEYS = {
    "possessionPct": "Ball Possession", "totalShots": "Total Shots", "shotsOnTarget": "Shots on Goal",
    "wonCorners": "Corner Kicks", "foulsCommitted": "Fouls",
}


def _int(v: Any) -> int | None:
    try:
        return int(float(v)) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class ESPN:
    """Misma interfaz que ApiFootball / TheSportsDB."""

    def __init__(self, leagues: list[dict[str, Any]], client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0 (football-news-bot)"})
        # slug de ESPN -> id interno (el de leagues.yaml)
        self.map: dict[str, int] = {}
        for lg in leagues:
            slug = lg.get("espn_slug")
            if slug and slug not in self.map:
                self.map[str(slug)] = int(lg["id"])
        self.slug_of_event: dict[int, str] = {}
        self.remaining: int | None = None
        self.calls = 0

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            r = self.client.get(url, params=params or {})
        except httpx.HTTPError as exc:
            raise ApiFootballError(f"ESPN sin conexión ({type(exc).__name__})") from exc
        self.calls += 1
        if r.status_code != 200:
            raise ApiFootballError(f"ESPN HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as exc:
            raise ApiFootballError("ESPN devolvió algo que no es JSON") from exc
        return body if isinstance(body, dict) else {}

    # ---- adaptación ---------------------------------------------------------------
    def _to_raw(self, ev: dict[str, Any], slug: str, league: dict[str, Any] | None = None) -> dict[str, Any]:
        comp = (ev.get("competitions") or [{}])[0]
        status = (comp.get("status") or ev.get("status") or {}).get("type") or {}
        short = STATUS_BY_NAME.get(str(status.get("name", "")), "")
        if not short:
            state = str(status.get("state", "pre"))
            short = {"pre": "NS", "in": "LIVE", "post": "FT"}.get(state, "NS")
        teams: dict[str, dict[str, Any]] = {}
        goals: dict[str, int | None] = {"home": None, "away": None}
        pens: dict[str, int | None] = {"home": None, "away": None}
        for c in comp.get("competitors", []) or []:
            side = "home" if c.get("homeAway") == "home" else "away"
            t = c.get("team") or {}
            logo = t.get("logo") or ((t.get("logos") or [{}])[0]).get("href")
            teams[side] = {"id": _int(t.get("id")), "name": t.get("displayName") or t.get("name") or "", "logo": logo}
            score = c.get("score")
            if isinstance(score, dict):
                score = score.get("value", score.get("displayValue"))
            goals[side] = _int(score) if short not in ("NS", "PST", "CANC", "TBD") else None
            pens[side] = _int(c.get("shootoutScore"))
        lg = league or {}
        when = ev.get("date") or comp.get("date")
        kick = datetime.fromisoformat(str(when).replace("Z", "+00:00")) if when else datetime.now(UTC)
        if kick.tzinfo is None:
            kick = kick.replace(tzinfo=UTC)
        venue = comp.get("venue") or {}
        eid = _int(ev.get("id")) or 0
        self.slug_of_event[eid] = slug
        logos = lg.get("logos") or [{}]
        season = (ev.get("season") or lg.get("season") or {}).get("year")
        return {
            "fixture": {"id": eid, "date": kick.isoformat(), "status": {"short": short},
                        "venue": {"name": venue.get("fullName"), "city": (venue.get("address") or {}).get("city")}},
            "league": {"id": self.map.get(slug, 0), "name": lg.get("name") or "", "logo": logos[0].get("href"),
                       "round": None, "season": season, "espn_slug": slug},
            "teams": {"home": teams.get("home", {"id": None, "name": "", "logo": None}),
                      "away": teams.get("away", {"id": None, "name": "", "logo": None})},
            "goals": goals,
            "score": {"penalty": pens if pens["home"] is not None else None},
        }

    # ---- interfaz de proveedor ------------------------------------------------------
    def fixtures_by_date_slug(self, slug: str, day: date) -> list[dict[str, Any]]:
        body = self._get(f"{SITE}/{slug}/scoreboard", {"dates": day.strftime("%Y%m%d")})
        league = (body.get("leagues") or [{}])[0]
        return [self._to_raw(e, slug, league) for e in body.get("events", []) or []]

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for slug in self.map:
            try:
                out += self.fixtures_by_date_slug(slug, day)
            except ApiFootballError as exc:
                log.warning("ESPN %s: %s", slug, exc)
        return out

    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]:
        out = []
        for i in ids:
            fx = self._summary_raw(i, with_details=False)
            if fx:
                out.append(fx)
        return out

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        return self._summary_raw(fixture_id, with_details=True)

    def _summary_raw(self, fixture_id: int, with_details: bool) -> dict[str, Any] | None:
        slugs = [self.slug_of_event[fixture_id]] if fixture_id in self.slug_of_event else list(self.map)
        for slug in slugs:
            try:
                body = self._get(f"{SITE}/{slug}/summary", {"event": fixture_id})
            except ApiFootballError:
                continue
            header = body.get("header") or {}
            comps = header.get("competitions") or []
            if not comps:
                continue
            ev = {"id": header.get("id") or fixture_id, "date": comps[0].get("date"), "competitions": comps,
                  "season": header.get("season")}
            raw = self._to_raw(ev, slug, header.get("league") or {})
            if not with_details:
                return raw
            home_id = raw["teams"]["home"]["id"]
            events = []
            for k in body.get("keyEvents", []) or []:
                ktype = str((k.get("type") or {}).get("type", "")).lower()
                text = str((k.get("type") or {}).get("text", "")).lower()
                players = [str(((p.get("athlete") or {}).get("displayName")) or "") for p in k.get("participants", []) or []]
                minute = _int(str((k.get("clock") or {}).get("displayValue", "")).split("'")[0].split("+")[0])
                extra = None
                disp = str((k.get("clock") or {}).get("displayValue", ""))
                if "+" in disp:
                    extra = _int(disp.split("+")[1].replace("'", ""))
                team = _int((k.get("team") or {}).get("id"))
                side_id = home_id if team == home_id else -1
                if k.get("scoringPlay") or "goal" in ktype:
                    detail = "Own Goal" if "own" in ktype or "own" in text else \
                        "Penalty" if "penalty" in ktype or "penalty" in text else "Normal Goal"
                    if "shootout" in ktype or "shootout" in text:
                        continue
                    events.append({"time": {"elapsed": minute, "extra": extra}, "team": {"id": side_id},
                                   "player": {"name": players[0] if players else ""}, "type": "Goal", "detail": detail})
                elif "red" in ktype or "red card" in text:
                    events.append({"time": {"elapsed": minute, "extra": extra}, "team": {"id": side_id},
                                   "player": {"name": players[0] if players else ""}, "type": "Card",
                                   "detail": "Red Card"})
            raw["events"] = events
            stats = []
            for t in (body.get("boxscore") or {}).get("teams", []) or []:
                tid = _int((t.get("team") or {}).get("id"))
                items = []
                for s in t.get("statistics", []) or []:
                    key = STAT_KEYS.get(str(s.get("name", "")))
                    if not key:
                        continue
                    val: Any = s.get("displayValue")
                    if key == "Ball Possession" and val not in (None, "") and "%" not in str(val):
                        val = f"{round(float(val))}%"
                    items.append({"type": key, "value": val})
                if items:
                    stats.append({"team": {"id": home_id if tid == home_id else raw["teams"]["away"]["id"]},
                                  "statistics": items})
            raw["statistics"] = stats
            return raw
        return None

    def standings(self, league_id: int, season: Any) -> list[dict[str, Any]]:
        slug = next((s for s, i in self.map.items() if i == league_id), None)
        if slug is None:
            return []
        try:
            body = self._get(f"{STANDINGS}/{slug}/standings")
        except ApiFootballError as exc:
            log.info("tabla ESPN %s: %s", slug, exc)
            return []
        groups = []
        for child in body.get("children", []) or [body]:
            entries = ((child.get("standings") or {}).get("entries")) or []
            rows: list[dict[str, Any]] = []
            for e in entries:
                st = {s.get("name"): s.get("value") for s in e.get("stats", []) or []}
                t = e.get("team") or {}
                rows.append({"rank": _int(st.get("rank")), "team": {"id": _int(t.get("id")), "name": t.get("displayName", "")},
                             "points": _int(st.get("points")), "all": {"played": _int(st.get("gamesPlayed"))}})
            rows.sort(key=lambda r: int(r["rank"] or 99))
            if rows:
                groups.append(rows)
        return [{"league": {"id": league_id, "standings": groups}}] if groups else []

    def _team_schedule(self, team_id: int) -> list[dict[str, Any]]:
        for slug in self.map:
            try:
                body = self._get(f"{SITE}/{slug}/teams/{team_id}/schedule")
            except ApiFootballError:
                continue
            events = body.get("events") or []
            if events:
                return [self._to_raw(e, slug, (body.get("leagues") or [{}])[0] if body.get("leagues") else {})
                        for e in events]
        return []

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        done = [f for f in self._team_schedule(team_id) if f["fixture"]["status"]["short"] in ("FT", "AET", "PEN")]
        return max(done, key=lambda f: f["fixture"]["date"]) if done else None

    def next_fixture(self, team_id: int) -> dict[str, Any] | None:
        body_slugs = list(self.map)
        for slug in body_slugs:
            try:
                body = self._get(f"{SITE}/{slug}/teams/{team_id}/schedule", {"fixture": "true"})
            except ApiFootballError:
                continue
            events = [self._to_raw(e, slug) for e in body.get("events") or []]
            upcoming = [f for f in events if f["fixture"]["status"]["short"] in ("NS", "TBD")]
            if upcoming:
                return min(upcoming, key=lambda f: f["fixture"]["date"])
        return None


class FallbackProvider:
    """Fuente principal primero (API-Football o ESPN); si no responde, TheSportsDB. Los IDs de TheSportsDB se desplazan para no chocar."""

    OFFSET = 10_000_000_000

    def __init__(self, primary: SportsProvider, backup: Any) -> None:
        self.primary = primary
        self.backup = backup
        self.remaining: int | None = None

    @property
    def calls(self) -> int:
        return int(getattr(self.primary, "calls", 0)) + int(getattr(self.backup, "calls", 0))

    def _shift(self, raw: dict[str, Any] | None) -> dict[str, Any] | None:
        if raw is not None:
            raw["fixture"]["id"] = int(raw["fixture"]["id"] or 0) + self.OFFSET
        return raw

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        try:
            got = self.primary.fixtures_by_date(day, tz)
        except Exception as exc:  # noqa: BLE001
            if self.backup is None:
                raise
            log.warning("fuente principal falló (%s): se usa TheSportsDB", str(exc)[:120])
            got = []
        if got or self.backup is None:
            return got
        log.info("ESPN sin partidos para %s: se consulta TheSportsDB", day)
        return [r for r in (self._shift(x) for x in self.backup.fixtures_by_date(day, tz)) if r]

    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]:
        mine = [i for i in ids if i < self.OFFSET]
        theirs = [i - self.OFFSET for i in ids if i >= self.OFFSET]
        out = self.primary.fixtures_by_ids(mine) if mine else []
        if theirs and self.backup is not None:
            out += [r for r in (self._shift(x) for x in self.backup.fixtures_by_ids(theirs)) if r]
        return out

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        if fixture_id >= self.OFFSET:
            return self._shift(self.backup.fixture(fixture_id - self.OFFSET)) if self.backup else None
        return self.primary.fixture(fixture_id)

    def standings(self, league_id: int, season: Any) -> list[dict[str, Any]]:
        # API-Football Free no da la temporada actual por liga ("try from 2022 to 2024"): tabla de TheSportsDB.
        try:
            got = self.primary.standings(league_id, season)
        except Exception as exc:  # noqa: BLE001
            log.info("tabla %s: fuente principal sin acceso (%s), se usa TheSportsDB", league_id, str(exc)[:120])
            got = []
        return got or (self.backup.standings(league_id, season) if self.backup else [])

    # Los legionarios llevan IDs de club de TheSportsDB (tsdb_team_id): se consultan ahí, que además no gasta cupo.
    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        if self.backup is None:
            return self.primary.last_fixture(team_id)
        return self._shift(self.backup.last_fixture(team_id))

    def next_fixture(self, team_id: int) -> dict[str, Any] | None:
        if self.backup is None:
            return self.primary.next_fixture(team_id)
        return self._shift(self.backup.next_fixture(team_id))
