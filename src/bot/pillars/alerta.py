"""Pieza «ALERTA DE MERCADO»: cifra enorme arriba, protagonista al centro y rótulo de rumor o confirmado.

Todo sale de lo que pasa el editor (pedido con `formato: alerta`); nada se inventa. Un rumor exige dos fuentes y va
siempre rotulado «sin confirmar»; lo confirmado necesita una fuente."""

from __future__ import annotations

import re
from typing import Any

MONEY_RE = re.compile(
    r"(?:(?:US\$|U\$S|USD|\$)\s?(?P<a>\d[\d.,]*)\s?(?P<ua>millones|millón|mill\.?|M|mil|k)?\b"
    r"|(?P<b>\d[\d.,]*)\s?(?P<ub>millones|millón|mill\.?|M|mil)\b\s*(?:de\s+)?(?:d[oó]lares|euros|USD|US\$|€)?"
    r"|(?P<c>\d[\d.,]*)\s?(?:\$|USD|€))", re.I)
RUMOR_WORDS = ("confirm", "oficial")


def _num(raw: str) -> float | None:
    s = raw.strip(".,")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s) or re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
        return float(re.sub(r"[.,]", "", s))   # 7.500.000
    try:
        return float(s.replace(",", "."))      # 7,5
    except ValueError:
        return None


def big_figure(*texts: str) -> str:
    """'oferta de 7.500.000$' / 'US$ 7,5 millones' / '7.5M' → '$7.5M'. "" si no hay monto."""
    for text in texts:
        for m in MONEY_RE.finditer(text or ""):
            raw = m.group("a") or m.group("b") or m.group("c") or ""
            unit = (m.group("ua") or m.group("ub") or "").lower()
            val = _num(raw)
            if val is None:
                continue
            if unit.startswith(("mill", "m")) and unit != "mil":
                val *= 1_000_000
            elif unit in ("mil", "k"):
                val *= 1_000
            if val >= 1_000_000:
                m_val = val / 1_000_000
                num = f"{m_val:.1f}".rstrip("0").rstrip(".") if m_val < 100 else f"{m_val:.0f}"
                return f"${num}M"
            if val >= 1_000:
                return f"${val / 1000:.0f}K"
    return ""


KEY_WORDS = ("interesado", "interesada", "interés", "oferta", "rechazó", "rechazo", "fichaje", "cerró", "acuerdo", "llega",
             "llegaría", "sale", "salida", "renovó", "renueva", "firmó", "firma", "préstamo", "pase", "transferencia", "millones")


def key_word(title: str, given: str = "") -> str:
    """Palabra clave del titular que va resaltada en color (la que pasa el editor o la primera de la lista)."""
    words = (title or "").split()
    low = [w.strip(".,:;¡!¿?«»\"").lower() for w in words]
    if given and given.lower() in low:
        return given.lower()
    for k in KEY_WORDS:
        if k in low:
            return k
    return ""


_NAME = re.compile(r"(?:[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’-]+\s+){1,2}[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’-]+")
_NOT_PERSON = re.compile(r"\b(grupo|club|city|united|fc|liga|copa|apf|conmebol|fifa|cerro|olimpia|libertad|nacional|guaran[ií]|"
                         r"sol|luque[ñn]o|sportivo|general|estudiantes|boca|river|real|atl[eé]tico|deportivo|selecci[oó]n)\b", re.I)


def find_person(*texts: str) -> str:
    """Primer nombre de persona (2-3 palabras con mayúscula, que no sea un club ni una liga) que aparece en el texto."""
    for text in texts:
        for m in _NAME.finditer(text or ""):
            if not _NOT_PERSON.search(m.group(0)):
                return m.group(0)
    return ""


def split_sources(raw: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\s+y\s+|\s+e\s+|\s*/\s*|\s\+\s)\s*", raw or "")
    return list(dict.fromkeys(p.strip(" .") for p in parts if p.strip(" .")))


def build(req: dict[str, str], tema: str, facts: list[str], protagonist: str) -> dict[str, Any]:
    """Datos de la alerta o ValueError con lo que falta (el mensaje se le muestra al editor)."""
    estado = "confirmado" if str(req.get("estado", "")).lower().startswith(RUMOR_WORDS) else "rumor"
    fuentes = split_sources(req.get("fuente", ""))
    if estado == "rumor" and len(fuentes) < 2:
        raise ValueError("Un rumor necesita 2 fuentes distintas (por ejemplo «fuente: ABC Color, Última Hora») y va "
                         "rotulado «sin confirmar». Si ya es oficial, agregá «estado: confirmado» con la fuente.")
    if estado == "confirmado" and not fuentes:
        raise ValueError("Falta la fuente de lo confirmado (por ejemplo «fuente: comunicado oficial de Olimpia»).")
    cifra = str(req.get("cifra", "")).strip()[:8] or big_figure(tema, *facts)
    return {"estado": estado, "cifra": cifra, "fuentes": fuentes, "protagonista": protagonist,
            "clave": key_word(tema, str(req.get("clave", "")).strip())}
