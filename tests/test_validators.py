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
