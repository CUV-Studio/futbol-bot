"""Interfaz de proveedor de datos deportivos y fábrica según SPORTS_PROVIDER."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any, Protocol, cast

from ..config import Settings


class SportsProvider(Protocol):
    remaining: int | None
    calls: int

    def fixtures_by_date(self, day: date, tz: str) -> list[dict[str, Any]]: ...
    def fixtures_by_ids(self, ids: list[int]) -> list[dict[str, Any]]: ...
    def fixture(self, fixture_id: int) -> dict[str, Any] | None: ...
    def standings(self, league_id: int, season: Any) -> list[dict[str, Any]]: ...
    def next_fixture(self, team_id: int) -> dict[str, Any] | None: ...
    def last_fixture(self, team_id: int) -> dict[str, Any] | None: ...


def make_provider(settings: Settings, on_remaining: Callable[[int], None] | None = None) -> SportsProvider | None:
    name = settings.sports_provider
    if name == "apifootball":
        if not settings.secret("API_FOOTBALL_KEY"):
            return None
        from .apifootball import ApiFootball
        return ApiFootball(settings.secret("API_FOOTBALL_KEY"), str(settings.get("apifootball", "base_url")),
                           on_remaining=on_remaining)
    if name in ("espn", "auto"):
        from .espn import ESPN, FallbackProvider
        espn = ESPN(settings.leagues)
        if name == "espn":
            return espn
        from .thesportsdb import TheSportsDB
        return cast(SportsProvider, FallbackProvider(
            espn, TheSportsDB(settings.leagues, settings.secret("THESPORTSDB_KEY") or "123")))
    if name == "thesportsdb":
        from .thesportsdb import TheSportsDB
        return TheSportsDB(settings.leagues, settings.secret("THESPORTSDB_KEY") or "123")
    return None
