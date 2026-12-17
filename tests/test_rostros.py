"""Diseño sin tapar rostros: en una portada con foto, número, titular, etiquetas, escudos y marcador quedan por debajo
de la zona del rostro (--face-safe-bottom). Se mide con Chromium real sobre una foto sintética con la cara arriba."""

from __future__ import annotations

import base64
import io
from typing import Any

import pytest
from PIL import Image, ImageDraw

from bot.config import TEMPLATES_DIR, load_settings
from bot.render.images import LogoCache
from bot.render.renderer import Renderer
from bot.render.templates import SlideBuilder

SAFE_BOTTOM = 640          # px del lienzo 1080x1350: arriba de esto solo van el logo y el contador
CONTENT = ".pill,.headline,.hook-big,.body,.chip,.box,.band,.versus,.comp,.hour,.kicker,.sub,.status,.crest-badge,.crest-hero,.stamp,.team-name"


def face_photo() -> str:
    im = Image.new("RGB", (1080, 1350), (120, 40, 40))
    d = ImageDraw.Draw(im)
    d.ellipse((300, 70, 780, 840), fill=(60, 60, 100))
    d.ellipse((324, 135, 756, 590), fill=(224, 172, 140))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def sl(titulo: str, cuerpo: str = "Cuerpo de ejemplo que cuenta lo ocurrido y por qué importa.", dato: str = "") -> dict[str, str]:
    return {"titulo": titulo, "cuerpo": cuerpo, "dato_destacado": dato}


def _team(name: str) -> dict[str, Any]:
    return {"id": 1, "name": name, "logo": ""}


FIXTURE = {"league": {"id": 1, "name": "Copa Libertadores", "round": "Octavos", "logo": ""}, "home": _team("Olimpia"),
           "away": _team("Flamengo"), "goals": {"home": 3, "away": 2}, "status": "FT", "hora_py": "20:00",
           "fecha_py": "miércoles 17 de diciembre", "venue": "Estadio Defensores del Chaco", "city": "Asunción"}
LARGO = ("Olimpia anunció oficialmente la incorporación del atacante, que firmó por dos temporadas y se sumará a la "
         "pretemporada en enero junto al plantel completo del club franjeado.")

CASES = {
    "noticia_con_numero": ("NOTICIA", [sl("Cayó 4-2 pero cumplió su sueño", "Fashion Sakala enfrentó a Al Nassr.", "4-2")], {}),
    "noticia_larga": ("NOTICIA", [sl("Olimpia presentó a su nuevo delantero para la temporada 2027 con contrato por dos años", LARGO, "2 años")], {}),
    "historia": ("HISTORIA_DATO", [sl("La noche que Paraguay hizo historia en Asunción", "Relato.", "1979")], {"formato": "historia"}),
    "resultado": ("POST_PARTIDO", [sl("Olimpia venció 3-2 a Flamengo en un partidazo")], {**FIXTURE, "plan": ["marcador"]}),
    "previa": ("PREVIA", [sl("Hoy se juega la gran final", "Olimpia y Flamengo se ven las caras esta noche.")], dict(FIXTURE)),
    "legionarios": ("LEGIONARIOS", [sl("Así les fue a los paraguayos en el exterior", "Fin de semana con goles.")],
                    {"fecha_py": "lunes 14", "players": [{"name": "A", "club": "B", "resumen": "1 gol", "logo": ""}]}),
}


@pytest.fixture(scope="module")
def renderer(tmp_path_factory: pytest.TempPathFactory) -> Any:
    tmp = tmp_path_factory.mktemp("rostros")
    r = Renderer(TEMPLATES_DIR, load_settings({}).section("render"), tmp,
                 LogoCache(tmp, TEMPLATES_DIR / "assets/img/generic_crest.svg", offline=True))
    if not r.available():
        pytest.skip("Chromium no disponible (python -m playwright install chromium)")
    yield r
    r.close()


def _top_of_content(page: Any) -> float:
    return float(page.evaluate(
        """(sel) => { let m = 1e9; for (const e of document.querySelectorAll(sel)) {
          if (getComputedStyle(e).display === 'none') continue; const b = e.getBoundingClientRect();
          if (b.height > 2 && b.top < m) m = b.top; } return m; }""", CONTENT))


@pytest.mark.parametrize("name", list(CASES))
def test_portada_con_foto_deja_libre_la_cara(renderer: Any, name: str) -> None:
    pillar, slides, extra = CASES[name]
    data = {"photo": {"uri": face_photo(), "credit": "Foto: Autor / CC BY-SA 4.0 · Wikimedia Commons"},
            "entidades": ["Olimpia"], **extra}
    pages = renderer.html_pages(pillar, {"slides": slides, "caption": "x"}, data, "k")
    browser = renderer._ensure_browser()
    ctx = browser.new_context(viewport={"width": 1080, "height": 1350})
    try:
        page = ctx.new_page()
        page.set_content(pages[0], wait_until="load")
        page.evaluate("document.fonts.ready.then(() => true)")
        assert page.evaluate("window.__fit()") == []
        assert _top_of_content(page) >= SAFE_BOTTOM - 4, f"{name}: el contenido sube a la zona del rostro"
        # el número gigante no se dibuja sobre la cara cuando hay foto
        hook = page.query_selector(".hook-big")
        assert hook is None or not hook.is_visible()
    finally:
        ctx.close()


def _slide_classes(html: str) -> str:
    return html.split('<div class="slide ', 1)[1].split('"', 1)[0]


def test_sin_foto_el_numero_gigante_sigue(renderer: Any) -> None:
    pages = renderer.html_pages("NOTICIA", {"slides": [sl("Cayó 4-2 pero cumplió su sueño", dato="4-2")], "caption": "x"}, {}, "k")
    assert '<div class="hook-big' in pages[0] and "has-photo" not in _slide_classes(pages[0])


def test_retrato_interior_no_queda_tapado(renderer: Any) -> None:
    slides = [sl("Portada"), sl("El detalle", LARGO + " " + LARGO, "4-2")]
    data = {"entidades": ["Sakala"], "slide_photos": {"2": {"uri": face_photo(), "credit": "Foto: X"}}}
    pages = renderer.html_pages("NOTICIA", {"slides": slides, "caption": "x"}, data, "k")
    assert "has-portrait" in pages[1]
    ctx = renderer._ensure_browser().new_context(viewport={"width": 1080, "height": 1350})
    try:
        page = ctx.new_page()
        page.set_content(pages[1], wait_until="load")
        page.evaluate("document.fonts.ready.then(() => true)")
        assert page.evaluate("window.__fit()") == []
        portrait_bottom = page.evaluate("document.querySelector('.portrait').getBoundingClientRect().bottom")
        box_top = page.evaluate("document.querySelector('.box').getBoundingClientRect().top")
        assert box_top >= portrait_bottom
    finally:
        ctx.close()


def test_plantilla_marca_portada_y_zona_segura() -> None:
    b = SlideBuilder(TEMPLATES_DIR, load_settings({}).section("render"))
    html = b.build("NOTICIA", {"slides": [sl("Uno"), sl("Dos")], "caption": "x"}, {"photo": {"uri": "data:image/png;base64,AA"}}, "k")
    assert "cover" in _slide_classes(html[0]).split() and "cover" not in _slide_classes(html[1]).split()
    assert "--face-safe-bottom: 640px" in html[0]
