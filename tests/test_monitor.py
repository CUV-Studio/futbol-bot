"""Monitoreo del fútbol paraguayo y pedidos de lista con investigación automática (sin red real)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import respx

from bot.ai.client import TemplateWriter
from bot.context import Context
from bot.pillars import monitor as pillar
from bot.pillars import pedido
from bot.pillars.base import Candidate
from bot.scheduler import due_tasks
from bot.sources import monitor

from .conftest import py

GN = "https://news.google.com/rss/search"


def feed(items: list[tuple[str, str, str, int]]) -> str:
    """items: (titular, medio, link, horas atrás) → RSS tipo Google Noticias."""
    now = datetime(2026, 12, 13, 21, 0, tzinfo=UTC) + timedelta(hours=3)
    rows = "".join(
        f"<item><title>{t} - {s}</title><link>{link}</link><pubDate>{format_datetime(now - timedelta(hours=h))}"
        f"</pubDate><source url='https://x'>{s}</source></item>" for t, s, link, h in items)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>x</title>{rows}</channel></rss>"


CERRO = [
    ("Cerro Porteño y la salida de Luciatti: el delantero no rindió", "ABC Color", "https://abc/1", 20),
    ("Cerro Porteño rescinde con Edu Nascimento tras un torneo gris", "D10", "https://d10/2", 30),
    ("Críticas en Cerro Porteño por el bajo rendimiento de S. Mosquera", "La Nación", "https://ln/3", 40),
    ("Cerro Porteño: el fichaje de Maidana que no funcionó", "Última Hora", "https://uh/4", 50),
    ("Libertad ganó 2-0 en Tuyucá", "ABC Color", "https://abc/5", 5),
]


def test_find_club_y_angulo(ctx: Context) -> None:
    assert monitor.find_club(ctx, "Jugadores de Cerro que no funcionaron")["nombre"] == "Cerro Porteño"
    assert monitor.find_club(ctx, "Atlético Nacional ganó") is None
    assert monitor.angle_for(ctx, "Jugadores de Cerro que no funcionaron")[0] == "no_funcionaron"
    assert monitor.angle_for(ctx, "Los mejores refuerzos")[0] == "fichajes"


@respx.mock
def test_pedido_vago_investiga_en_vez_de_pedir_datos(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(CERRO)))
    c = pedido.build_candidate(ctx, {"tema": "Jugadores de Cerro que no funcionaron"}, "telegram")
    assert c.data["investigado"] and len(c.data["facts"]) >= 3
    assert all("(" in f and ")" in f for f in c.data["facts"])   # cada dato lleva su medio
    assert not any("Libertad" in f for f in c.data["facts"])
    assert "ABC Color" in c.data["fuente"]
    piece = TemplateWriter().write(c)
    assert len(piece.slides) == c.n_slides


@respx.mock
def test_sin_titulares_ofrece_investigar_sin_inventar(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed([])))
    ok, msg = pedido.add(ctx, {"tema": "Jugadores de Cerro que no funcionaron"}, "telegram")
    assert not ok and "busqué en medios paraguayos" in msg and not ctx.state.queue


@respx.mock
def test_nombres_sueltos_se_sostienen_con_titular(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(CERRO)))
    req = {"tema": "Jugadores de Cerro que no funcionaron", "texto": "Edu Nascimento | Luciatti Pérez | S. Mosquera"}
    c = pedido.build_candidate(ctx, req, "voz")
    assert c.data["facts"][0].startswith("Edu Nascimento: ") and "(D10)" in c.data["facts"][0]


@respx.mock
def test_rehacer_suma_un_jugador(ctx: Context) -> None:
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(CERRO[:2])))
    c = pedido.build_candidate(ctx, {"tema": "Jugadores de Cerro que no funcionaron"}, "telegram")
    n0 = len(c.data["facts"])
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(CERRO)))
    ok, _ = pedido.redo(ctx, c.data, "falta un cuarto jugador")
    assert ok
    new = pedido.queued(ctx)[-1].candidate["data"]
    assert len(new["facts"]) == n0 + 1 and len(set(new["facts"])) == len(new["facts"])


def test_texto_tras_rechazo_rehace(ctx: Context) -> None:
    assert pedido.is_redo_request("falta un cuarto jugador") and pedido.is_redo_request("faltó Fulano, agregalo")
    assert pedido.is_redo_request("No me gusta, hacé la lista con 4 jugadores")
    assert not pedido.is_redo_request("foto mala") and not pedido.is_redo_request("no")


@respx.mock
def test_scan_propone_tema_caliente_con_dos_medios(ctx: Context) -> None:
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"] if c["nombre"] == "Cerro Porteño"]
    rows = [("Cerro Porteño presentó al refuerzo Fulano de Tal", "ABC Color", "https://abc/9", 3),
            ("Cerro Porteño cierra el fichaje de Fulano de Tal", "D10", "https://d10/9", 4),
            ("Fichaje en Cerro Porteño: llega Fulano de Tal", "Última Hora", "https://uh/9", 5)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 1
    item = ctx.state.queue[0]
    assert item.dedupe_key.startswith("MONITOR:cerro-porteno:fichajes:") and item.priority_score < 90
    d = item.candidate["data"]
    assert d["pedido"] and d["monitor"] and len(d["fuentes"]) == 3 and d["equipo"] == "Cerro Porteño"
    assert pillar.scan(ctx) == 0   # el mismo tema no se repite


@respx.mock
def test_scan_sin_tema_caliente_no_propone(ctx: Context) -> None:
    ctx.settings.paraguay["clubes"] = ctx.settings.paraguay["clubes"][:2]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(
        [("Olimpia ganó 1-0 en el clásico", "ABC Color", "https://abc/1", 2)])))
    assert pillar.scan(ctx) == 0 and not ctx.state.queue


def test_slots_de_monitoreo(ctx: Context) -> None:
    due = due_tasks(ctx.state, ctx.clock, py(2026, 12, 14, 8, 5), ctx.settings.section("schedule"))
    assert "monitor_08" in due


def test_referencias_con_web_estan_conectadas_al_monitoreo(ctx: Context) -> None:
    import yaml

    from bot.config import CONFIG_DIR
    refs = yaml.safe_load((CONFIG_DIR / "referencias.yaml").read_text())["referencias"]
    m = monitor.cfg(ctx)
    sites = {x["site"] for x in [*m["medios"], *m["medios_mundo"]]}
    cuentas = [r for grupo in refs.values() for r in grupo]
    assert len(cuentas) == 20
    for r in cuentas:
        assert not r["web"] or r["web"] in sites, r["cuenta"]


def test_rumor_se_rotula_y_no_se_afirma(ctx: Context) -> None:
    h = monitor.Hit("Cerro Porteño", "Cerro Porteño sondea a Fulano, según ABC", "ABC Color", "u", None)
    assert monitor.classify(ctx, h) == "rumores"
    oficial = monitor.Hit("Cerro Porteño", "Cerro Porteño oficializó a Fulano", "ABC Color", "u2", None)
    assert monitor.classify(ctx, oficial) == "fichajes"


@respx.mock
def test_scan_de_rumor_exige_dos_medios_y_va_rotulado(ctx: Context) -> None:
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"] if c["nombre"] == "Cerro Porteño"]
    rows = [("Cerro Porteño sondea a Fulano de Tal, según el entorno", "ABC Color", "https://abc/r", 3),
            ("Suena en Cerro Porteño el delantero Fulano de Tal", "D10", "https://d10/r", 4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 1
    d = ctx.state.queue[0].candidate["data"]
    assert d["rumor"] and "sin confirmar" in d["tema"]
    from bot.ai.client import brief_for
    from bot.pillars.base import Candidate
    assert "RUMOR" in brief_for(Candidate.model_validate(ctx.state.queue[0].candidate))
    piece = TemplateWriter().write(Candidate.model_validate(ctx.state.queue[0].candidate))
    assert "Rumor: ningún club lo confirmó" in piece.caption
@respx.mock
def test_un_solo_medio_no_es_tema_caliente(ctx: Context) -> None:
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"] if c["nombre"] == "Cerro Porteño"]
    rows = [(f"Cerro Porteño: fichaje número {i} de la semana", "ABC Color", f"https://abc/{i}", i + 1)
            for i in range(4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 0 and not ctx.state.queue


def _olimpia(ctx: Context) -> None:
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"] if c["nombre"] == "Olimpia"]


@respx.mock
def test_monitor_arma_alerta_de_mercado_sola(ctx: Context) -> None:
    _olimpia(ctx)
    rows = [("Olimpia rechazó una oferta de 7.500.000$ por Eduardo Delmás: hay interés del Grupo City", "ABC Color",
             "https://abc/a", 3),
            ("Interés del Grupo City por Eduardo Delmás, la figura de Olimpia, según Última Hora", "Última Hora",
             "https://uh/a", 4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 1
    item = ctx.state.queue[0]
    d = item.candidate["data"]
    assert item.dedupe_key.startswith("MONITOR:olimpia:rumores:") and item.priority_score < 90
    assert d["alerta"]["estado"] == "rumor" and d["alerta"]["cifra"] == "$7.5M" and d["rumor"]
    assert d["alerta"]["protagonista"] == "Eduardo Delmás" and len(d["alerta"]["fuentes"]) == 2
    assert d["protagonistas"] == ["Eduardo Delmás"] and d["monitor"] and item.candidate["n_slides"] == 1
    piece = TemplateWriter().write(Candidate.model_validate(item.candidate))
    assert len(piece.slides) == 1 and "ABC Color" in piece.caption


@respx.mock
def test_monitor_alerta_confirmada_si_titular_oficial(ctx: Context) -> None:
    _olimpia(ctx)
    rows = [("Olimpia oficializó a Eduardo Delmás como refuerzo", "ABC Color", "https://abc/b", 3),
            ("Es oficial: Eduardo Delmás ficha por Olimpia, anunció el club", "D10", "https://d10/b", 4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 1
    d = ctx.state.queue[0].candidate["data"]
    assert d["alerta"]["estado"] == "confirmado" and not d["rumor"]


@respx.mock
def test_monitor_sin_jugador_identificado_sale_carrusel(ctx: Context) -> None:
    _olimpia(ctx)
    rows = [("Olimpia sondea refuerzos para la próxima temporada, según fuentes", "ABC Color", "https://abc/c", 3),
            ("Olimpia tiene interés en dos delanteros para 2027", "D10", "https://d10/c", 4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    assert pillar.scan(ctx) == 1
    d = ctx.state.queue[0].candidate["data"]
    assert "alerta" not in d and d["rumor"]


@respx.mock
def test_tope_de_dos_piezas_de_monitoreo_por_dia(ctx: Context) -> None:
    ctx.settings.paraguay["monitor"]["max_propuestas_por_dia"] = 2
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"]
                                       if c["nombre"] in ("Olimpia", "Cerro Porteño", "Libertad")]
    def reply(request: httpx.Request) -> httpx.Response:
        club = "Olimpia" if "Olimpia" in str(request.url.params.get("q")) else \
            "Cerro Porteño" if "Cerro" in str(request.url.params.get("q")) else "Libertad"
        rows = [(f"{club} cierra el fichaje de Mario Benítez", "ABC Color", f"https://abc/{club}1", 3),
                (f"{club} presentó a Mario Benítez como refuerzo", "D10", f"https://d10/{club}1", 4)]
        return httpx.Response(200, text=feed(rows))
    respx.get(GN).mock(side_effect=reply)
    assert pillar.scan(ctx) == 2
    assert pillar.scan(ctx) == 0   # ya están las 2 del día


@respx.mock
def test_titular_de_policia_no_es_fichaje_de_nacional(ctx: Context) -> None:
    """16-dic: «Piquetes tras temporal: Policía Nacional promete refuerzo de calles» se coló como fichaje de Nacional."""
    ctx.settings.paraguay["clubes"] = [c for c in ctx.settings.paraguay["clubes"] if c["nombre"] == "Nacional"]
    rows = [("AUDIO: Piquetes tras temporal: Policía Nacional promete refuerzo de calles", "abc.com.py", "https://abc/p", 2),
            ("Nacional refuerzo de calles tras el temporal en Asunción", "D10", "https://d10/p", 3),
            ("Nacional prioriza refuerzos paraguayos para 2027", "D10", "https://d10/n", 4)]
    respx.get(GN).mock(return_value=httpx.Response(200, text=feed(rows)))
    hits = monitor.club_hits(ctx, ctx.settings.paraguay["clubes"][0])
    assert [h.title for h in hits] == ["Nacional prioriza refuerzos paraguayos para 2027"]
    assert pillar.scan(ctx) == 0   # un solo medio con nota de fútbol: no es tema caliente


def test_nombre_ambiguo_pide_contexto_de_futbol(ctx: Context) -> None:
    assert monitor.es_ruido(ctx, "Piquetes en Asunción: la Policía pide calma")
    assert not monitor.es_ruido(ctx, "Nacional presentó a su nuevo delantero")
    assert monitor.tiene_contexto_futbol(ctx, "Nacional ganó 2-0 en Barrio Obrero")
    assert not monitor.tiene_contexto_futbol(ctx, "Nacional lanza campaña de vacunación")


def test_monitoreo_cubre_el_dia_de_8_a_22(ctx: Context) -> None:
    slots = ctx.settings.get("schedule", "monitor_slots")
    assert slots[0] == "08:00" and slots[-1] >= "20:00" and len(slots) >= 5
