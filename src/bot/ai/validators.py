"""Reglas de negocio aplicadas después de parsear la salida del modelo."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from .hooks import check_hook
from .schemas import Pieza

NUM_RE = re.compile(r"\d+")
FORBIDDEN_CHARS = {"#"}


class PiezaInvalida(ValueError):
    pass


# Textos de relleno que nunca pueden salir en una pieza ("datos aún no disponibles", "sin información", etc.)
PLACEHOLDER_RE = re.compile(
    r"no\s+(est[aá]n?\s+)?disponibles?|a[uú]n\s+no\s+(hay|tenemos|est[aá])|sin\s+(datos|informaci[oó]n|estad[ií]sticas)"
    r"|datos\s+pendientes|a\s+confirmar|not\s+available|\bn/?d\b|\bpendiente[s]?\s+de\s+carga",
    re.I,
)


def placeholder_text(texts: list[str]) -> str:
    """Devuelve el primer texto de relleno encontrado ('' si no hay)."""
    for t in texts:
        m = PLACEHOLDER_RE.search(t or "")
        if m:
            return m.group(0)
    return ""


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
    filler = placeholder_text(visible)
    if filler:
        errors.append(f"texto de relleno prohibido: «{filler}» (si falta un dato, no se menciona)")
    unknown = sorted({n for n in _numbers(visible) if n not in allowed})
    if unknown:
        errors.append(f"números que no están en los datos: {', '.join(unknown[:10])}")
    # anti-invento en noticias: todo nombre propio debe estar en la fuente (título, resumen o artículo)
    if piece.pilar == "NOTICIA" or data.get("pedido") or data.get("formato") == "relato":
        unknown_names = unknown_proper_nouns(visible, data, extra_allowed=cfg.get("allowed_names", []))
        if unknown_names:
            errors.append(f"nombres que no están en la fuente: {', '.join(unknown_names[:10])}")
    # copywriting: gancho concreto, no genérico y coherente con los datos; títulos de slide distintos
    if cfg.get("validar_ganchos", True) and piece.slides:
        errors.extend(check_hook(piece.pilar, piece.caption, piece.slides[0].titulo, data))
        if piece.pilar in ("NOTICIA", "HISTORIA_DATO"):
            titles = [_fold(s.titulo).strip() for s in piece.slides[1:]]
            if len(set(titles)) < len(titles):
                errors.append("hay títulos de slide repetidos: cada slide necesita un título distinto")
    if errors:
        raise PiezaInvalida("; ".join(errors))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


# Palabras con mayúscula que no son hechos (artículos, conectores, términos genéricos del fútbol).
COMMON_CAPS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "y", "o", "de", "del", "en", "con", "por", "para",
    "tras", "sin", "su", "sus", "al", "lo", "que", "se", "es", "no", "si", "ya", "hoy", "ayer", "mañana",
    "este", "esta", "estos", "estas", "ese", "esa", "qué", "quién", "cómo", "cuándo", "dónde", "cuál", "así",
    "final", "gol", "goles", "partido", "fútbol", "futbol", "último", "ultimo", "momento", "más", "mas",
    "contexto", "fuente", "seguinos", "comentá", "comenta", "contanos", "opinás", "opinas", "atención",
    "oficial", "confirmado", "urgente", "dt", "var", "copa", "liga", "torneo", "campeón", "campeon", "técnico",
}
_CAP_RE = re.compile(r"(?<![\w@#])([A-ZÁÉÍÓÚÑÜ][\wáéíóúñü'’-]+)")


def unknown_proper_nouns(visible: list[str], data: dict[str, Any], extra_allowed: list[str] | None = None) -> list[str]:
    corpus = _fold(json.dumps(data, ensure_ascii=False, default=str))
    allowed = COMMON_CAPS | {_fold(a) for a in (extra_allowed or [])}
    unknown: list[str] = []
    for text in visible:
        for m in _CAP_RE.finditer(text):
            word = m.group(1).strip("'’-")
            f = _fold(word)
            if len(f) < 3 or f in allowed or f in corpus:
                continue
            # tolera plurales/terminaciones: "Paraguayos" vs "paraguayo"
            if len(f) > 5 and f[:-2] in corpus:
                continue
            if word not in unknown:
                unknown.append(word)
    return unknown
