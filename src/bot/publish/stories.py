"""Historias verticales de Instagram (1080x1920) para lo que ya se publicó en el feed.

APAGADAS por defecto: se prenden con la variable HISTORIAS_IG=true o `historias.activa: true` en settings.yaml.
Después de publicar un post (ya aprobado), se arma una historia con su portada, la etiqueta del tipo de pieza y la
invitación a ver el post, y se publica en Instagram (y en la Página de Facebook si `tambien_facebook: true`).
Las historias suman alcance sin gastar el cupo de posts y llevan a la gente al perfil.

Reglas: solo pilares de `pilares`, tope `max_por_dia`, solo posts de las últimas `max_horas`. Una historia que
falla nunca frena los posts. Con DRY_RUN se manda la vista previa a Telegram y no se publica nada.
Idempotencia: antes de publicar se guarda PUBLISHING; si la corrida se corta ahí, no se reintenta (mejor perder una
historia que duplicarla).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx

from ..clock import iso, parse_iso
from ..media.base import safe_public_id
from ..state.models import Job, JobState

if TYPE_CHECKING:
    from ..context import Context

log = logging.getLogger(__name__)

LABELS = {"NOTICIA": "Último momento", "POST_PARTIDO": "Resultado final", "PREVIA": "Hoy se juega",
          "AGENDA": "Agenda del día", "JORNADA": "Resultados", "LEGIONARIOS": "Legionarios"}
CTAS = ["Mirá el post completo en el perfil", "Deslizá el carrusel en el perfil", "Todo el detalle en el perfil"]


def cfg(ctx: Context) -> dict[str, Any]:
    return dict(ctx.settings.section("historias") or {})


def enabled(ctx: Context) -> bool:
    env = str(ctx.settings.env.get("HISTORIAS_IG", "") or "").strip().lower()
    if env:
        return env in {"true", "1", "si", "sí", "on"}
    return bool(cfg(ctx).get("activa", False))


def label(job: Job) -> str:
    if job.pillar == "HISTORIA_DATO":
        return "Dato curioso" if (job.data or {}).get("formato") == "dato" else "Historia"
    return LABELS.get(job.pillar, "Nuevo post")


def _cover(ctx: Context, job: Job) -> Path | None:
    """Portada del post: el JPEG local si sigue en disco; si no, la copia pública ya subida."""
    if job.local_files and Path(job.local_files[0]).exists():
        return Path(job.local_files[0])
    if not job.media_urls:
        return None
    out = Path(ctx.artifacts_dir or "out/artifacts") / "stories"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{''.join(c if c.isalnum() else '_' for c in job.dedupe_key)}_cover.jpg"
    try:
        r = httpx.get(job.media_urls[0], timeout=30, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("historia %s: no se pudo bajar la portada (%s)", job.dedupe_key, type(exc).__name__)
        return None
    path.write_bytes(r.content)
    return path


def _today_count(ctx: Context) -> int:
    today = ctx.today_py
    n = 0
    for j in ctx.state.jobs.values():
        at = parse_iso(j.story_at)
        if j.story_status == "DONE" and at is not None and ctx.clock.to_local(at).date().isoformat() == today:
            n += 1
    return n


def candidates(ctx: Context) -> list[Job]:
    c = cfg(ctx)
    pillars = {str(p) for p in c.get("pilares", ["NOTICIA", "POST_PARTIDO", "PREVIA", "HISTORIA_DATO"]) or []}
    horizon = ctx.now - timedelta(hours=float(c.get("max_horas", 6)))
    out = []
    for job in ctx.state.jobs.values():
        if job.state != JobState.DONE or job.story_status or job.pillar not in pillars:
            continue
        upd = parse_iso(job.updated_at)
        if upd is not None and upd < horizon:
            job.story_status = "SKIPPED"   # post viejo: la historia ya no suma
            continue
        out.append(job)
    return sorted(out, key=lambda j: j.updated_at)


def publish_pending(ctx: Context) -> int:
    """Publica (o previsualiza en DRY_RUN) las historias de los posts recién publicados. Devuelve cuántas."""
    if not enabled(ctx) or ctx.renderer is None:
        return 0
    c = cfg(ctx)
    done = 0
    for job in candidates(ctx):
        dry = ctx.settings.dry_run
        if not dry and job.ig_status != "DONE":
            job.story_status = "SKIPPED"   # no salió en Instagram (p. ej. PUBLISH_TARGETS=fb)
            continue
        if not dry and _today_count(ctx) >= int(c.get("max_por_dia", 6)):
            log.info("historias: tope diario alcanzado")
            break
        try:
            done += _one(ctx, job, dry)
        except Exception as exc:  # noqa: BLE001 - una historia nunca frena el run
            log.warning("historia de %s falló: %s", job.dedupe_key, str(exc)[:200])
            if job.story_status != "PUBLISHING":
                job.story_status = "FAILED"
    return done


def _one(ctx: Context, job: Job, dry: bool) -> int:
    cover = _cover(ctx, job)
    if cover is None:
        job.story_status = "FAILED"
        return 0
    assert ctx.renderer is not None
    import hashlib

    cta = CTAS[int(hashlib.sha1(job.dedupe_key.encode()).hexdigest(), 16) % len(CTAS)]
    story = ctx.renderer.render_story(job.dedupe_key, cover, label(job), cta)
    if dry:
        ctx.notifier.send_preview([str(story)], f"Vista previa · HISTORIA de Instagram (1080x1920) · {job.title}",
                                  "(Las historias no llevan texto: se publican después del post.)")
        job.story_status = "DRY"
        return 1
    assert ctx.media is not None and ctx.ig is not None
    folder = str(ctx.settings.get("media", "folder", "football-bot")) + "/stories"
    url = ctx.media.upload(story, safe_public_id(job.dedupe_key, 0, folder))
    ctx.media.verify(url)
    container = ctx.ig.create_story(url)
    st = ctx.ig.wait_ready(container)
    if st not in ("FINISHED", "PUBLISHED"):
        job.story_status = "FAILED"
        log.warning("historia de %s: contenedor %s", job.dedupe_key, st)
        return 0
    job.story_status = "PUBLISHING"
    try:
        ctx.store.checkpoint(ctx.state, f"{job.dedupe_key} historia")
    except Exception:  # noqa: BLE001 - sin checkpoint no se publica (podría duplicarse)
        job.story_status = "FAILED"
        return 0
    job.story_ig_id = ctx.ig.publish(container)
    job.story_status = "DONE"
    job.story_at = iso(ctx.now)
    if cfg(ctx).get("tambien_facebook", False) and ctx.fb is not None and job.fb_status == "DONE":
        try:
            ctx.fb.publish_story(url)
        except Exception as exc:  # noqa: BLE001 - la de Facebook es un extra
            log.info("historia de Facebook de %s: %s", job.dedupe_key, str(exc)[:200])
    log.info("historia publicada: %s", job.dedupe_key)
    return 1
