"""Calendario de torneos: el bot detecta el fixture publicado y propone las piezas sin que el editor tipee partidos."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import respx

from bot.ai.client import TemplateWriter
from bot.context import Context
from bot.pillars import calendario
from bot.pillars.base import Candidate
from bot.sources import monitor
from bot.state.models import FixtureState

GN = "https://news.google.com/rss/search"
FECHA1_ABC = ["Cerro Porteño vs. Deportivo Santaní", "Recoleta FC vs. Nacional", "Libertad vs. Guaraní",
              "Olimpia vs. Sportivo Trinidense", "2 de Mayo vs. General Caballero de Juan León Mallorquín",
              "Sportivo Luqueño vs. Sportivo Ameliano"]


def page(matches: list[str], head: str = "Fecha 1", comma: bool = False) -> str:
    items = "".join(f"<li>{m.replace(' vs. ', ' vs, ') if comma and 'Libertad' in m else m}</li>" for m in matches)
    return ("<html><body><h1>Oficial: la fecha 1 del Apertura 2027</h1>"
            "<p>El torneo Apertura comienza el viernes 29 de enero y termina el domingo 27 de junio.</p>"
            f"<h3>Torneo Apertura - {head}</h3><ul>{items}</ul><p>Texto largo de cierre de la nota que no es un partido.</p>"
            "</body></html>")


def rss(items: list[tuple[str, str, str]]) -> str:
    now = datetime(2026, 12, 14, 21, 0, tzinfo=UTC)
    rows = "".join(f"<item><title>{t} - {s}</title><link>{link}</link><pubDate>{format_datetime(now)}</pubDate>"
                   f"<source url='https://x'>{s}</source></item>" for t, s, link in items)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>x</title>{rows}</channel></rss>"


def mock_web(abc: str, lanacion: str) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=rss([
        ("Oficial: la fecha 1 del torneo Apertura 2027", "ABC Color", "https://abc.test/fx"),
        ("El fixture ya fue elaborado: Apertura 2027", "La Nación", "https://ln.test/fx")])))
    respx.get("https://abc.test/fx").respond(text=abc, headers={"content-type": "text/html"})
    respx.get("https://ln.test/fx").respond(text=lanacion, headers={"content-type": "text/html"})


def test_parse_rounds_normaliza_clubes(ctx: Context) -> None:
    rr = calendario.parse_rounds(ctx, ["Torneo Apertura - Fecha 1", *FECHA1_ABC], "Apertura 2027")
    ms = rr["Apertura 2027"][1]
    assert ("Cerro Porteño", "Deportivo Santaní") in ms and ("Recoleta", "Nacional") in ms
    assert ("2 de Mayo", "General Caballero JLM") in ms and len(ms) == 6


@respx.mock
def test_dos_medios_con_la_misma_fecha_1_proponen_el_fixture(ctx: Context) -> None:
    mock_web(page(FECHA1_ABC), page(FECHA1_ABC, comma=True))   # La Nación escribe «Libertad vs, Guaraní»
    assert calendario.scan(ctx, 2) >= 1
    item = ctx.state.queue[0]
    d = item.candidate["data"]
    assert item.dedupe_key.startswith("MONITOR:cal-") and item.priority_score < 90
    assert d["torneo"] == "Apertura 2027" and d["monitor"] and len(d["fixtures"]) == 6
    assert sorted(d["fuentes"]) == ["ABC Color", "La Nación"] and d["chip"] == "6 fechas"
    assert {"Cerro Porteño", "Deportivo Santaní"} == {d["fixtures"][0]["home"]["name"], d["fixtures"][0]["away"]["name"]}
    assert calendario.store(ctx, "Apertura 2027")["inicio"] == "29/01"
    piece = TemplateWriter().write(Candidate.model_validate(item.candidate))
    assert piece.caption.startswith("📅")
    assert calendario.scan(ctx, 2) == 0   # no se repite


@respx.mock
def test_un_solo_medio_no_alcanza_ni_si_los_medios_discrepan(ctx: Context) -> None:
    mock_web(page(FECHA1_ABC), page(FECHA1_ABC[:-1] + ["Sportivo Luqueño vs. Libertad"]))
    assert calendario.scan(ctx, 2) == 0 and not ctx.state.queue


@respx.mock
def test_calendario_aun_no_publicado_no_propone_ni_pregunta(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=rss([])))
    assert calendario.scan(ctx, 2) == 0 and not ctx.state.queue and not ctx.state.calendarios


@respx.mock
def test_proveedor_completa_el_calendario_y_salen_club_y_bloques(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=rss([])))
    ctx.settings.paraguay["calendario"]["grandes"] = ["Cerro Porteño"]
    names = ["Cerro Porteño", "Libertad", "Olimpia", "Nacional", "Guaraní", "Recoleta", "Sportivo Luqueño", "2 de Mayo"]
    events = []
    for n in range(1, 9):   # 8 fechas de 4 partidos con rotación simple
        rot = names[n % 8:] + names[: n % 8]
        for i in range(4):
            events.append({"intRound": str(n), "strHomeTeam": rot[i], "strAwayTeam": rot[7 - i]})

    class Prov:
        def season_events(self, lid: object, season: str) -> list[dict[str, str]]:
            return events

    ctx.api = Prov()   # type: ignore[assignment]
    ctx.settings.leagues.append({"id": 250, "name": "Primera División Paraguay - Apertura", "tsdb_id": 4687})
    n = calendario.scan(ctx, 5)
    keys = [q.dedupe_key for q in ctx.state.queue]
    assert n == 3 and any("liga-b1" in k for k in keys) and any("liga-b2" in k for k in keys)
    assert any("cerro-porteno" in k for k in keys)
    club = next(q for q in ctx.state.queue if "cerro-porteno" in q.dedupe_key).candidate["data"]
    assert club["equipo"] == "Cerro Porteño" and len(club["fixtures"]) == 8


def test_semanal_con_tres_partidos_de_grandes(ctx: Context) -> None:
    ctx.clock.set(datetime(2026, 12, 14, 12, 0, tzinfo=UTC))   # lunes
    soon = ctx.now + timedelta(days=2)
    for i, (h, a) in enumerate([("Real Madrid", "Sevilla"), ("Barcelona", "Girona"), ("Liverpool", "Chelsea")]):
        ctx.state.fixtures[str(i)] = FixtureState(fixture_id=i, league_id=1, kickoff_utc=soon.isoformat(), status="NS",
                                                  home=h, away=a, date_py="2026-12-16", data={})
    cand = calendario.weekly(ctx)
    assert cand is not None and cand.dedupe_key.startswith("MONITOR:cal-semana-") and len(cand.data["fixtures"]) == 3


def test_semanal_sin_partidos_no_propone(ctx: Context) -> None:
    ctx.clock.set(datetime(2026, 12, 14, 12, 0, tzinfo=UTC))
    assert calendario.weekly(ctx) is None


def test_el_monitor_incluye_el_calendario_en_el_tope(ctx: Context) -> None:
    assert monitor.cfg(ctx)["max_propuestas_por_dia"] == 3


@respx.mock
def test_la_pasada_del_monitoreo_propone_el_fixture_dentro_del_tope(ctx: Context) -> None:
    from bot.pillars import monitor as pillar
    ctx.settings.paraguay["clubes"] = ctx.settings.paraguay["clubes"][:1]
    mock_web(page(FECHA1_ABC), page(FECHA1_ABC))
    assert pillar.scan(ctx) == 1
    assert ctx.state.queue[0].dedupe_key.startswith("MONITOR:cal-")
    assert pillar.proposals_today(ctx) == 1
    assert pillar.scan(ctx) == 0   # ya salió y no se repite
