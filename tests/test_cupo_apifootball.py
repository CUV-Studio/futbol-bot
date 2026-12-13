"""API-Football Free: reparto de las 100 consultas diarias y respaldo cuando el plan no da la temporada actual."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from bot.clock import iso
from bot.pillars import postmatch, previa
from bot.sources.apifootball import ApiFootballError
from bot.sources.espn import FallbackProvider
from bot.state.models import FixtureState


class PlanFree:
    calls = 0

    def standings(self, league_id: int, season: Any) -> list[dict[str, Any]]:
        raise ApiFootballError("{'plan': 'Free plans do not have access to this season, try from 2022 to 2024.'}")

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        raise ApiFootballError("HTTP 500")

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        raise AssertionError("los IDs de legionarios son de TheSportsDB: no se consultan en API-Football")


class Backup:
    calls = 0

    def standings(self, league_id: int, season: Any) -> list[dict[str, Any]]:
        return [{"rank": 1}]

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]:
        return [{"fixture": {"id": 7}}]

    def last_fixture(self, team_id: int) -> dict[str, Any] | None:
        return {"fixture": {"id": 9}}


def test_respaldo_tabla_partidos_y_legionarios() -> None:
    fb = FallbackProvider(PlanFree(), Backup())  # type: ignore[arg-type]
    assert fb.standings(39, 2026) == [{"rank": 1}]
    assert fb.fixtures_by_date(date(2026, 12, 13), "America/Asuncion")[0]["fixture"]["id"] == 7 + fb.OFFSET
    assert fb.last_fixture(133619)["fixture"]["id"] == 9 + fb.OFFSET  # type: ignore[index]


def test_reparto_del_cupo(ctx) -> None:
    ctx.state.daily.apifootball_remaining = 30
    assert ctx.api_budget_ok(paraguayo=True)
    assert ctx.api_budget_ok(high=True)
    assert not ctx.api_budget_ok()            # normales: solo con 40 o más
    ctx.state.daily.apifootball_remaining = 10
    assert ctx.api_budget_ok(paraguayo=True) and not ctx.api_budget_ok(high=True)
    ctx.state.daily.apifootball_remaining = 2
    assert not ctx.api_budget_ok(paraguayo=True)


def _fx(home: str, away: str, league: int = 39, country: str = "England") -> dict[str, Any]:
    return {"league": {"id": league, "country": country}, "home": {"name": home}, "away": {"name": away}}


def test_partidos_con_paraguayos(ctx) -> None:
    assert previa.has_paraguayo(ctx, _fx("Brighton", "Everton"))           # Diego Gómez
    assert previa.has_paraguayo(ctx, _fx("Olimpia", "Libertad", 250, "Paraguay"))
    assert not previa.has_paraguayo(ctx, _fx("Everton", "Fulham"))
    # liga fuera de leagues.yaml: entra solo si juega un legionario
    assert previa._priority(ctx, _fx("Ipswich", "Leeds", 40)) == "high"
    assert previa._priority(ctx, _fx("Leeds", "Hull", 40)) is None


class Api:
    def __init__(self) -> None:
        self.batches: list[list[int]] = []

    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]:
        self.batches.append(sorted(ids))
        return []

    def fixture(self, fixture_id: int) -> dict[str, Any] | None:
        return None


def test_sondeo_por_nivel_y_en_bloque(ctx) -> None:
    kick = iso(ctx.now - timedelta(minutes=120))
    ctx.state.fixtures = {
        "1": FixtureState(league_id=39, kickoff_utc=kick, priority="normal", paraguayo=True),
        "2": FixtureState(league_id=39, kickoff_utc=kick, priority="normal"),
    }
    api = Api()
    ctx.api = api
    postmatch.poll(ctx)
    assert api.batches == [[1, 2]]           # el normal va gratis en el mismo pedido
    # 10 minutos después: el paraguayo toca de nuevo, el normal (cada 30) viaja en el mismo bloque
    ctx.clock.advance(minutes=10)
    postmatch.poll(ctx)
    assert len(api.batches) == 2
    # 5 minutos más: nadie toca, no se gasta consulta
    ctx.clock.advance(minutes=5)
    postmatch.poll(ctx)
    assert len(api.batches) == 2
    # sin cupo para normales y sin paraguayos en ventana: no se consulta
    ctx.state.fixtures.pop("1")
    ctx.state.daily.apifootball_remaining = 20
    ctx.clock.advance(minutes=40)
    postmatch.poll(ctx)
    assert len(api.batches) == 2
