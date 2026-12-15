"""Fixture de un club: mismo diseño que la agenda de partidos, partidos solo de lo que cargó el editor."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from bot.ai.client import TemplateWriter
from bot.config import TEMPLATES_DIR
from bot.context import Context
from bot.pillars import fixture, fotos_tg, pedido
from bot.render.templates import SlideBuilder

LINES = ["Fecha 1: Cerro Porteño vs Libertad (dom 25/01 16:00)", "Fecha 2: Olimpia vs Cerro Porteño",
         "Fecha 3: Cerro Porteño - Guaraní (sáb 08/02)", "Fecha 4: Nacional vs Cerro Porteño",
         "Fecha 5: Cerro Porteño vs Sol de América"]
REQ = {"tema": "Fixture de Cerro Porteño", "formato": "fixture", "equipo": "Cerro Porteño",
       "texto": " | ".join(LINES), "fuente": "Cerro Porteño (cuenta oficial)", "fotos": "captura-del-celular"}


def test_lineas_de_partidos_con_fecha_y_hora_opcionales() -> None:
    rows = fixture.parse_lines([*LINES, "Cerro Porteño ya conoce su camino"])   # la frase suelta no es un partido
    assert [(r["n"], r["home"], r["away"]) for r in rows][:3] == [
        (1, "Cerro Porteño", "Libertad"), (2, "Olimpia", "Cerro Porteño"), (3, "Cerro Porteño", "Guaraní")]
    assert rows[0]["fecha"] == "dom 25/01" and rows[0]["hora"] == "16:00" and rows[1]["hora"] == ""
    assert len(rows) == 5


def test_pedido_fixture_arma_la_agenda_sin_fotos_de_fondo(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, REQ, "telegram")
    d = c.data
    assert c.n_slides == 1 and d["carpeta_fotos"] == ""   # la carpeta de capturas no se usa de fondo
    assert d["fecha_py"] == "Fixture" and d["chip"] == "5 fechas" and len(d["fixtures"]) == 5
    assert d["fixtures"][0] == {"home": {"name": "Cerro Porteño", "logo": ""}, "away": {"name": "Libertad", "logo": ""},
                                "hora_py": "16:00", "league": {"name": "Fecha 1 · dom 25/01"}}
    piece = TemplateWriter().write(c)
    assert piece.caption.startswith("📅 Fixture de Cerro Porteño") and "Fecha 2: Olimpia vs Cerro Porteño" in piece.caption


def test_pedido_fixture_sin_partidos_pide_los_datos(ctx: Context) -> None:
    with pytest.raises(pedido.PedidoInvalido, match="necesito los partidos"):
        pedido.build_candidate(ctx, {**REQ, "texto": "Cerro ya conoce su camino"}, "telegram")


def _pages(ctx: Context, **extra: Any) -> list[str]:
    c = pedido.build_candidate(ctx, {**REQ, "texto": " | ".join(LINES[:5])}, "telegram")
    data = {**c.data, **extra}
    for fx in data["fixtures"]:   # escudos de prueba (los completa Visuals.fill_logos)
        for side in ("home", "away"):
            fx[side]["logo"] = "data:image/png;base64,ESCUDO" if fx[side]["name"] != "Sol de América" else ""
    return SlideBuilder(TEMPLATES_DIR, ctx.settings.section("render")).build(
        c.pillar, TemplateWriter().write(c).model_dump(), data, key="k")


def test_plantilla_portada_con_escudos_y_filas_de_4_partidos(ctx: Context) -> None:
    pages = _pages(ctx, photo={"uri": "data:image/jpeg;base64,CAPTURA", "credit": "x"},
                   backgrounds=[{"uri": "data:image/jpeg;base64,CAPTURA2"}])
    assert len(pages) == 3   # portada + 2 slides (4 + 1 partidos)
    assert "CAPTURA" not in "".join(pages)   # ni la captura ni ninguna foto de fondo
    assert "crest-strip" in pages[0] and "ESCUDO" in pages[0] and "FIXTURE DE CERRO" in pages[0].upper()
    assert "5 fechas" in pages[0]
    assert pages[1].count('class="row card"') == 4 and pages[2].count('class="row card"') == 1
    assert "Fecha 1 · dom 25/01" in pages[1] and "16:00" in pages[1] and ">VS<" in pages[1]
    assert 'class="crest sm"></span>' in pages[2]   # club sin escudo: hueco, no imagen rota


def test_fixture_de_capturas_pregunta_si_no_se_lee_con_certeza(ctx: Context, tmp_path: Path) -> None:
    folder = ctx.store.root / "fotos" / "cerro-fixture"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_bytes(b"\xff\xd8\xff")
    ctx.state.fotos_lote = {"folder": "cerro-fixture", "credit": "Cerro Porteño (cuenta oficial)",
                            "equipo": "Cerro Porteño", "tema": "fixture 2027", "n": 1, "at": ctx.now.isoformat()}
    req, msg = fotos_tg.make_request(ctx, "Prepara el carrusel del fixture de Cerro Porteño")   # sin Gemini: no se lee
    assert req is None and "No pude leer con certeza" in msg and "formato: fixture" in msg


def test_capturas_solo_van_de_foto_cuando_el_protagonista_es_una_persona(ctx: Context, tmp_path: Path) -> None:
    folder = ctx.store.root / "fotos" / "cerro-lote"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_bytes(b"\xff\xd8\xff")
    lote = {"folder": "cerro-lote", "credit": "ABC Color", "equipo": "Cerro Porteño", "tema": "", "n": 1,
            "at": ctx.now.isoformat()}
    ctx.state.fotos_lote = dict(lote)
    persona, _ = fotos_tg.make_request(ctx, "Crea el carrusel de Ángel Romero")
    assert persona is not None and persona["fotos"] == "cerro-lote"
    club, _ = fotos_tg.make_request(ctx, "Crea el carrusel del plantel de Cerro Porteño")
    assert club is not None and club["fotos"] == ""
