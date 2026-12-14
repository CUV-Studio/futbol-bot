from __future__ import annotations

import pytest

from bot.ai.hooks import check_hook, cover_hook, hook_line, rotate, writer_prompt
from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, validate_piece
from bot.render.templates import SlideBuilder

CFG = {"max_words_per_slide": 25, "max_title_chars": 60, "max_caption_chars": 2200, "hashtags_min": 5,
       "hashtags_max": 10}
DATA = {"goals": {"home": 3, "away": 0}, "home": {"name": "Olimpia"}, "away": {"name": "Cerro"}}


def test_prompt_incluye_guia() -> None:
    p = writer_prompt()
    assert "Reglas inquebrantables" in p and "Gancho de texto" in p


def test_gancho_generico() -> None:
    errs = check_hook("POST_PARTIDO", "🔚 Gran victoria de Olimpia 3-0", "Olimpia 3-0", DATA)
    assert any("genérico" in e for e in errs)


def test_gancho_marcador_contradice() -> None:
    errs = check_hook("POST_PARTIDO", "🔚 Olimpia ganó 2-0 a Cerro", "Olimpia 2-0", DATA)
    assert any("no coincide" in e for e in errs)
    assert not check_hook("POST_PARTIDO", "🔚 Olimpia le ganó 3-0 a Cerro", "Olimpia 3-0 Cerro", DATA)
    assert not check_hook("POST_PARTIDO", "🔚 Cerro cayó 0-3 ante Olimpia", "Cerro 0-3", DATA)


def test_gancho_sin_dato_y_largo() -> None:
    assert any("concreto" in e for e in check_hook("NOTICIA", "Se viene algo grande en el club", "Algo", {"title": "Olimpia"}))
    assert any("máx" in e for e in check_hook("NOTICIA", "Olimpia " + "x" * 130, "t", {"title": "Olimpia"}))
    assert not check_hook("NOTICIA", "Olimpia confirmó la llegada de Cardozo", "t", {"title": "Olimpia Cardozo"})


def test_hook_line_ignora_emoji() -> None:
    assert hook_line("\n🔚 Olimpia 3-0\nresto") == "Olimpia 3-0"


def test_rotate_estable() -> None:
    opts = ["a", "b", "c"]
    assert rotate(opts, "k1") == rotate(opts, "k1")
    assert {rotate(opts, f"k{i}") for i in range(30)} == set(opts)


def test_cover_hook() -> None:
    assert cover_hook({"titulo": "Olimpia gana 3-0 en Asunción"}, "NOTICIA") == {"big": "3-0"}
    assert cover_hook({"titulo": "Tiene 1.250 goles"}, "HISTORIA_DATO") == {"big": "1.250"}
    assert cover_hook({"titulo": "Sin cifras acá"}, "NOTICIA") == {}
    assert cover_hook({"titulo": "Olimpia 3-0"}, "POST_PARTIDO") == {}
    assert cover_hook(Slide(titulo="En 1998 todo cambió", cuerpo=""), "NOTICIA") == {"big": "1998"}


def _pieza(caption: str, titles: tuple[str, str, str] = ("Olimpia 3-0", "El gol", "La figura")) -> Pieza:
    return Pieza(pilar="NOTICIA", slides=[Slide(titulo=t, cuerpo="Olimpia 3") for t in titles], caption=caption,
                 hashtags=list("abcde"), datos_usados=[])


def test_validador_integra_ganchos() -> None:
    data = {"title": "Olimpia 3-0", "summary": "Olimpia 3 El gol La figura"}
    validate_piece(_pieza("Olimpia golea 3-0"), expected_slides=(3,), data=data, cfg=CFG)
    with pytest.raises(PiezaInvalida, match="genérico"):
        validate_piece(_pieza("Olimpia, partidazo 3-0"), expected_slides=(3,), data=data, cfg=CFG)
    with pytest.raises(PiezaInvalida, match="repetidos"):
        validate_piece(_pieza("Olimpia golea 3-0", ("Olimpia 3-0", "El gol", "El gol")), expected_slides=(3,),
                       data=data, cfg=CFG)
    validate_piece(_pieza("Olimpia, partidazo 3-0"), expected_slides=(3,), data=data,
                   cfg={**CFG, "validar_ganchos": False})


def test_portada_con_cifra_gigante(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    import yaml
    cfg = yaml.safe_load((root / "config" / "settings.yaml").read_text(encoding="utf-8"))["render"]
    sb = SlideBuilder(root / "templates", cfg)
    piece = {"slides": [{"titulo": "Olimpia gana 3-0", "cuerpo": "x"}, {"titulo": "El gol", "cuerpo": "y"}]}
    pages = sb.build("NOTICIA", piece, {}, key="k")
    assert 'class="hook-big n3"' in pages[0] and "<div class=\"hook-big" not in pages[1]
    assert "swipe" in pages[0]
