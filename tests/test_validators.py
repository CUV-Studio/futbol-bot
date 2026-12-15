from __future__ import annotations

import pytest

from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, validate_piece

CFG = {"max_words_per_slide": 25, "max_title_chars": 60, "max_caption_chars": 2200, "hashtags_min": 5,
       "hashtags_max": 10}
DATA = {"goals": {"home": 2, "away": 1}, "events": [{"minute": "81"}]}


def pieza(cuerpo: str = "Ganó con gol al 81", tags: list[str] | None = None) -> Pieza:
    return Pieza(pilar="PREVIA", slides=[Slide(titulo="Olimpia 2-1", cuerpo=cuerpo)], caption="Final 2-1",
                 hashtags=tags or ["a", "b", "c", "d", "e"], datos_usados=[])


def test_valida_ok() -> None:
    validate_piece(pieza(), expected_slides=(1,), data=DATA, cfg=CFG)


def test_numero_inventado() -> None:
    with pytest.raises(PiezaInvalida, match="números"):
        validate_piece(pieza("Gol al 90"), expected_slides=(1,), data=DATA, cfg=CFG)


def test_hashtags_y_palabras() -> None:
    with pytest.raises(PiezaInvalida, match="hashtags"):
        validate_piece(pieza(tags=["a"]), expected_slides=(1,), data=DATA, cfg=CFG)
    with pytest.raises(PiezaInvalida, match="palabras"):
        validate_piece(pieza("x " * 30), expected_slides=(1,), data=DATA, cfg=CFG)
    with pytest.raises(PiezaInvalida, match="slides"):
        validate_piece(pieza(), expected_slides=(4,), data=DATA, cfg=CFG)


from bot.ai.validators import _data_numbers, unknown_proper_nouns  # noqa: E402

NEWS = {"titulo": "Olimpia supera a Cerro con cinco goles de Derlis González",
        "resumen": "El campeón ganó por quinta vez seguida."}


def test_numero_escrito_en_letras_en_la_fuente() -> None:
    assert "5" in _data_numbers(NEWS)
    assert "7" not in _data_numbers(NEWS)


def test_numero_inventado_sigue_fallando_con_fuente_en_letras() -> None:
    p = Pieza(pilar="PREVIA", slides=[Slide(titulo="Olimpia", cuerpo="Ganó 7 veces")], caption="x",
              hashtags=["a", "b", "c", "d", "e"], datos_usados=[])
    with pytest.raises(PiezaInvalida, match="números"):
        validate_piece(p, expected_slides=(1,), data=NEWS, cfg=CFG)
    ok = Pieza(pilar="PREVIA", slides=[Slide(titulo="Olimpia", cuerpo="Ganó con 5 goles")], caption="x",
               hashtags=["a", "b", "c", "d", "e"], datos_usados=[])
    validate_piece(ok, expected_slides=(1,), data=NEWS, cfg=CFG)


def test_palabras_comunes_a_inicio_de_frase_no_son_nombres() -> None:
    visible = ["Victoria clave. Superó a Cerro con cinco goles.", "Derlis González brilló"]
    assert unknown_proper_nouns(visible, NEWS) == []


def test_nombre_inventado_sigue_detectado() -> None:
    assert unknown_proper_nouns(["Messi llegó a Cerro. Neymar firmó."], NEWS) == ["Messi", "Neymar"]
    assert unknown_proper_nouns(["Gran gol. Cerro y Falcao ganaron"], NEWS) == ["Falcao"]
