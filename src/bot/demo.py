"""Datos simulados de API-Football y RSS para DRY_RUN offline, demo y tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .clock import iso
from .sources.apifootball import ApiFootball
from .sources.rss import NewsItem

TEAMS = {
    1: ("Olimpia", None), 2: ("Cerro Porteño", None), 3: ("Libertad", None), 4: ("Guaraní", None),
    5: ("Nacional", None), 6: ("Sportivo Luqueño", None), 7: ("Arsenal", None), 8: ("Chelsea", None),
}


def fixture(fid: int, league_id: int, league_name: str, home: int, away: int, kickoff: datetime,
            status: str = "NS", goals: tuple[int | None, int | None] = (None, None), season: int = 2026,
            with_detail: bool = False) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "fixture": {"id": fid, "date": iso(kickoff), "status": {"short": status},
                    "venue": {"name": "Estadio Defensores del Chaco", "city": "Asunción"}},
        "league": {"id": league_id, "name": league_name, "logo": None, "round": "Fecha 18", "season": season,
                   "country": "Paraguay"},
        "teams": {"home": {"id": home, "name": TEAMS[home][0], "logo": TEAMS[home][1]},
                  "away": {"id": away, "name": TEAMS[away][0], "logo": TEAMS[away][1]}},
        "goals": {"home": goals[0], "away": goals[1]},
        "score": {"penalty": {"home": None, "away": None}},
    }
    if with_detail:
        raw["events"] = [
            {"time": {"elapsed": 23, "extra": None}, "team": {"id": home}, "player": {"name": "D. González"},
             "type": "Goal", "detail": "Normal Goal"},
            {"time": {"elapsed": 45, "extra": 2}, "team": {"id": away}, "player": {"name": "R. Sánchez"},
             "type": "Goal", "detail": "Penalty"},
            {"time": {"elapsed": 67, "extra": None}, "team": {"id": away}, "player": {"name": "M. Rojas"},
             "type": "Card", "detail": "Red Card"},
            {"time": {"elapsed": 81, "extra": None}, "team": {"id": home}, "player": {"name": "W. Ortiz"},
             "type": "Goal", "detail": "Normal Goal"},
        ]
        raw["statistics"] = [
            {"team": {"id": home}, "statistics": [
                {"type": "Ball Possession", "value": "58%"}, {"type": "Total Shots", "value": 14},
                {"type": "Shots on Goal", "value": 6}, {"type": "Corner Kicks", "value": 7}]},
            {"team": {"id": away}, "statistics": [
                {"type": "Ball Possession", "value": "42%"}, {"type": "Total Shots", "value": 8},
                {"type": "Shots on Goal", "value": 3}, {"type": "Corner Kicks", "value": 2}]},
        ]
    return raw


def standings(league_id: int) -> list[dict[str, Any]]:
    rows = []
    for rank, (tid, pts) in enumerate([(1, 40), (2, 38), (3, 33), (5, 29), (4, 27), (6, 22)], 1):
        rows.append({"rank": rank, "team": {"id": tid, "name": TEAMS[tid][0]}, "points": pts,
                     "all": {"played": 18}})
    return [{"league": {"id": league_id, "standings": [rows]}}]


class FakeApiFootball(ApiFootball):
    """Responde con datos simulados; el estado de los partidos depende de `now()`."""

    def __init__(self, clock_now: Any, base_kickoff: datetime) -> None:
        super().__init__("fake")
        self.now = clock_now
        self.kick = base_kickoff
        self.remaining = 7400

    def _status(self, kick: datetime) -> tuple[str, tuple[int | None, int | None]]:
        elapsed = (self.now() - kick).total_seconds() / 60
        if elapsed < 0:
            return "NS", (None, None)
        if elapsed < 110:
            return "2H", (1, 1)
        return "FT", (2, 1)

    def _all(self, detail: bool = False) -> list[dict[str, Any]]:
        k = self.kick
        out = []
        for fid, lg, lname, h, a, kick in [
            (1001, 250, "Primera División Paraguay - Apertura", 1, 2, k),
            (1002, 250, "Primera División Paraguay - Apertura", 3, 4, k + timedelta(minutes=30)),
            (1003, 250, "Primera División Paraguay - Apertura", 5, 6, k - timedelta(hours=2)),
            (1004, 250, "Primera División Paraguay - Apertura", 7, 8, k + timedelta(hours=1)),
            (2001, 39, "Premier League", 7, 8, k - timedelta(hours=6)),
        ]:
            st, goals = self._status(kick)
            out.append(fixture(fid, lg, lname, h, a, kick, st, goals, with_detail=detail))
        return out

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        kick = self.now() - timedelta(days=1, hours=3)
        rival = 8 if team_id != 8 else 7
        raw = fixture(3000 + team_id, 39, "Premier League", team_id, rival, kick, "FT", (2, 1), with_detail=True)
        raw["events"][0]["player"]["name"] = DEMO_PLAYERS[0]["name"] if team_id == 7 else "Otro"
        return raw

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        if fixture_id >= 3000:
            return self.last_fixture(fixture_id - 3000)
        return super().fixture(fixture_id)

    def get(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        self.calls += 1
        if self.on_remaining:
            self.on_remaining((self.remaining or 0) - self.calls)
        if path == "standings":
            return standings(int(params["league"]))
        if "ids" in params:
            ids = {int(x) for x in str(params["ids"]).split("-")}
            return [f for f in self._all() if f["fixture"]["id"] in ids]
        if "id" in params:
            return [f for f in self._all(detail=True) if f["fixture"]["id"] == int(params["id"])]
        if "date" in params:
            return self._all()
        return []


DEMO_PLAYERS = [
    {"name": "Jugador Demo Uno", "short": "Uno", "team": "Arsenal", "tsdb_team_id": 7, "enabled": True},
    {"name": "Jugador Demo Dos", "short": "Dos", "team": "Chelsea", "tsdb_team_id": 8, "enabled": True},
]


def fake_news(now: datetime) -> list[NewsItem]:
    return [
        NewsItem(feed="abc_deportes", title="Olimpia confirma la llegada de un nuevo delantero para 2027",
                 link="https://example.com/olimpia-delantero?utm_source=x",
                 canonical="https://example.com/olimpia-delantero",
                 summary="El club franjeado anunció oficialmente la incorporación del atacante, que firmó por dos "
                         "temporadas y se sumará a la pretemporada en enero.",
                 published=now - timedelta(minutes=20), trusted=True, weight=1.2),
    ]
