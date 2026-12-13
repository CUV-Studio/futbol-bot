"""Piezas de resultado: nunca un slide "no disponible" y participación de legionarios con datos reales."""

from __future__ import annotations

import pytest

from bot.ai.validators import placeholder_text
from bot.pillars.match_facts import paraguayos, plan
from bot.render.renderer import RenderError, check_placeholders
from bot.sources.apifootball import extract_events, extract_yellows


def _brighton() -> dict:
    return {
        "home": {"name": "Brighton & Hove Albion"}, "away": {"name": "Everton"},
        "goals": {"home": 2, "away": 0},
        "events": [
            {"minute": "23", "type": "goal", "player": "J. Pedro", "team": "home", "assist": "D. Gómez"},
            {"minute": "71", "type": "goal", "player": "K. Mitoma", "team": "home", "assist": "Diego Gómez"},
        ],
        "yellows": [{"minute": "50", "player": "D. Gómez", "team": "home"}],
        "stats": [], "standings": [], "next": None,
    }


def test_plan_omite_slides_sin_datos():
    data = _brighton()
    assert plan(data) == ["marcador", "goles"]
    data["stats"] = [{"label": "Posesión", "home": "55%", "away": "45%"}]
    assert plan(data) == ["marcador", "goles", "stats"]
    sin_goles = {"goals": {"home": 0, "away": 0}, "events": [], "stats": []}
    assert plan(sin_goles) == ["marcador"]


def test_paraguayo_con_dos_asistencias():
    players = [{"name": "Diego Gómez", "team": "Brighton"}, {"name": "Julio Enciso", "team": "Ipswich"}]
    rows = paraguayos(_brighton(), players)
    assert len(rows) == 1
    r = rows[0]
    assert (r["name"], r["assists"], r["goals"], r["yellow"]) == ("Diego Gómez", 2, 0, 1)
    assert r["resumen"] == "2 asistencias, amonestado"


def test_no_confunde_homonimo_del_rival():
    data = _brighton()
    data["events"].append({"minute": "80", "type": "goal", "player": "D. Gómez", "team": "away"})
    rows = paraguayos(data, [{"name": "Diego Gómez", "team": "Brighton"}])
    assert rows[0]["goals"] == 0


@pytest.mark.parametrize("texto", ["Estadísticas no disponibles", "Datos aún no disponibles", "Sin estadísticas",
                                   "N/D", "a confirmar"])
def test_validador_detecta_relleno(texto):
    assert placeholder_text(["Brighton 2-0", texto])


def test_validador_deja_pasar_texto_real():
    assert placeholder_text(["Diego Gómez dio 2 asistencias", "Posesión 55%"]) == ""


def test_render_bloquea_slide_no_disponible():
    with pytest.raises(RenderError):
        check_placeholders(["<p>Brighton 2-0</p>", "<style>.x{}</style><div>Estadísticas <b>no disponibles</b></div>"])
    check_placeholders(["<p>Brighton 2-0</p>", "<p>Gómez: 2 asistencias</p>"])


def test_apifootball_extrae_asistencias_y_amarillas():
    raw = {
        "teams": {"home": {"id": 51}, "away": {"id": 45}},
        "events": [
            {"type": "Goal", "detail": "Normal Goal", "time": {"elapsed": 23}, "team": {"id": 51},
             "player": {"name": "J. Pedro"}, "assist": {"name": "D. Gómez"}},
            {"type": "Card", "detail": "Yellow Card", "time": {"elapsed": 50}, "team": {"id": 51},
             "player": {"name": "D. Gómez"}, "assist": {}},
        ],
    }
    ev = extract_events(raw)
    assert ev == [{"minute": "23", "type": "goal", "player": "J. Pedro", "team": "home", "assist": "D. Gómez"}]
    assert extract_yellows(raw) == [{"minute": "50", "player": "D. Gómez", "team": "home"}]
