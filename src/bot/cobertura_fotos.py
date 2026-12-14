"""`python -m bot fotos-cobertura`: de las piezas recientes, cuántas habrían ganado foto legal con las fuentes
actuales (Wikidata/Commons + Openverse). Solo lee el estado y consulta fuentes abiertas; no publica nada."""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Any

from .context import Context
from .media.photos import PhotoFinder, Visuals, fold


def medir(ctx: Context, limite: int = 40) -> list[str]:
    jobs = sorted(ctx.state.jobs.values(), key=lambda j: j.created_at, reverse=True)[:limite]
    root = ctx.store.root
    finder = PhotoFinder(root / "cache" / "photos.json", Path(root / "cache" / "tmp-medicion"))
    visuals = Visuals(finder, None)
    antes: Counter[str] = Counter()
    ahora: Counter[str] = Counter()
    detalle: list[str] = []
    for job in jobs:
        data: dict[str, Any] = dict(job.data or {})
        had = str(job.visual_source or "bosquejo")
        antes[had] += 1
        people, teams = visuals.subjects(str(getattr(job.pillar, "value", job.pillar)), data)
        gana = had != "bosquejo"
        via = had
        if not gana:
            for name in people:
                if finder.find(name):
                    gana, via = True, "persona"
                    break
        if not gana:
            for t in teams:
                if any(not p.tags or fold(t).split()[0] in p.tags for p in finder.search_backgrounds(t)[:5]):
                    gana, via = True, "club/fondo"
                    break
        ahora[via if gana else "bosquejo"] += 1
        if had == "bosquejo":
            detalle.append(f"{'FOTO' if gana else 'sin '} {via:10} {str(getattr(job.pillar, "value", job.pillar)):13} {job.title[:60]}")
    sin_antes = antes["bosquejo"]
    sin_ahora = ahora["bosquejo"]
    out = [f"Cobertura de fotos en las últimas {len(jobs)} piezas",
           f"Sin foto (bosquejo) antes: {sin_antes} · ahora: {sin_ahora} · ganan foto: {sin_antes - sin_ahora}",
           f"Fuente antes: {dict(antes)}", f"Fuente ahora: {dict(ahora)}", "", *detalle]
    return out


def run(ctx: Context) -> list[str]:
    logging.getLogger("bot.media.photos").setLevel(logging.INFO)
    return medir(ctx)
