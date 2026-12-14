"""Series fijas: ¿Verdad o mentira?, Tal día como hoy y Números de la fecha (ocupan slots que ya existen)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bot.ai.client import TemplateWriter
from bot.clock import FixedClock
from bot.config import Settings
from bot.context import Context
from bot.notify.auto_approval import tipo
from bot.notify.telegram import Notifier
from bot.pillars import historia, series
from bot.pillars.base import Candidate
from bot.state.models import FixtureState
from bot.state.store import FileStateStore

PY = ZoneInfo("America/Asuncion")


def _ctx(settings: Settings, tmp_path: Path, y: int, m: int, d: int, h: int) -> Context:
    clock = FixedClock(datetime(y, m, d, h, 0, tzinfo=PY))
    store = FileStateStore(tmp_path / "state")
    state = store.load()
    state.daily.date_py = clock.today_local().isoformat()
    return Context(settings=settings, clock=clock, store=store, state=state, notifier=Notifier("", ""),
                   run_started=clock.now(), artifacts_dir=tmp_path / "art")


def _cand(ctx: Context) -> Candidate:
    assert len(ctx.state.queue) == 1
    return Candidate.model_validate(ctx.state.queue[0].candidate)


def test_calendario_de_la_semana(settings: Settings, tmp_path: Path) -> None:
    # lunes 14-dic-2026 ... domingo 20-dic-2026
    esperado = {
        14: {"dato_14": "numeros_de_la_fecha"},
        15: {"dato_14": "verdad_o_mentira"},
        16: {},
        17: {"historia_11": "tal_dia_como_hoy"},
        18: {"historia_11": "tal_dia_como_hoy"},
        19: {"historia_11": "tal_dia_como_hoy"},
        20: {"dato_14": "verdad_o_mentira"},
    }
    for dia, slots in esperado.items():
        ctx = _ctx(settings, tmp_path, 2026, 12, dia, 10)
        for slot in ("historia_11", "historia_17", "dato_14"):
            assert series.serie_del_slot(ctx, slot) == slots.get(slot), (dia, slot)


def test_verdad_o_mentira_no_revela_la_respuesta_en_la_portada(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2026, 12, 15, 14)
    assert historia.historia_candidate(ctx, "dato_14", "14:00", formato="dato") == 1
    c = _cand(ctx)
    assert c.data["serie"] == "verdad_o_mentira" and c.data["etiqueta"] == "¿Verdad o mentira?"
    vom = c.data["vom"]
    piece = TemplateWriter().write(c)
    assert piece.slides[0].titulo.rstrip(".") in vom["afirmacion"]
    assert piece.slides[1].titulo == ("¡VERDAD!" if vom["es_verdad"] else "¡MENTIRA!")
    assert "VERDAD" not in piece.caption and "MENTIRA" not in piece.caption
    # la respuesta es un hecho verificado de la entrada, no texto nuevo
    assert piece.slides[1].cuerpo in " ".join(c.data["facts"])
    assert tipo(c.pillar, c.data) == "verdad_o_mentira"   # nunca entra en la aprobación automática


def test_tal_dia_como_hoy_solo_con_efemeride_de_hoy(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2026, 12, 18, 11)
    assert historia.historia_candidate(ctx, "historia_11", "11:00") == 1
    c = _cand(ctx)
    assert c.data["serie"] == "tal_dia_como_hoy" and c.topic_key == "argentina-campeon-qatar-2022"
    piece = TemplateWriter().write(c)
    assert piece.slides[0].cuerpo == "Tal día como hoy, un 18 de diciembre"
    assert "taldiacomohoy" in piece.hashtags


def test_efemeride_no_se_gasta_otro_dia(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2026, 12, 16, 11)   # miércoles: historia común
    historia.historia_candidate(ctx, "historia_11", "11:00")
    c = _cand(ctx)
    assert "serie" not in c.data
    assert c.topic_key not in {"argentina-campeon-qatar-2022", "internacional-barcelona-2006",
                               "barcelona-estudiantes-2009"}


def test_tal_dia_sin_efemeride_sale_la_historia_de_siempre(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2027, 1, 21, 11)   # jueves sin efeméride cargada
    assert historia.historia_candidate(ctx, "historia_11", "11:00") == 1
    assert "serie" not in _cand(ctx).data


def _partidos(ctx: Context, fechas: list[str]) -> None:
    games = [("A", "B", 1, 1), ("C", "D", 5, 0), ("E", "F", 3, 3), ("G", "H", 2, 1), ("I", "J", 0, 0)]
    for i, (h, a, gh, ga) in enumerate(games):
        ctx.state.fixtures[str(i)] = FixtureState(
            league_id=39, league_name="Premier League", kickoff_utc="2026-12-12T15:00:00Z", status="FT",
            home=h, away=a, date_py=fechas[i % len(fechas)],
            data={"goals": {"home": gh, "away": ga}, "home": {"name": h}, "away": {"name": a}})


def test_numeros_de_la_fecha_suma_el_finde(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2026, 12, 14, 14)
    _partidos(ctx, ["2026-12-12", "2026-12-13"])
    assert historia.historia_candidate(ctx, "dato_14", "14:00", formato="dato") == 1
    c = _cand(ctx)
    assert c.data["serie"] == "numeros_de_la_fecha" and c.title == "Los números de la fecha"
    assert "El fin de semana se jugaron 5 partidos" in c.data["facts"][0] and "16 goles" in c.data["facts"][0]
    piece = TemplateWriter().write(c)
    assert piece.slides[0].cuerpo == "Del 12/12 al 13/12"


def test_numeros_sin_partidos_sale_el_dato_curioso(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, 2026, 12, 14, 14)
    assert historia.historia_candidate(ctx, "dato_14", "14:00", formato="dato") == 1
    c = _cand(ctx)
    assert "serie" not in c.data and c.data["formato"] == "dato"


def test_series_apagadas(settings: Settings, tmp_path: Path) -> None:
    settings.raw["series"] = {**settings.raw["series"], "activa": False}
    ctx = _ctx(settings, tmp_path, 2026, 12, 15, 14)
    assert series.serie_del_slot(ctx, "dato_14") is None


def test_efemerides_caen_en_dias_de_la_serie(settings: Settings) -> None:
    dias = set(settings.raw["series"]["calendario"]["tal_dia_como_hoy"]["dias"])
    efes = [h for h in settings.historias if h.get("solo_efemeride")]
    assert len(efes) >= 11
    for h in efes:
        m, d = (int(x) for x in str(h["on_this_day"]).split("-"))
        fecha = datetime(2026 if m == 12 else 2027, m, d)
        assert fecha.weekday() in dias, h["topic_key"]
        assert h.get("verified") and h.get("source") and len(h["facts"]) >= 3, h["topic_key"]
