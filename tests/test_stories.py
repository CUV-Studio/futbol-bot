"""Historias verticales: apagadas por defecto; después del post, una historia por pieza y sin duplicar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import respx

from bot.context import Context
from bot.publish import stories
from bot.publish.jobs import JobRunner, new_job
from bot.state.models import JobState

from .test_jobs import PIECE, G, cand, mock_happy, wire


class StoryRenderer:
    def __init__(self, base: Any, tmp: Path) -> None:
        self.base, self.tmp, self.stories = base, tmp, 0

    def render(self, *a: Any) -> list[Path]:
        return self.base.render(*a)  # type: ignore[no-any-return]

    def render_story(self, key: str, cover: Path, label: str, cta: str = "") -> Path:
        self.stories += 1
        p = self.tmp / f"story_{self.stories}.jpg"
        p.write_bytes(b"jpg")
        return p

    def close(self) -> None: ...


def _publish(ctx: Context, tmp: Path, pillar: str = "NOTICIA") -> Any:
    wire(ctx, tmp, 2)
    ctx.renderer = StoryRenderer(ctx.renderer, tmp)  # type: ignore[assignment]
    routes = mock_happy(respx.mock)
    c = cand(ctx, pillar=pillar, n=2)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.DONE
    return routes, job


@respx.mock
def test_apagadas_por_defecto(ctx: Context, tmp_path: Path) -> None:
    routes, job = _publish(ctx, tmp_path)
    assert stories.publish_pending(ctx) == 0 and job.story_status == ""


@respx.mock
def test_historia_despues_del_post_una_sola_vez(ctx: Context, tmp_path: Path) -> None:
    ctx.settings.env["HISTORIAS_IG"] = "true"
    routes, job = _publish(ctx, tmp_path)
    posts_before = routes["publish"].call_count
    assert stories.publish_pending(ctx) == 1
    story_calls = [c for c in routes["media"].calls if b"media_type=STORIES" in c.request.content]
    assert len(story_calls) == 1 and b"caption" not in story_calls[0].request.content
    assert routes["publish"].call_count == posts_before + 1
    assert job.story_status == "DONE" and job.story_ig_id == "M1"
    assert stories.publish_pending(ctx) == 0          # no se duplica
    assert routes["publish"].call_count == posts_before + 1


@respx.mock
def test_tope_diario_pilares_y_corte_a_mitad(ctx: Context, tmp_path: Path) -> None:
    ctx.settings.env["HISTORIAS_IG"] = "true"
    routes, job = _publish(ctx, tmp_path, pillar="AGENDA")   # AGENDA no está en la lista por defecto
    assert stories.publish_pending(ctx) == 0 and job.story_status == ""
    job.pillar = "NOTICIA"
    job.story_status = "PUBLISHING"                          # corrida cortada justo al publicar: no se reintenta
    assert stories.publish_pending(ctx) == 0
    job.story_status = ""
    ctx.settings.raw.setdefault("historias", {})["max_por_dia"] = 0
    assert stories.publish_pending(ctx) == 0 and job.story_status == ""


@respx.mock
def test_dry_run_solo_vista_previa(ctx: Context, tmp_path: Path) -> None:
    ctx.settings.env["HISTORIAS_IG"] = "true"
    routes, job = _publish(ctx, tmp_path)
    ctx.settings.dry_run = True
    sent: list[str] = []
    ctx.notifier.send_preview = lambda files, header, caption, **kw: sent.append(header)  # type: ignore[method-assign]
    before = routes["publish"].call_count
    assert stories.publish_pending(ctx) == 1 and job.story_status == "DRY"
    assert routes["publish"].call_count == before and "HISTORIA de Instagram" in sent[0]


@respx.mock
def test_historia_de_facebook_opcional(ctx: Context, tmp_path: Path) -> None:
    ctx.settings.env["HISTORIAS_IG"] = "true"
    ctx.settings.raw.setdefault("historias", {})["tambien_facebook"] = True
    routes, job = _publish(ctx, tmp_path)
    fb = respx.post(f"{G}/555/photo_stories").respond(json={"success": True, "post_id": "555_7"})
    assert stories.publish_pending(ctx) == 1 and fb.call_count == 1
