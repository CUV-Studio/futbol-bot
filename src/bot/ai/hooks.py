"""Ganchos: guía de copywriting para el redactor, validación del gancho y gancho visual de la portada.

Todo es determinista y gratis (sin IA): el redactor recibe la guía como parte de su prompt y después el
validador revisa que el gancho no sea una frase genérica, sea concreto y no contradiga los datos.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

PROMPTS = Path(__file__).parent / "prompts"

# Pilares donde el gancho tiene que ser concreto (cifra o nombre que esté en los datos).
CONCRETE_PILLARS = {"NOTICIA", "POST_PARTIDO"}

GENERIC_RE = re.compile(
    r"gran\s+(victoria|triunfo|partido|jornada)|tres\s+puntos\s+(importantes|de\s+oro|clave)|partidazo"
    r"|no\s+te\s+lo\s+pierdas|incre[ií]ble\s+pero\s+cierto|te\s+contamos\s+todo|qu[eé]\s+te\s+pareci[oó]"
    r"|seguir\s+peleando|vamos\s+por\s+m[aá]s|fin\s+de\s+semana\s+a\s+pura|a\s+pura\s+emoci[oó]n"
    r"|\bimperdible\b|\bsin\s+palabras\b|no\s+vas\s+a\s+creer",
    re.I,
)
SCORE_RE = re.compile(r"(?<![\d./:-])(\d{1,2})\s*[-–]\s*(\d{1,2})(?![\d./:-])")
EMOJI_RE = re.compile(r"^[^\w¿¡\d]+", re.UNICODE)
MAX_HOOK_CHARS = 120


def writer_prompt(base: str | None = None) -> str:
    """Prompt del redactor: reglas inquebrantables + guía de copywriting y ganchos."""
    system = base if base is not None else (PROMPTS / "system.md").read_text(encoding="utf-8")
    return system.rstrip() + "\n" + (PROMPTS / "copy.md").read_text(encoding="utf-8")


def hook_line(caption: str) -> str:
    """Primera línea con texto del caption, sin emojis ni símbolos al comienzo."""
    for line in (caption or "").splitlines():
        line = EMOJI_RE.sub("", line.strip()).strip()
        if line:
            return line
    return ""


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _valid_scores(data: dict[str, Any]) -> set[tuple[int, int]]:
    """Marcadores reales de los datos (en el orden local-visitante y también invertido)."""
    pairs: set[tuple[int, int]] = set()
    sources = [data.get("goals") or {}, (data.get("score") or {}).get("penalty") or {}]
    for src in sources:
        try:
            h, a = int(src["home"]), int(src["away"])
        except (KeyError, TypeError, ValueError):
            continue
        pairs.add((h, a))
        pairs.add((a, h))
    return pairs


def _has_concrete(text: str, data: dict[str, Any]) -> bool:
    if re.search(r"\d", text):
        return True
    corpus = _fold(json.dumps(data, ensure_ascii=False, default=str))
    for m in re.finditer(r"(?<!^)(?<![.¿¡]\s)\b([A-ZÁÉÍÓÚÑ][\wáéíóúñü]{3,})", text):
        if _fold(m.group(1)) in corpus:
            return True
    # el primer palabra del texto también cuenta si es un nombre propio presente en los datos
    first = text.split(" ", 1)[0] if text else ""
    return bool(first[:1].isupper() and len(first) > 3 and _fold(first) in corpus)


def check_hook(pillar: str, caption: str, cover_title: str, data: dict[str, Any]) -> list[str]:
    """Errores del gancho (primera línea del caption y título de la portada). Lista vacía = gancho aceptable."""
    errors: list[str] = []
    line = hook_line(caption)
    if not line:
        return ["el caption no tiene gancho en la primera línea"]
    if GENERIC_RE.search(line) or GENERIC_RE.search(cover_title or ""):
        m = GENERIC_RE.search(line) or GENERIC_RE.search(cover_title or "")
        errors.append(f"gancho genérico: «{m.group(0) if m else ''}» (usá el dato más fuerte de los datos)")
    if len(line) > MAX_HOOK_CHARS:
        errors.append(f"gancho de {len(line)} caracteres (máx {MAX_HOOK_CHARS}): una sola idea, corta")
    if pillar in CONCRETE_PILLARS and not data.get("pedido") and not _has_concrete(line, data):
        errors.append("el gancho no tiene un dato concreto (cifra o nombre que esté en los datos)")
    valid = _valid_scores(data)
    if valid and pillar == "POST_PARTIDO":
        for text, where in ((line, "gancho"), (cover_title or "", "portada")):
            for m in SCORE_RE.finditer(text):
                pair = (int(m.group(1)), int(m.group(2)))
                if pair not in valid:
                    errors.append(f"el marcador {pair[0]}-{pair[1]} del {where} no coincide con los datos")
    return errors


def rotate(options: list[str], key: str, salt: str = "") -> str:
    """Variante estable según la clave de la pieza (la misma pieza siempre sale igual; distintas, distinto)."""
    if not options:
        return ""
    return options[int(hashlib.sha1((key + salt).encode()).hexdigest(), 16) % len(options)]


BIG_RE = re.compile(r"(?<![\w.,/:-])(\d{1,2}\s*[-–]\s*\d{1,2}|\d{1,3}(?:[.,]\d{3})+|\d{1,3}\s?%|(?:19|20)\d{2}|\d{1,3})(?![\w.,/:-])")


def cover_hook(slide: Any, pillar: str) -> dict[str, str]:
    """Gancho visual de la portada: la cifra más fuerte del título (marcador > año/monto > número) para
    dibujarla gigante. Solo sale de lo que ya dice el slide, nunca se inventa. {} si no hay cifra."""
    if pillar not in ("NOTICIA", "HISTORIA_DATO"):
        return {}
    texts = (slide.get("titulo"), slide.get("dato_destacado")) if isinstance(slide, dict) else (
        getattr(slide, "titulo", ""), getattr(slide, "dato_destacado", ""))
    for text in texts:
        m = BIG_RE.search(text or "")
        if m:
            big = re.sub(r"\s+", "", m.group(1).replace("–", "-"))
            if len(big) <= 6:
                return {"big": big}
    return {}
