"""Reglas de negocio aplicadas después de parsear la salida del modelo."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from ..lang import english_fragments
from ..women import mentions_women
from .hooks import MAX_HOOK_CHARS, check_hook, hook_line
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


# Números escritos con letras en la fuente ("cinco goles") → su forma en dígitos. El texto visible solo se
# valida por dígitos, así que "5" es legítimo si la fuente dice "cinco". Se excluyen "un/una" (demasiado ambiguos).
NUMBER_WORDS = {
    "cero": 0, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8,
    "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiuno": 21,
    "veintiun": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24, "veinticinco": 25,
    "veintiseis": 26, "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30,
    "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90,
    "cien": 100, "ciento": 100, "doscientos": 200, "trescientos": 300, "quinientos": 500, "mil": 1000,
    "primero": 1, "primer": 1, "segundo": 2, "tercero": 3, "tercer": 3, "cuarto": 4, "quinto": 5, "sexto": 6,
    "septimo": 7, "octavo": 8, "noveno": 9, "decimo": 10,
    "doble": 2, "triple": 3, "hat-trick": 3, "triplete": 3, "doblete": 2, "bicampeon": 2, "tricampeon": 3,
}
_WORD_RE = re.compile(r"[a-z][a-z-]+")


def _numbers(value: Any) -> set[str]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return {n.lstrip("0") or "0" for n in NUM_RE.findall(text)}


def _data_numbers(value: Any) -> set[str]:
    """Dígitos de los datos más los números escritos con letras (cinco → 5)."""
    nums = _numbers(value)
    text = _fold(json.dumps(value, ensure_ascii=False, default=str))
    for w in _WORD_RE.findall(text):
        if w in NUMBER_WORDS:
            nums.add(str(NUMBER_WORDS[w]))
    return nums


def trim_hook(caption: str, max_chars: int = MAX_HOOK_CHARS) -> str:
    """Acorta la primera línea del caption a `max_chars` sin cambiar los hechos: corta en el último fin de
    oración que entre, o en la última palabra completa. Nunca agrega texto nuevo (salvo '…')."""
    line = hook_line(caption)
    if not line or len(line) <= max_chars:
        return caption
    cut = line[:max_chars]
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", cut)]
    if ends and ends[-1] >= max_chars // 2:
        short = cut[: ends[-1]].rstrip()
    else:
        short = cut.rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"
    resto = line[len(short.rstrip("…")):].strip()
    # lo que se recortó no se pierde: pasa a la línea siguiente del caption
    return caption.replace(line, short + ("\n" + resto if resto else ""), 1)


def repair_piece(piece: Pieza, cfg: dict[str, Any]) -> list[str]:
    """Arregla en el lugar los errores de forma que no tocan los hechos y devuelve qué arregló.

    Solo repara forma: gancho largo y exceso de hashtags. Cifras, nombres y relleno NO se reparan: siguen
    invalidando la pieza, porque ahí sí hay riesgo de publicar un dato inventado."""
    fixed: list[str] = []
    if cfg.get("reparar_forma", True):
        new = trim_hook(piece.caption)
        if new != piece.caption:
            piece.caption = new
            fixed.append("gancho recortado")
        hmax = int(cfg.get("hashtags_max", 10))
        if len(piece.hashtags) > hmax:
            piece.hashtags = piece.hashtags[:hmax]
            fixed.append("hashtags de más quitados")
    return fixed


def validate_piece(piece: Pieza, *, expected_slides: tuple[int, ...], data: dict[str, Any], cfg: dict[str, Any]) -> None:
    errors: list[str] = []
    repair_piece(piece, cfg)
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
    allowed = _data_numbers(data)
    visible = [piece.caption] + [s.titulo + " " + s.cuerpo + " " + (s.dato_destacado or "") for s in piece.slides]
    filler = placeholder_text(visible)
    if filler:
        errors.append(f"texto de relleno prohibido: «{filler}» (si falta un dato, no se menciona)")
    ingles = english_fragments(visible)
    if ingles:
        errors.append(f"texto en inglés: «{ingles[0][:60]}». Traducí TODO al español rioplatense (titular, cuerpo y caption)")
    if data.get("women") and piece.slides and not mentions_women(piece.slides[0].titulo + " " + piece.caption):
        errors.append("es fútbol femenino y el titular o el gancho no lo dicen: empezá el titular con «Femenino:»")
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
    "femenino", "femenina", "oficial", "confirmado", "urgente", "dt", "var", "copa", "liga", "torneo", "campeón", "campeon", "técnico",
    # sustantivos comunes que abren frase ("Victoria ante…", "Derrota en…")
    "victoria", "derrota", "empate", "triunfo", "goleada", "clasico", "clásico", "histórico", "historico",
    "gran", "nuevo", "nueva", "otra", "otro", "doble", "triple", "primer", "primera", "segunda", "tercera",
    "todo", "toda", "todos", "todas", "cada", "ante", "contra", "desde", "hasta", "según", "luego", "pero",
    "mientras", "cuando", "como", "entre", "sobre", "durante", "después", "antes", "ahora", "también",
}
# Verbos conjugados que abren frase ("Superó el récord…"): terminaciones inequívocas de verbo.
_VERB_END = ("ó", "ió", "aron", "ieron", "ará", "erá", "irá", "ando", "iendo")
# Sustantivos comunes por su terminación ("Definición", "Clasificación", "Actualidad"): abren frase con mayúscula.
_COMMON_NOUN_END = ("ción", "sión", "miento", "idad", "ancia", "encia")
_SENT_START_RE = re.compile(r"(?:^|[.!?¡¿:\n]\s*|[\"“«(]\s*)$")
_CAP_RE = re.compile(r"(?<![\w@#])([A-ZÁÉÍÓÚÑÜ][\wáéíóúñü'’-]+)")


def unknown_proper_nouns(visible: list[str], data: dict[str, Any], extra_allowed: list[str] | None = None) -> list[str]:
    corpus = _fold(json.dumps(data, ensure_ascii=False, default=str))
    allowed = COMMON_CAPS | {_fold(a) for a in (extra_allowed or [])}
    unknown: list[str] = []
    for text in visible:
        for m in _CAP_RE.finditer(text):
            word = m.group(1).strip("'’-")
            f = _fold(word)
            # palabra con mayúscula solo por abrir frase y que es un verbo conjugado: no es un nombre propio
            if word.lower().endswith(_VERB_END + _COMMON_NOUN_END) and _SENT_START_RE.search(text[: m.start(1)]):
                continue
            if len(f) < 3 or f in allowed or f in corpus:
                continue
            # tolera plurales/terminaciones: "Paraguayos" vs "paraguayo"
            if len(f) > 5 and f[:-2] in corpus:
                continue
            if word not in unknown:
                unknown.append(word)
    return unknown
