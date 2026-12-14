"""Fotos propias o con permiso del editor (assets/fotos/ del repo y fotos/ de la rama bot-state).

Cada carpeta lleva el nombre de un EQUIPO ("olimpia") o de una PERSONA ("gustavo-gomez"); dentro, JPG/PNG con su
<foto>.txt de crédito. Acá se decide cuál usar en cada pieza:
- por pertinencia: primero la carpeta del tema, después la de cada protagonista (nombre exacto) y al final las del equipo;
- por rotación: dentro de cada nivel va primero la foto que hace más tiempo que no se usa (las nunca usadas, de la más
  nueva a la más vieja), así no se repiten siempre las mismas.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

IMG_EXT = (".jpg", ".jpeg", ".png")
NO_CREDIT = "Cancha Sur (archivo propio)"


def slug(name: str) -> str:
    """'Gustavo Gómez' -> 'gustavo-gomez' (la misma regla para carpetas de equipos y de jugadores)."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return "-".join(re.sub(r"[^a-z0-9 ]", " ", text).split())


@dataclass(frozen=True)
class OwnPhoto:
    path: Path
    folder: str

    @property
    def key(self) -> str:
        return f"propia:{self.folder}/{self.path.name}"

    @property
    def credit(self) -> str:
        f = self.path.with_suffix(".txt")
        raw = f.read_text(encoding="utf-8").strip() if f.exists() else ""
        return re.sub(r"^fotos?:\s*", "", raw, flags=re.I)


def photos_in(roots: list[Path], folder: str) -> list[OwnPhoto]:
    out: list[OwnPhoto] = []
    for r in roots:
        d = r / folder
        if folder and d.is_dir():
            out += [OwnPhoto(f, d.name) for f in d.iterdir() if f.suffix.lower() in IMG_EXT]
    return out


def rank(cands: list[OwnPhoto], used: dict[str, str]) -> list[OwnPhoto]:
    """Las que hace más tiempo que no se usan primero; entre iguales, la más nueva."""
    newest_first = sorted(cands, key=lambda p: p.path.name, reverse=True)
    return sorted(newest_first, key=lambda p: used.get(p.key, ""))


def choose(roots: list[Path], tiers: list[list[str]], used: dict[str, str], n: int,
           exclude: set[str] | None = None) -> list[OwnPhoto]:
    """Hasta `n` fotos distintas, nivel por nivel (tiers = listas de carpetas de más a menos pertinente)."""
    out: list[OwnPhoto] = []
    taken = set(exclude or ())
    for folders in tiers:
        cands: list[OwnPhoto] = []
        for f in dict.fromkeys(folders):
            cands += photos_in(roots, f)
        for p in rank(cands, used):
            if p.key in taken:
                continue
            out.append(p)
            taken.add(p.key)
            if len(out) >= n:
                return out
    return out


def has_folder(roots: list[Path], folder: str) -> bool:
    return bool(photos_in(roots, folder))


def inventory(roots: list[Path]) -> dict[str, int]:
    """carpeta -> cantidad de fotos."""
    names: set[str] = set()
    for r in roots:
        if r.is_dir():
            names |= {d.name for d in r.iterdir() if d.is_dir()}
    counts = {n: len(photos_in(roots, n)) for n in sorted(names)}
    return {n: c for n, c in counts.items() if c}
