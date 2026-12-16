from zoneinfo import ZoneInfo

from bot.sources.apifootball import normalize_fixture
from bot.women import apply_women, is_women_team, team_label


def _raw(home, away, league="Premier League"):
    return {"fixture": {"id": 1, "date": "2026-12-20T15:00:00+00:00", "status": {"short": "NS"}},
            "league": {"id": 9, "name": league}, "teams": {"home": {"name": home}, "away": {"name": away}}}


def test_team_label():
    assert team_label("Tottenham W") == "Tottenham Femenino"
    assert team_label("Ipswich Town W") == "Ipswich Town Femenino"
    assert team_label("Everton Women") == "Everton Femenino"
    assert team_label("Brighton") == "Brighton"
    assert not is_women_team("Wolves") and not is_women_team("West Ham")


def test_normalize_marks_women_by_team_suffix():
    d = normalize_fixture(_raw("Tottenham W", "Southampton W"), ZoneInfo("America/Asuncion"))
    assert d["women"] is True
    assert d["home"]["name"] == "Tottenham Femenino" and d["away"]["name"] == "Southampton Femenino"
    assert d["league"]["name"].startswith("Femenino")


def test_normalize_marks_women_by_league():
    d = normalize_fixture(_raw("Arsenal", "Chelsea", "WSL Cup"), ZoneInfo("America/Asuncion"))
    assert d["women"] is True and d["league"]["name"] == "Femenino · WSL Cup"
    assert apply_women(d)["league"]["name"] == "Femenino · WSL Cup"   # idempotente


def test_men_untouched():
    d = normalize_fixture(_raw("Tottenham", "Chelsea"), ZoneInfo("America/Asuncion"))
    assert d["women"] is False and d["home"]["name"] == "Tottenham" and d["league"]["name"] == "Premier League"
