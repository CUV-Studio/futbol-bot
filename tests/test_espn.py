"""Proveedor ESPN (gratis) adaptado al formato interno, y respaldo con TheSportsDB."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from bot.sources.espn import ESPN, FallbackProvider

LEAGUES = [{"id": 250, "name": "Primera División Paraguay", "espn_slug": "par.1"}]
EVENT = {
    "id": "401900001", "date": "2026-12-13T23:30Z",
    "competitions": [{
        "date": "2026-12-13T23:30Z",
        "venue": {"fullName": "Estadio Defensores del Chaco", "address": {"city": "Asunción"}},
        "status": {"type": {"name": "STATUS_FINAL_PEN", "state": "post"}},
        "competitors": [
            {"homeAway": "home", "score": "1", "shootoutScore": 4, "team": {"id": "10", "displayName": "Olimpia", "logo": "https://a/olimpia.png"}},
            {"homeAway": "away", "score": "1", "shootoutScore": 3, "team": {"id": "20", "displayName": "Cerro Porteño", "logo": "https://a/cerro.png"}},
        ]}],
}


def handler(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if path.endswith("/par.1/scoreboard"):
        assert req.url.params["dates"] == "20261213"
        return httpx.Response(200, json={"leagues": [{"name": "Paraguayan Primera", "logos": [{"href": "https://a/l.png"}]}],
                                         "events": [EVENT]})
    if path.endswith("/par.1/summary"):
        return httpx.Response(200, json={
            "header": {"id": "401900001", "competitions": EVENT["competitions"], "league": {"name": "Paraguayan Primera"}},
            "keyEvents": [
                {"type": {"type": "goal", "text": "Goal"}, "scoringPlay": True, "clock": {"displayValue": "23'"},
                 "team": {"id": "10"}, "participants": [{"athlete": {"displayName": "Derlis González"}}]},
                {"type": {"type": "red-card", "text": "Red Card"}, "clock": {"displayValue": "90'+2'"},
                 "team": {"id": "20"}, "participants": [{"athlete": {"displayName": "Juan Pérez"}}]},
            ],
            "boxscore": {"teams": [
                {"team": {"id": "10"}, "statistics": [{"name": "possessionPct", "displayValue": "58.4"}, {"name": "totalShots", "displayValue": "14"}]},
                {"team": {"id": "20"}, "statistics": [{"name": "possessionPct", "displayValue": "41.6"}, {"name": "totalShots", "displayValue": "8"}]},
            ]}})
    if path.endswith("/par.1/standings"):
        return httpx.Response(200, json={"children": [{"standings": {"entries": [
            {"team": {"id": "20", "displayName": "Cerro Porteño"}, "stats": [{"name": "rank", "value": 2}, {"name": "points", "value": 38}, {"name": "gamesPlayed", "value": 18}]},
            {"team": {"id": "10", "displayName": "Olimpia"}, "stats": [{"name": "rank", "value": 1}, {"name": "points", "value": 40}, {"name": "gamesPlayed", "value": 18}]},
        ]}}]})
    return httpx.Response(404)


def test_espn_adapta_partido_goles_y_tabla() -> None:
    espn = ESPN(LEAGUES, client=httpx.Client(transport=httpx.MockTransport(handler)))
    fx = espn.fixtures_by_date(date(2026, 12, 13), "America/Asuncion")
    assert len(fx) == 1
    f = fx[0]
    assert f["league"]["id"] == 250 and f["fixture"]["status"]["short"] == "PEN"
    assert f["teams"]["home"]["name"] == "Olimpia" and f["goals"] == {"home": 1, "away": 1}
    assert f["score"]["penalty"] == {"home": 4, "away": 3}
    full = espn.fixture(401900001)
    assert full is not None
    assert [(e["type"], e["player"]["name"], e["time"]["elapsed"]) for e in full["events"]] == [
        ("Goal", "Derlis González", 23), ("Card", "Juan Pérez", 90)]
    assert full["statistics"][0]["statistics"][0] == {"type": "Ball Possession", "value": "58%"}
    table = espn.standings(250, None)[0]["league"]["standings"][0]
    assert [r["team"]["name"] for r in table] == ["Olimpia", "Cerro Porteño"]


class FakeBackup:
    calls = 0

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        return [{"fixture": {"id": 555}, "league": {}, "teams": {}, "goals": {}}]

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        return {"fixture": {"id": fixture_id}}


def test_respaldo_cuando_espn_no_responde() -> None:
    down = ESPN(LEAGUES, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    fb = FallbackProvider(down, FakeBackup())
    got = fb.fixtures_by_date(date(2026, 12, 13), "America/Asuncion")
    assert got[0]["fixture"]["id"] == 555 + FallbackProvider.OFFSET
    assert fb.fixture(555 + FallbackProvider.OFFSET) == {"fixture": {"id": 555 + FallbackProvider.OFFSET}}


def test_auto_elige_api_football_si_hay_clave() -> None:
    from bot.config import load_settings
    from bot.sources.provider import make_provider
    from bot.sources.thesportsdb import TheSportsDB

    sin = make_provider(load_settings({"SPORTS_PROVIDER": "auto"}))
    assert isinstance(sin, TheSportsDB)
    con = make_provider(load_settings({"SPORTS_PROVIDER": "auto", "API_FOOTBALL_KEY": "k"}))
    assert isinstance(con, FallbackProvider) and type(con.primary).__name__ == "ApiFootball"
