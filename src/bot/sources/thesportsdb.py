"""Proveedor gratuito TheSportsDB (API v1, clave pública "123").

Adapta las respuestas al mismo formato que API-Football para que los pilares no cambien.
Limitaciones del plan gratuito [VERIFICADO — thesportsdb.com/documentation, dic. 2026]:
30 peticiones/min, `eventsday` devuelve pocos eventos por llamada, `lookuptable` solo para ligas
destacadas, sin livescores. La cobertura de ligas chicas (p. ej. Paraguay) puede estar atrasada:
probalo con `python -m bot probe`.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

import httpx

from .apifootball import ApiFootballError

log = logging.getLogger(__name__)

STATUS_MAP = {
    "FT": "FT", "MATCH FINISHED": "FT", "AET": "AET", "AFTER EXTRA TIME": "AET", "PEN": "PEN",
    "AFTER PENALTIES": "PEN", "NS": "NS", "NOT STARTED": "NS", "": "NS", "TIME TO BE DEFINED": "TBD",
    "POSTPONED": "PST", "PST": "PST", "CANCELLED": "CANC", "CANC": "CANC", "ABANDONED": "ABD", "ABD": "ABD",
    "1H": "1H", "HT": "HT", "2H": "2H", "ET": "ET", "P": "P", "LIVE": "LIVE",
}
STAT_KEYS = {
    "Ball Possession": "Ball Possession", "Total Shots": "Total Shots", "Shots on Goal": "Shots on Goal",
    "Shots on Target": "Shots on Goal", "Corner Kicks": "Corner Kicks", "Corners": "Corner Kicks",
}


def _int(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


class TheSportsDB:
    """Implementa la misma interfaz que ApiFootball (fixtures_by_date, fixture, standings...)."""

    def __init__(self, leagues: list[dict[str, Any]], key: str = "123",
                 base_url: str = "https://www.thesportsdb.com/api/v1/json",
                 client: httpx.Client | None = None, min_interval: float | None = None,
                 sleep: Any = None) -> None:
        import time as _time

        self.base = f"{base_url.rstrip('/')}/{key or '123'}"
        # clave pública compartida: 30 pedidos/min como mucho → espaciado entre pedidos
        self.min_interval = (2.2 if (key or "123") == "123" else 0.0) if min_interval is None else min_interval
        self._sleep = sleep or _time.sleep
        self._mono = _time.monotonic
        self._last = -1e9
        self.client = client or httpx.Client(timeout=20)
        # tsdb_id -> id interno (el de leagues.yaml, que es el de API-Football)
        self.map = {str(lg["tsdb_id"]): int(lg["id"]) for lg in leagues if lg.get("tsdb_id")}
        self.remaining: int | None = None
        self.calls = 0
        self.rate_limited = False   # un 429 que sobrevive al reintento: no se insiste más en esta corrida

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.rate_limited:
            # La clave pública es compartida: si ya dio 429 tras esperar, cada pedido más costaría ~30 s y el
            # run podía pasar los 12 min del workflow, que lo cancela sin guardar el estado (botones "ya no disponible").
            raise ApiFootballError("TheSportsDB 429: límite de 30 peticiones por minuto (se omite el resto del run)")
        for attempt in range(2):
            wait = self.min_interval - (self._mono() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = self._mono()
            r = self.client.get(f"{self.base}/{endpoint}", params=params)
            self.calls += 1
            if r.status_code != 429 or attempt == 1 or not self.min_interval:
                break
            self._sleep(30.0)   # límite por minuto: una espera y un reintento
        if r.status_code == 429:
            self.rate_limited = True
            raise ApiFootballError("TheSportsDB 429: límite de 30 peticiones por minuto")
        if r.status_code != 200:
            raise ApiFootballError(f"TheSportsDB HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as exc:
            raise ApiFootballError("TheSportsDB devolvió algo que no es JSON") from exc
        return body if isinstance(body, dict) else {}

    # ---- adaptación ---------------------------------------------------------------
    def _to_raw(self, e: dict[str, Any]) -> dict[str, Any]:
        ts = e.get("strTimestamp") or f"{e.get('dateEvent')}T{e.get('strTime') or '00:00:00'}"
        kick = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if kick.tzinfo is None:
            kick = kick.replace(tzinfo=UTC)
        status = STATUS_MAP.get(str(e.get("strStatus") or "").upper(), str(e.get("strStatus") or "NS"))
        if str(e.get("strPostponed", "no")).lower() == "yes":
            status = "PST"
        league_id = self.map.get(str(e.get("idLeague")), _int(e.get("idLeague")) or 0)
        return {
            "fixture": {"id": _int(e.get("idEvent")), "date": kick.isoformat(), "status": {"short": status},
                        "venue": {"name": e.get("strVenue") or None, "city": e.get("strCity") or None}},
            "league": {"id": league_id, "name": e.get("strLeague", ""), "logo": e.get("strLeagueBadge"),
                       "round": f"Fecha {e['intRound']}" if e.get("intRound") else None,
                       "season": e.get("strSeason"), "country": e.get("strCountry"),
                       "tsdb_id": e.get("idLeague")},
            "teams": {"home": {"id": _int(e.get("idHomeTeam")), "name": e.get("strHomeTeam", ""),
                               "logo": e.get("strHomeTeamBadge")},
                      "away": {"id": _int(e.get("idAwayTeam")), "name": e.get("strAwayTeam", ""),
                               "logo": e.get("strAwayTeamBadge")}},
            "goals": {"home": _int(e.get("intHomeScore")), "away": _int(e.get("intAwayScore"))},
            "score": {"penalty": None},
        }

    # ---- interfaz de proveedor ------------------------------------------------------
    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tsdb_id in self.map:
            try:
                events = self._get("eventsday.php", {"d": day.isoformat(), "l": tsdb_id}).get("events") or []
            except ApiFootballError as exc:
                log.warning("TheSportsDB liga %s: %s", tsdb_id, exc)
                continue
            out += [self._to_raw(e) for e in events]
        return out

    def season_events(self, tsdb_league_id: int | str, season: str) -> list[dict[str, Any]]:
        """Partidos de una temporada (calendario). Plan gratis: puede venir incompleto o vacío; [] si falla."""
        try:
            events = self._get("eventsseason.php", {"id": tsdb_league_id, "s": season}).get("events") or []
        except ApiFootballError as exc:
            log.warning("TheSportsDB temporada %s %s: %s", tsdb_league_id, season, exc)
            return []
        return [e for e in events if isinstance(e, dict)]

    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]:
        out = []
        for i in ids:
            ev = self._get("lookupevent.php", {"id": i}).get("events") or []
            out += [self._to_raw(e) for e in ev[:1]]
        return out

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        ev = self._get("lookupevent.php", {"id": fixture_id}).get("events") or []
        if not ev:
            return None
        raw = self._to_raw(ev[0])
        home_id = raw["teams"]["home"]["id"]
        events = []
        try:
            for t in self._get("lookuptimeline.php", {"id": fixture_id}).get("timeline") or []:
                kind, detail = str(t.get("strTimeline", "")), str(t.get("strTimelineDetail", ""))
                if kind == "Goal":
                    api_detail = {"Penalty": "Penalty", "Own Goal": "Own Goal"}.get(detail, "Normal Goal")
                    events.append(self._ev(t, "Goal", api_detail, home_id))
                elif kind == "Card" and "Red" in detail:
                    events.append(self._ev(t, "Card", "Red Card", home_id))
                elif kind == "Card" and "Yellow" in detail:
                    events.append(self._ev(t, "Card", "Yellow Card", home_id))
        except ApiFootballError as exc:
            log.info("timeline no disponible: %s", exc)
        raw["events"] = events
        stats: dict[str, dict[str, Any]] = {}
        try:
            for s in self._get("lookupeventstats.php", {"id": fixture_id}).get("eventstats") or []:
                key = STAT_KEYS.get(str(s.get("strStat", "")))
                if key:
                    stats[key] = {"home": s.get("intHome"), "away": s.get("intAway")}
        except ApiFootballError as exc:
            log.info("estadísticas no disponibles: %s", exc)
        if stats:
            def fmt(k: str, v: Any) -> Any:
                return f"{v}%" if k == "Ball Possession" and v not in (None, "") and "%" not in str(v) else v
            raw["statistics"] = [
                {"team": {"id": home_id}, "statistics": [{"type": k, "value": fmt(k, v["home"])} for k, v in stats.items()]},
                {"team": {"id": raw["teams"]["away"]["id"]},
                 "statistics": [{"type": k, "value": fmt(k, v["away"])} for k, v in stats.items()]},
            ]
        else:
            raw["statistics"] = []
        return raw

    @staticmethod
    def _ev(t: dict[str, Any], etype: str, detail: str, home_id: int | None) -> dict[str, Any]:
        is_home = str(t.get("strHome", "")).lower() == "yes" or _int(t.get("idTeam")) == home_id
        ev: dict[str, Any] = {"time": {"elapsed": _int(t.get("intTime")), "extra": None},
                              "team": {"id": home_id if is_home else -1},
                              "player": {"name": t.get("strPlayer", "")}, "type": etype, "detail": detail}
        if t.get("strAssist"):
            ev["assist"] = {"name": str(t["strAssist"])}
        return ev

    def standings(self, league_id: int, season: int | str | None) -> list[dict[str, Any]]:
        tsdb = next((k for k, v in self.map.items() if v == league_id), None)
        if tsdb is None:
            return []
        params: dict[str, Any] = {"l": tsdb}
        if season:
            params["s"] = season
        rows = self._get("lookuptable.php", params).get("table") or []
        group = [{"rank": _int(r.get("intRank")), "team": {"id": _int(r.get("idTeam")), "name": r.get("strTeam", "")},
                  "points": _int(r.get("intPoints")), "all": {"played": _int(r.get("intPlayed"))}} for r in rows]
        return [{"league": {"id": league_id, "standings": [group]}}] if group else []

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        ev = self._get("eventslast.php", {"id": team_id}).get("results") or []
        return self._to_raw(ev[0]) if ev else None

    def next_fixture(self, team_id: int) -> dict[str, Any] | None:
        ev = self._get("eventsnext.php", {"id": team_id}).get("events") or []
        return self._to_raw(ev[0]) if ev else None
