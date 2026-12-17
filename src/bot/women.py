"""Fútbol femenino: las fuentes lo marcan con sufijo «W» en el equipo («Tottenham W») o «Women»/«WSL» en la liga.

Regla del editor: el masculino va primero (el femenino entra solo si sobran lugares) y, cuando una pieza es femenina,
se dice explícitamente: «Tottenham Femenino» en vez de «Tottenham W», y «Femenino · …» en la competición."""

from __future__ import annotations

import re
from typing import Any

TEAM_SUFFIX_RE = re.compile(r"\s+(?:W|Women|Women's|Ladies|Fem(?:enino|\.)?|Feminino|Femminile)\s*$", re.I)
LEAGUE_RE = re.compile(r"\b(women|womens|women's|femenin\w*|feminin\w*|ladies|wsl|nwsl|liga\s*f)\b", re.I)
TAG = "Femenino"
WOMEN_PENALTY = 25   # los partidos femeninos puntúan menos que cualquier pieza masculina equivalente


def is_women_team(name: str) -> bool:
    return bool(TEAM_SUFFIX_RE.search(name or ""))


def team_label(name: str) -> str:
    """«Tottenham W» → «Tottenham Femenino»; los demás nombres quedan igual."""
    if not is_women_team(name):
        return name
    return f"{TEAM_SUFFIX_RE.sub('', name).strip()} {TAG}"


def is_women(league_name: str, home: str, away: str) -> bool:
    return bool(LEAGUE_RE.search(league_name or "")) or is_women_team(home) or is_women_team(away)


def apply_women(data: dict[str, Any]) -> dict[str, Any]:
    """Marca data['women'] y deja a la vista que es femenino (equipos y competición). Idempotente."""
    lg = data.get("league") or {}
    home, away = data.get("home") or {}, data.get("away") or {}
    women = is_women(str(lg.get("name", "")), str(home.get("name", "")), str(away.get("name", "")))
    data["women"] = women
    if not women:
        return data
    for side in (home, away):
        side["name"] = team_label(str(side.get("name", "")))
    name = str(lg.get("name", ""))
    if lg and not name.lower().startswith(TAG.lower()):
        lg["name"] = f"{TAG} · {name}" if name else TAG
    return data


NEWS_RE = re.compile(r"\b(wsl|nwsl|women'?s|womens|lionesses|matildas|femenin\w*|feminin\w*|liga\s*f|"
                     r"fútbol\s+femenino|futbol\s+femenino|seleção\s+feminina)\b", re.I)


def is_women_news(title: str, summary: str = "", texto: str = "") -> bool:
    """Noticia de fútbol femenino: la señal está en el titular o el resumen (el texto largo solo suma si repite señal)."""
    head = f"{title} {summary}"
    return bool(NEWS_RE.search(head)) or len(NEWS_RE.findall(texto or "")) >= 3


def mentions_women(text: str) -> bool:
    return bool(re.search(r"femenin|\bellas\b|\bmujeres\b|\bwsl\b", text or "", re.I))


def title_prefix(data: dict[str, Any]) -> str:
    return f"{TAG}: " if data.get("women") else ""
