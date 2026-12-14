"""Slides de una captura: arriba el protagonista (recorte), la foto de la nota o la silueta; nunca vacío."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image

from bot.config import load_settings
from bot.media.crop import crop_person
from bot.render.templates import SlideBuilder

ROOT = Path(__file__).resolve().parents[1]
SLIDES = [{"titulo": "Portada", "cuerpo": "x"},
          {"titulo": "Ángel Romero: acuerdo", "cuerpo": "Firmó por dos años."},
          {"titulo": "Alan Benítez: sigue", "cuerpo": "Renovó."},
          {"titulo": "Otro dato", "cuerpo": "Sin persona."},
          {"titulo": "¿Qué te parece?", "cuerpo": "Contanos."}]


def _build(data: dict[str, Any]) -> list[str]:
    b = SlideBuilder(ROOT / "templates", load_settings({}).section("render"))
    base = {"origen": "captura", "pedido": True, "tema_visual": "fichaje", "colores_club": ["#cc0000", "#ffffff"],
            "protagonistas": ["Ángel Romero", "Alan Benítez", ""]}
    return b.build("HISTORIA_DATO", {"slides": SLIDES}, {**base, **data}, key="k")


def test_recorte_de_persona_va_arriba_con_su_nombre_y_credito() -> None:
    cap = {"general": {"uri": "data:image/jpeg;base64,GENERAL", "credit": "Foto: ABC Color"},
           "personas": {"angel-romero": {"uri": "data:image/jpeg;base64,ROMERO", "credit": "Foto: ABC Color"}}}
    pages = _build({"captura": cap})
    assert 'class="hero persona"' in pages[1] and "ROMERO" in pages[1] and "Ángel Romero</div>" in pages[1]
    assert "Foto: ABC Color" in pages[1] and "has-hero" in pages[1] and '<div class="num">' not in pages[1]
    # Alan Benítez no tiene recorte: foto general de la nota, SIN nombrarlo como si fuera él
    assert 'class="hero general"' in pages[2] and "GENERAL" in pages[2] and "Alan Benítez</div>" not in pages[2]
    # dato sin persona: también foto general, pero con otro encuadre que el slide anterior
    assert 'class="hero general"' in pages[3]
    assert "18% 22%" in pages[2] and "82% 22%" in pages[3]
    assert 'class="hero' not in pages[0]


def test_foto_libre_o_guardada_del_jugador_gana_a_la_general() -> None:
    cap = {"general": {"uri": "data:image/jpeg;base64,GENERAL", "credit": "Foto: ABC Color"}, "personas": {}}
    sp = {"2": {"uri": "data:image/jpeg;base64,LIBRE", "credit": "Foto: Ana / CC BY · editada", "subject": "Ángel Romero"}}
    pages = _build({"captura": cap, "slide_photos": sp})
    assert 'class="hero persona"' in pages[1] and "LIBRE" in pages[1] and "Foto: Ana" in pages[1]
    assert "GENERAL" not in pages[1]


def test_sin_fotos_queda_la_silueta_conceptual_con_colores_del_club() -> None:
    pages = _build({"captura": {"general": None, "personas": {}}})
    for i in (1, 2, 3):
        assert 'class="hero silueta"' in pages[i] and "ILUSTRACIÓN CONCEPTUAL" in pages[i] and "#cc0000" in pages[i]
    assert "Ángel Romero</div>" in pages[1]   # el nombre va como rótulo, la silueta no tiene rostro
    assert 'class="hero' not in pages[4]       # el cierre sin foto queda como siempre


def test_cierre_con_foto_general_y_pieza_que_no_es_captura() -> None:
    cap = {"general": {"uri": "data:image/jpeg;base64,GENERAL", "credit": "Foto: ABC Color"}, "personas": {}}
    assert 'class="hero general"' in _build({"captura": cap})[4]
    assert 'class="hero' not in _build({"origen": "voz", "captura": cap})[1]


def test_recorte_de_persona_exige_tamano_y_caja_valida() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (1600, 900), (90, 90, 90)).save(buf, "JPEG")
    img = buf.getvalue()
    out = crop_person(img, [100, 400, 700, 600])
    assert out is not None
    got = Image.open(io.BytesIO(out))
    assert min(got.size) >= 240 and abs(got.width - got.height) <= 2
    assert crop_person(img, [100, 400, 120, 410]) is None   # demasiado chico
    assert crop_person(img, [700, 400, 100, 600]) is None   # caja invertida
    assert crop_person(b"no es imagen", [0, 0, 500, 500]) is None
