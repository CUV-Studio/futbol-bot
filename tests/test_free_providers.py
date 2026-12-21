"""Proveedores gratuitos: TheSportsDB, Gemini y alojamiento de imágenes en GitHub (HTTP simulado)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import respx

from bot.ai.gemini import GeminiAI, inline_schema
from bot.ai.schemas import Pieza
from bot.config import load_settings
from bot.media.github_host import GitHubMediaHost
from bot.pillars.base import Candidate
from bot.sources.apifootball import extract_events, extract_stats, normalize_fixture
from bot.sources.thesportsdb import TheSportsDB

from .conftest import PY

T = "https://www.thesportsdb.com/api/v1/json/123"
EV = {"idEvent": "2412291", "strTimestamp": "2026-12-13T23:00:00", "idLeague": "4687",
      "strLeague": "Paraguayan Primera Division", "strSeason": "2026", "intRound": "22",
      "strHomeTeam": "Club Nacional", "strAwayTeam": "Club Libertad", "idHomeTeam": "138295",
      "idAwayTeam": "138294", "intHomeScore": "2", "intAwayScore": "1", "strStatus": "Match Finished",
      "strPostponed": "no", "strVenue": "Estadio Arsenio Erico", "strHomeTeamBadge": None,
      "strAwayTeamBadge": None, "strLeagueBadge": None}


@respx.mock
def test_thesportsdb_adapta_al_formato_interno() -> None:
    s = load_settings({})
    respx.get(f"{T}/eventsday.php").respond(json={"events": [EV]})
    respx.get(f"{T}/lookupevent.php").respond(json={"events": [EV]})
    respx.get(f"{T}/lookuptimeline.php").respond(json={"timeline": [
        {"strTimeline": "Goal", "strTimelineDetail": "Normal Goal", "strPlayer": "A", "intTime": "10", "strHome": "Yes"},
        {"strTimeline": "Card", "strTimelineDetail": "Red Card", "strPlayer": "B", "intTime": "50", "strHome": "No"},
    ]})
    respx.get(f"{T}/lookupeventstats.php").respond(json={"eventstats": [
        {"strStat": "Ball Possession", "intHome": "55", "intAway": "45"}]})
    tsdb = TheSportsDB(s.leagues, min_interval=0)
    fx = tsdb.fixtures_by_date(date(2026, 12, 13), "America/Asuncion")
    assert fx and fx[0]["league"]["id"] == 250          # mapeado al ID interno de leagues.yaml
    d = normalize_fixture(fx[0], PY)
    assert d["status"] == "FT" and d["hora_py"] == "20:00" and d["goals"] == {"home": 2, "away": 1}
    raw = tsdb.fixture(2412291)
    assert raw is not None
    assert [e["type"] for e in extract_events(raw)] == ["goal", "red"]
    assert extract_stats(raw)[0]["home"] == "55%"


def test_schema_sin_refs() -> None:
    assert "$ref" not in json.dumps(inline_schema(Pieza))


@respx.mock
def test_gemini_redacta_y_valida() -> None:
    good = {"pilar": "PREVIA", "slides": [{"titulo": "Olimpia vs Cerro", "cuerpo": "A las 20:00",
                                           "dato_destacado": None}],
            "caption": "Clásico", "hashtags": ["a", "b", "c", "d", "e"], "datos_usados": []}
    route = respx.post(url__regex=r".*:generateContent").respond(json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(good)}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}})
    ai = GeminiAI(load_settings({}).section("ai"), "g-key", sleep=lambda _: None)
    c = Candidate(dedupe_key="PREVIA:1", pillar="PREVIA", priority_score=70, title="x", template="previa",
                  expires_at=datetime.now(UTC) + timedelta(hours=1), data={"hora_py": "20:00"})
    assert ai.write(c).slides[0].titulo == "Olimpia vs Cerro"
    req = route.calls[0].request
    assert req.headers["x-goog-api-key"] == "g-key"
    body = json.loads(req.content)
    assert body["generationConfig"]["responseFormat"]["text"]["mimeType"] == "APPLICATION_JSON"


@respx.mock
def test_github_media_host(tmp_path: Path) -> None:
    respx.get("https://api.github.com/repos/u/r/branches/bot-media").respond(json={"name": "bot-media"})
    put = respx.put(url__regex=r"https://api.github.com/repos/u/r/contents/.*").respond(201, json={})
    img = tmp_path / "a.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    url = GitHubMediaHost("u/r", "tok").upload(img, "football-bot/POST-1/1")
    assert url.startswith("https://raw.githubusercontent.com/u/r/bot-media/") and url.endswith(".jpg")
    assert json.loads(put.calls[0].request.content)["branch"] == "bot-media"
    respx.head(url).respond(200, headers={"content-type": "image/jpeg"})
    GitHubMediaHost("u/r", "tok").verify(url)
    assert isinstance(put.calls[0].response, httpx.Response)


def test_redactor_sin_ia_pasa_validaciones() -> None:
    from bot.ai.client import TemplateWriter
    from bot.ai.validators import validate_piece
    from bot.demo import fixture
    from bot.sources.apifootball import extract_events as ee
    raw = fixture(1, 250, "Apertura", 1, 2, datetime(2026, 12, 13, 20, tzinfo=PY), "FT", (2, 1), with_detail=True)
    data = normalize_fixture(raw, PY) | {"events": ee(raw), "stats": [], "standings": [], "next": None}
    c = Candidate(dedupe_key="POST:1", pillar="POST_PARTIDO", priority_score=100, title="t", template="post_partido",
                  expires_at=datetime.now(UTC) + timedelta(hours=1), data=data, n_slides=4)
    p = TemplateWriter().write(c)
    from bot.pillars.match_facts import plan
    # sin estadísticas ni tabla: la pieza queda en marcador + goles (nunca un slide "no disponible")
    assert plan(data) == ["marcador", "goles"]
    validate_piece(p, expected_slides=(2,), data=data, cfg=load_settings({}).section("ai"))


def test_thesportsdb_429_persistente_corta_el_resto_del_run() -> None:
    import httpx
    import pytest

    from bot.sources.apifootball import ApiFootballError
    from bot.sources.thesportsdb import TheSportsDB

    sleeps: list[float] = []
    calls = {"n": 0}

    def handler(_req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429)

    api = TheSportsDB([], client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=sleeps.append)
    with pytest.raises(ApiFootballError):
        api._get("eventsday.php", {})
    hechos = calls["n"]
    with pytest.raises(ApiFootballError):
        api._get("eventsday.php", {})
    assert calls["n"] == hechos   # no vuelve a pedir ni a esperar
