"""Detector liviano de texto en inglés (sin dependencias, sin IA): ninguna pieza puede salir en inglés."""

from __future__ import annotations

import re
from typing import Any

# Palabras funcionales que casi nunca existen en español (se excluyen las ambiguas: "me", "he", "son", "a", "no", "con").
EN_WORDS = frozenset((
    "the", "and", "with", "says", "said", "has", "have", "had", "his", "her", "their", "will", "would", "after",
    "for", "of", "to", "is", "are", "was", "were", "been", "from", "about", "against", "dreaming", "this", "that",
    "which", "who", "as", "at", "by", "on", "in", "he", "she", "they", "it", "its", "but", "not", "also", "up",
    "over", "into", "season", "player", "club", "win", "wins", "won", "named", "led", "started", "both",
))
# Se excluyen las que también son español: "a", "as" (plural de "as"), "he", "on"/"in"/"it" no existen en español.
ES_WORDS = frozenset((
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "en", "con", "por", "para", "que", "se",
    "su", "sus", "al", "lo", "es", "fue", "ser", "y", "o", "pero", "tras", "como", "más", "ya", "sin", "sobre",
    "entre", "desde", "hasta", "este", "esta", "quien", "dijo", "dice", "tiene", "tienen", "partido", "gol",
))
_AMBIGUOUS_EN = frozenset(("he", "as", "a"))
_WORD = re.compile(r"[a-záéíóúñü']+", re.I)


def english_ratio(text: str) -> tuple[int, int]:
    """(palabras inglesas, palabras españolas) según las palabras funcionales de cada idioma."""
    words = [w.lower() for w in _WORD.findall(text or "")]
    en = sum(1 for w in words if w in EN_WORDS and w not in _AMBIGUOUS_EN and w not in ES_WORDS)
    es = sum(1 for w in words if w in ES_WORDS)
    return en, es


def is_english(text: str, min_words: int = 3) -> bool:
    """True si el texto está claramente en inglés. Un nombre propio inglés suelto («Manchester United») no alcanza."""
    en, es = english_ratio(text)
    return en >= min_words and en > es


def english_fragments(texts: list[str]) -> list[str]:
    """Textos de la lista que están en inglés (cada uno se evalúa por separado: un solo slide en inglés ya invalida)."""
    return [t for t in texts if t and is_english(t, 2)]


def piece_texts(piece: Any) -> list[str]:
    """Todos los textos visibles de una pieza (modelo Pieza o dict)."""
    d = piece if isinstance(piece, dict) else piece.model_dump()
    out = [str(d.get("caption", ""))]
    for s in d.get("slides", []) or []:
        out += [str(s.get("titulo", "")), str(s.get("cuerpo", "")), str(s.get("dato_destacado") or "")]
    return out


class PiezaEnIngles(ValueError):
    """La pieza (o su fuente) está en inglés y no hay forma de redactarla en español."""


def check_spanish(piece: Any) -> None:
    bad = english_fragments(piece_texts(piece))
    if bad:
        raise PiezaEnIngles(f"texto en inglés: «{bad[0][:70]}»")
