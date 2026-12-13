"""Datos verificables de un partido terminado para la pieza de resultado.

- plan: qué slides lleva la pieza. Solo entra un slide si tiene datos reales: nunca "estadísticas no disponibles".
  marcador (siempre) · goles (si hay goles con autor, o rojas) · stats (si la fuente trajo estadísticas) ·
  tabla (si hay posiciones o próximo partido).
- paraguayos: participación de los legionarios del partido (goles, asistencias, tarjetas) tomada de los eventos
  del proveedor. Solo se cuenta un jugador si su club de config/legionarios.yaml es uno de los dos del partido.
"""

from __future__ import annotations

import unicodedata
from typing import Any

SLIDES_ORDEN = ("marcador", "goles", "stats", "tabla")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text).lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c) and (c.isalnum() or c == " ")).split())


def plan(data: dict[str, Any]) -> list[str]:
    out = ["marcador"]
    g = data.get("goals") or {}
    total = sum(int(v or 0) for v in (g.get("home"), g.get("away")) if str(v or 0).isdigit())
    events = data.get("events") or []
    goal_events = [e for e in events if e.get("type") != "red"]
    if (total and len(goal_events) >= 1) or any(e.get("type") == "red" for e in events):
        out.append("goles")
    if data.get("stats"):
        out.append("stats")
    if data.get("standings") or data.get("next"):
        out.append("tabla")
    return out


def _same_team(a: str, b: str) -> bool:
    fa, fb = _fold(a), _fold(b)
    return bool(fa and fb) and (fa in fb or fb in fa)


def _is_player(event_name: str, player: dict[str, Any]) -> bool:
    ev = _fold(event_name)
    if not ev:
        return False
    full = _fold(player.get("name", ""))
    if ev == full:
        return True
    # "D. Gómez" / "Gómez": apellido + inicial del nombre si viene
    last = full.split()[-1] if full else ""
    ev_parts = ev.split()
    if not last or ev_parts[-1] != last:
        return False
    if len(ev_parts) == 1:
        return True
    first = ev_parts[0]
    return full.startswith(first) or (len(first) == 1 and full[:1] == first)


def paraguayos(data: dict[str, Any], players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    home, away = str((data.get("home") or {}).get("name", "")), str((data.get("away") or {}).get("name", ""))
    out: list[dict[str, Any]] = []
    for p in players:
        team = str(p.get("team", ""))
        side = "home" if _same_team(team, home) else "away" if _same_team(team, away) else ""
        if not side:
            continue
        row: dict[str, Any] = {"name": str(p.get("name", "")), "team": home if side == "home" else away,
               "goals": 0, "assists": 0, "yellow": 0, "red": 0}
        for e in data.get("events") or []:
            if e.get("team") != side:
                continue
            if e.get("type") in ("goal", "penalty") and _is_player(str(e.get("player", "")), p):
                row["goals"] += 1
            if e.get("type") == "red" and _is_player(str(e.get("player", "")), p):
                row["red"] += 1
            if e.get("assist") and _is_player(str(e["assist"]), p):
                row["assists"] += 1
        for c in data.get("yellows") or []:
            if c.get("team") == side and _is_player(str(c.get("player", "")), p):
                row["yellow"] += 1
        if row["goals"] or row["assists"] or row["yellow"] or row["red"]:
            row["resumen"] = resumen(row)
            out.append(row)
    return out


def resumen(row: dict[str, Any]) -> str:
    parts = []
    for key, one, many in (("goals", "gol", "goles"), ("assists", "asistencia", "asistencias")):
        n = int(row.get(key, 0))
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    if row.get("red"):
        parts.append("expulsado")
    elif row.get("yellow"):
        parts.append("amonestado")
    return ", ".join(parts)
