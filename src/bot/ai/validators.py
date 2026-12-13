"""Reglas de negocio aplicadas después de parsear la salida del modelo."""

from __future__ import annotations

import json
import re
from typing import Any

from .schemas import Pieza

NUM_RE = re.compile(r"\d+")
FORBIDDEN_CHARS = {"#"}


class PiezaInvalida(ValueError):
    pass


def _numbers(value: Any) -> set[str]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return {n.lstrip("0") or "0" for n in NUM_RE.findall(text)}


def validate_piece(piece: Pieza, *, expected_slides: tuple[int, ...], data: dict[str, Any], cfg: dict[str, Any]) -> None:
    errors: list[str] = []
    if len(piece.slides) not in expected_slides:
        errors.append(f"se esperaban {expected_slides} slides y llegaron {len(piece.slides)}")
    max_words = int(cfg.get("max_words_per_slide", 25))
    max_title = int(cfg.get("max_title_chars", 60))
    for i, s in enumerate(piece.slides, 1):
        if len(s.titulo) > max_title:
            errors.append(f"slide {i}: título de {len(s.titulo)} caracteres (máx {max_title})")
        words = len(s.cuerpo.split())
        if words > max_words:
            errors.append(f"slide {i}: cuerpo de {words} palabras (máx {max_words})")
    if len(piece.caption) > int(cfg.get("max_caption_chars", 2200)) - 120:  # margen para hashtags y ref
        errors.append("caption demasiado largo")
    hmin, hmax = int(cfg.get("hashtags_min", 5)), int(cfg.get("hashtags_max", 10))
    if not hmin <= len(piece.hashtags) <= hmax:
        errors.append(f"se esperaban {hmin}-{hmax} hashtags y llegaron {len(piece.hashtags)}")
    for h in piece.hashtags:
        if any(c in h for c in FORBIDDEN_CHARS) or " " in h:
            errors.append(f"hashtag inválido: {h!r} (sin '#' ni espacios)")
    # anti-alucinación: todo número del texto visible debe existir en los datos de entrada
    allowed = _numbers(data)
    visible = [piece.caption] + [s.titulo + " " + s.cuerpo + " " + (s.dato_destacado or "") for s in piece.slides]
    unknown = sorted({n for n in _numbers(visible) if n not in allowed})
    if unknown:
        errors.append(f"números que no están en los datos: {', '.join(unknown[:10])}")
    if errors:
        raise PiezaInvalida("; ".join(errors))
