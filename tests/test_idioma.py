"""Ninguna pieza sale ni llega a aprobación en inglés (caso Le Tissier, 17-dic)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from bot.ai.client import TemplateWriter
from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, validate_piece
from bot.lang import PiezaEnIngles, check_spanish, is_english
from bot.pillars.base import Candidate
from bot.women import is_women_news

CFG = {"max_words_per_slide": 25, "max_title_chars": 60, "max_caption_chars": 2200, "hashtags_min": 5,
       "hashtags_max": 10}
TITLE = "Le Tissier dreaming of World Cup with England"
SUMMARY = "Manchester United captain Maya Le Tissier says she is dreaming about playing at a Women's World Cup with England."
TEXTO = ("The 24-year-old was named WSL Player of the Month for November as she led her club side to four wins. "
         "She started both of England's World Cup qualifying play-off legs against Ukraine as England won 7-0.")


def test_detecta_ingles_y_no_confunde_nombres_propios() -> None:
    assert is_english(TITLE, 2) and is_english(SUMMARY) and is_english(TEXTO)
    assert not is_english("Manchester United Femenino ganó con goles de Maya Le Tissier")
    assert not is_english("Olimpia venció a Cerro Porteño en el clásico y es campeón")
    assert not is_english("Boca vs River")


def _news(women: bool = False) -> Candidate:
    from datetime import UTC, datetime
    return Candidate(dedupe_key="NEWS:x", pillar="NOTICIA", priority_score=80,
                     expires_at=datetime.now(UTC) + timedelta(hours=2), title=TITLE, template="noticia",
                     data={"title": TITLE, "summary": SUMMARY, "texto_fuente": TEXTO, "women": women}, n_slides=3)


def test_plantilla_no_copia_una_fuente_en_ingles() -> None:
    with pytest.raises(PiezaEnIngles):
        TemplateWriter().write(_news())


def test_plantilla_sigue_andando_con_fuente_en_espanol() -> None:
    c = _news()
    c.data.update(title="Olimpia vence a Cerro", summary="Olimpia venció a Cerro Porteño por 2-1 en el clásico de la fecha.",
                  texto_fuente="")
    c.title = "Olimpia vence a Cerro"
    c.n_slides = 1
    check_spanish(TemplateWriter().write(c))


def test_validador_rechaza_slide_en_ingles_para_reintentar() -> None:
    p = Pieza(pilar="NOTICIA", slides=[Slide(titulo="Le Tissier sueña con el Mundial", cuerpo=SUMMARY)],
              caption="Le Tissier sueña con el Mundial con Inglaterra", hashtags=list("abcde"), datos_usados=[])
    with pytest.raises(PiezaInvalida, match="inglés"):
        validate_piece(p, expected_slides=(1, 2, 3), data={"title": TITLE, "summary": SUMMARY}, cfg=CFG)


def test_noticia_femenina_se_detecta_y_el_validador_exige_decirlo() -> None:
    assert is_women_news(TITLE, SUMMARY, TEXTO)
    assert not is_women_news("Olimpia vence a Cerro", "Gol de Derlis González")
    p = Pieza(pilar="NOTICIA", slides=[Slide(titulo="Le Tissier sueña con el Mundial", cuerpo="Sueña con jugarlo")],
              caption="Le Tissier sueña con el Mundial", hashtags=list("abcde"), datos_usados=[])
    with pytest.raises(PiezaInvalida, match="Femenino"):
        validate_piece(p, expected_slides=(1, 2, 3), data={"title": TITLE, "summary": SUMMARY + " Mundial Sueña", "women": True}, cfg=CFG)
    p.slides[0].titulo = "Femenino: Le Tissier sueña con el Mundial"
    validate_piece(p, expected_slides=(1, 2, 3), data={"title": TITLE, "summary": SUMMARY + " Mundial Sueña", "women": True}, cfg=CFG)
