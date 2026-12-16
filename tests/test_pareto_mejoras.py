"""Mejoras del análisis Pareto (15-dic): el validador repara la forma, el filtro de noticias es liviano y las
listas de pedidos exigen fuente."""

from __future__ import annotations

import pytest

from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, repair_piece, trim_hook, unknown_proper_nouns, validate_piece
from bot.context import Context
from bot.pillars import news, pedido
from bot.sources.rss import NewsItem

from .conftest import py

CFG = {"hashtags_min": 1, "hashtags_max": 5, "allowed_names": ["Cancha", "Sur"]}
DATA = {"title": "Olimpia ganó 2-1", "summary": "Olimpia venció 2-1 a Cerro con goles al 10 y al 81."}


def _pieza(caption: str, tags: list[str] | None = None) -> Pieza:
    return Pieza(pilar="NOTICIA", slides=[Slide(titulo="Olimpia ganó 2-1", cuerpo="Venció a Cerro")],
                 caption=caption, hashtags=tags or ["olimpia"], datos_usados=[])


def test_gancho_largo_se_recorta_en_fin_de_oracion() -> None:
    cap = ("Olimpia ganó 2-1 a Cerro con goles al 10 y al 81 en una noche de clásico. "
           + "Después del partido hubo muchas declaraciones sobre lo que viene en el torneo y el equipo " * 2)
    out = trim_hook(cap)
    first = out.splitlines()[0]
    assert len(first) <= 120 and first.endswith("clásico.")
    assert "Después del partido" in out   # lo recortado pasa a la línea siguiente, no se pierde


def test_gancho_largo_sin_punto_corta_en_palabra_completa() -> None:
    cap = "Olimpia ganó 2-1 a Cerro " + "con muchísimas ganas " * 10
    first = trim_hook(cap).splitlines()[0]
    assert len(first) <= 121 and first.endswith("…") and not first.endswith(" …")


def test_gancho_corto_no_se_toca() -> None:
    assert trim_hook("Olimpia ganó 2-1") == "Olimpia ganó 2-1"


def test_validate_repara_gancho_largo_y_hashtags_de_mas() -> None:
    p = _pieza("Olimpia ganó 2-1 a Cerro. " + "detalle del partido " * 12, tags=list("abcdefgh"))
    validate_piece(p, expected_slides=(1,), data=DATA, cfg=CFG)
    assert len(p.caption.splitlines()[0]) <= 120 and len(p.hashtags) == 5


def test_no_se_reparan_cifras_inventadas() -> None:
    p = _pieza("Olimpia ganó 7-1 a Cerro")
    with pytest.raises(PiezaInvalida, match="números"):
        validate_piece(p, expected_slides=(1,), data=DATA, cfg=CFG)


def test_reparacion_se_puede_apagar() -> None:
    p = _pieza("Olimpia ganó 2-1 a Cerro. " + "Detalle del partido " * 12)
    assert repair_piece(p, {**CFG, "reparar_forma": False}) == []


def test_sustantivo_comun_al_abrir_frase_no_es_nombre() -> None:
    assert unknown_proper_nouns(["Definición clara. Olimpia ganó."], DATA) == []
    assert unknown_proper_nouns(["Gol de Borja."], DATA) == ["Borja"]


def _item(title: str, summary: str = "") -> NewsItem:
    return NewsItem(feed="ole", title=title, link="https://x/" + title[:5], canonical="https://x/" + title,
                    summary=summary, published=None, trusted=False, weight=1.0)


def test_prefiltro_descarta_sin_ia_lo_que_no_nombra_nada_nuestro(ctx: Context) -> None:
    items = [_item("Recetas de cocina de verano"), _item("Cerro Porteño ganó el clásico"),
             _item("Real Madrid anunció su nuevo fichaje oficial")]
    out = news._prefilter(ctx, items, {"prefilter": True, "max_classify_per_day": 30})
    assert {i.title for i in out} == {"Cerro Porteño ganó el clásico", "Real Madrid anunció su nuevo fichaje oficial"}
    assert not any("cocina" in i.title for i in out)


def test_prefiltro_respeta_tope_diario(ctx: Context) -> None:
    items = [_item(f"Cerro Porteño ganó partido {n}") for n in range(5)]
    ctx.clock.set(py(2026, 12, 13, 23, 30))   # a esta hora ya se puede gastar todo el tope diario
    ctx.state.daily.news_classified = 28
    assert len(news._prefilter(ctx, items, {"max_classify_per_day": 30})) == 2
    ctx.state.daily.news_classified = 30
    assert news._prefilter(ctx, items, {"max_classify_per_day": 30}) == []


def test_prefiltro_apagado_deja_todo(ctx: Context) -> None:
    items = [_item("Recetas de cocina de verano")]
    assert news._prefilter(ctx, items, {"prefilter": False}) == items


LISTA = {"tema": "Refuerzos de Cerro Porteño 2027", "texto": "Romero: llega libre | Benítez: llega a préstamo",
         "formato": "carrusel"}


def test_lista_sin_fuente_no_se_arma(ctx: Context) -> None:
    ok, msg = pedido.add(ctx, dict(LISTA), "telegram")
    assert not ok and "fuente" in msg and pedido.needs_help(msg) and not ctx.state.queue


def test_lista_con_fuente_si_se_arma(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, {**LISTA, "fuente": "ABC Color"}, "telegram")
    assert c.data["fuente"] == "ABC Color"


def test_tope_de_noticias_a_la_ia_se_reparte_en_el_dia(ctx: Context) -> None:
    """16-dic: el tope de 30 se agotaba de madrugada (feeds europeos) y de 07:00 a 22:00 no se clasificaba nada."""
    ctx.clock.set(py(2026, 12, 13, 6, 40))
    madrugada = news.allowed_today(ctx, 120, 0.2)
    assert madrugada <= 24   # nunca más del 20 % antes de las 08:00
    ctx.clock.set(py(2026, 12, 13, 8, 5))
    assert 24 <= news.allowed_today(ctx, 120, 0.2) <= 30
    ctx.clock.set(py(2026, 12, 13, 15, 0))
    assert 60 <= news.allowed_today(ctx, 120, 0.2) <= 80
    ctx.clock.set(py(2026, 12, 13, 23, 59))
    assert news.allowed_today(ctx, 120, 0.2) >= 120
    items = [_item(f"Cerro Porteño ganó partido {n}") for n in range(12)]
    ctx.clock.set(py(2026, 12, 13, 6, 40))
    ctx.state.daily.news_classified = 24   # lo permitido de madrugada ya se gastó
    assert news._prefilter(ctx, items, {"max_classify_per_day": 120, "night_share": 0.2}) == []
    ctx.clock.set(py(2026, 12, 13, 12, 0))   # a mediodía vuelve a haber cupo
    assert len(news._prefilter(ctx, items, {"max_classify_per_day": 120, "night_share": 0.2})) == 12
