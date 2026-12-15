"""Fixture de un club o de la liga: carrusel con el diseño de la «Agenda de partidos» (escudos, filas de 4 partidos).

Los partidos salen SOLO de lo que cargó el editor: líneas «Fecha 1: Cerro Porteño vs Libertad (dom 25/01 16:00)» o la
lectura con certeza de sus capturas (Gemini visión). Lo que no se lee con certeza no se inventa: se pregunta."""

from __future__ import annotations

import re
from typing import Any

FIXTURE_RE = re.compile(r"\b(fixture|calendario|programaci[oó]n|cronograma)\b", re.I)
LINE_RE = re.compile(
    r"^\s*(?:(?:fecha|jornada|f|j)\s*\.?\s*(?P<n>\d{1,2})\s*[:\-–.)]?\s*)?(?P<a>[^()|]+?)\s+(?:vs\.?|v\.?|x|contra|[-–])\s+"
    r"(?P<b>[^()|]+?)\s*(?:\((?P<extra>[^)]*)\)|[·,]\s*(?P<extra2>.+))?\s*$", re.I)
TIME_RE = re.compile(r"\b(\d{1,2})\s*[:hH]\s*(\d{2})\b")
DATE_RE = re.compile(r"\b(?:(lun|mar|mi[eé]|jue|vie|s[aá]b|dom)\w*\.?\s*)?(\d{1,2})\s*/\s*(\d{1,2})(?:\s*/\s*\d{2,4})?", re.I)
DAYS = {"lun": "lun", "mar": "mar", "mie": "mié", "mié": "mié", "jue": "jue", "vie": "vie", "sab": "sáb", "sáb": "sáb", "dom": "dom"}
TOURNEY_RE = re.compile(r"\b(apertura|clausura|intermedio|copa paraguay|libertadores|sudamericana)\s*(\d{4})?", re.I)


def is_fixture_topic(text: str) -> bool:
    return bool(FIXTURE_RE.search(text or ""))


def _when(extra: str) -> tuple[str, str]:
    """('dom 25/01', '16:00') desde el texto entre paréntesis; '' si falta."""
    hora = ""
    t = TIME_RE.search(extra or "")
    if t:
        hora = f"{int(t.group(1)):02d}:{t.group(2)}"
    d = DATE_RE.search(extra or "")
    fecha = ""
    if d:
        dia = DAYS.get((d.group(1) or "").lower()[:3], "")
        fecha = f"{dia} {int(d.group(2)):02d}/{int(d.group(3)):02d}".strip()
    return fecha, hora


def parse_lines(facts: list[str]) -> list[dict[str, Any]]:
    """Cada dato «Fecha N: A vs B (dom 25/01 16:00)» → partido. Las líneas que no son un partido se ignoran."""
    out: list[dict[str, Any]] = []
    for line in facts:
        m = LINE_RE.match(line.strip())
        if not m:
            continue
        a, b = m.group("a").strip(" .:"), m.group("b").strip(" .:")
        if not a or not b or len(a) > 40 or len(b) > 40:
            continue
        fecha, hora = _when(m.group("extra") or m.group("extra2") or "")
        out.append({"n": int(m.group("n") or 0), "home": a, "away": b, "fecha": fecha, "hora": hora})
    return out


def fixtures_data(rows: list[dict[str, Any]], league: str) -> list[dict[str, Any]]:
    """Formato de la agenda: {home:{name,logo}, away:{name,logo}, hora_py, league:{name}}; los escudos los completa
    Visuals.fill_logos (cargados a mano > TheSportsDB > Wikimedia)."""
    out = []
    for r in rows:
        label = " · ".join(x for x in (f"Fecha {r['n']}" if r.get("n") else "", r.get("fecha") or "") if x) or league
        out.append({"home": {"name": r["home"], "logo": ""}, "away": {"name": r["away"], "logo": ""},
                    "hora_py": r.get("hora") or "VS", "league": {"name": label}})
    return out


def tournament(*texts: str) -> str:
    for t in texts:
        m = TOURNEY_RE.search(t or "")
        if m:
            return " ".join(w for w in (m.group(1).capitalize(), m.group(2) or "") if w)
    return "Fixture"


def line_of(r: dict[str, Any]) -> str:
    extra = " ".join(x for x in (r.get("fecha"), r.get("hora")) if x)
    return (f"Fecha {r['n']}: " if r.get("n") else "") + f"{r['home']} vs {r['away']}" + (f" ({extra})" if extra else "")
