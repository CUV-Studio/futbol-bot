"""Idempotencia de la máquina de estados: nunca hay doble publicación."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from bot.context import Context
from bot.media.cloudinary_host import LocalMediaHost
from bot.pillars.base import Candidate
from bot.publish.facebook import FacebookPublisher
from bot.publish.graph import GraphClient
from bot.publish.instagram import InstagramPublisher
from bot.publish.jobs import JobRunner, PublishBlocked, new_job
from bot.state.models import JobState

G = "https://graph.facebook.com/v24.0"


class FakeRenderer:
    def __init__(self, tmp: Path, n: int) -> None:
        self.tmp, self.n, self.calls = tmp, n, 0

    def render(self, key: str, pillar: str, piece: dict[str, Any], data: dict[str, Any]) -> list[Path]:
        self.calls += 1
        out = []
        for i in range(self.n):
            p = self.tmp / f"{key.replace(':', '_')}_{i}.jpg"
            p.write_bytes(b"jpg")
            out.append(p)
        return out

    def close(self) -> None: ...


def wire(ctx: Context, tmp: Path, n_slides: int) -> None:
    g = GraphClient("tok_secret_123", "v24.0", sleep=lambda s: None)
    ctx.ig = InstagramPublisher(g, "17841", sleep=lambda s: None, first_wait=0, poll=0, max_wait=1)
    ctx.fb = FacebookPublisher(g, "555")
    ctx.media = LocalMediaHost()
    ctx.renderer = FakeRenderer(tmp, n_slides)  # type: ignore[assignment]


def cand(ctx: Context, pillar: str = "POST_PARTIDO", n: int = 4) -> Candidate:
    return Candidate(dedupe_key="POST:1", pillar=pillar, priority_score=100, high=True,  # type: ignore[arg-type]
                     expires_at=ctx.now + timedelta(hours=3), title="A 2-1 B", template="post_partido",
                     data={"x": 1}, n_slides=n)


PIECE = {"slides": [], "caption": "Final", "hashtags": ["a", "b", "c", "d", "e"], "datos_usados": []}


def mock_happy(router: respx.Router, collab_fails: bool = False) -> dict[str, respx.Route]:
    routes: dict[str, respx.Route] = {}
    routes["limit"] = router.get(f"{G}/17841/content_publishing_limit").respond(
        json={"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]})

    def media(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        if form.get("is_carousel_item") == "true":
            media.child += 1  # type: ignore[attr-defined]
            return httpx.Response(200, json={"id": f"child{media.child}"})  # type: ignore[attr-defined]
        if "collaborators" in form and collab_fails:
            return httpx.Response(400, json={"error": {"code": 100, "message": "Invalid collaborators user"}})
        media.parents.append(form)  # type: ignore[attr-defined]
        return httpx.Response(200, json={"id": "parent1"})
    media.child = 0  # type: ignore[attr-defined]
    media.parents = []  # type: ignore[attr-defined]
    routes["media"] = router.post(f"{G}/17841/media").mock(side_effect=media)
    routes["status"] = router.get(f"{G}/parent1").respond(json={"status_code": "FINISHED", "permalink": "https://ig/p/1"})
    routes["publish"] = router.post(f"{G}/17841/media_publish").respond(json={"id": "M1"})
    routes["permalink"] = router.get(f"{G}/M1").respond(json={"permalink": "https://ig/p/1"})
    routes["recent"] = router.get(f"{G}/17841/media").respond(json={"data": []})
    routes["fbposts"] = router.get(f"{G}/555/posts").respond(json={"data": []})
    routes["page"] = router.get(f"{G}/555").respond(json={"access_token": "page_tok"})
    routes["fbphotos"] = router.post(f"{G}/555/photos").respond(json={"id": "ph1"})
    routes["fbfeed"] = router.post(f"{G}/555/feed").respond(json={"id": "555_99"})
    routes["_media_fn"] = routes["media"]
    routes["_parents"] = media.parents  # type: ignore[assignment,attr-defined]
    return routes


@respx.mock
def test_carrusel_completo_ig_y_fb(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 4)
    r = mock_happy(respx.mock)
    c = cand(ctx)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.DONE
    assert job.ig_media_id == "M1" and job.fb_post_id == "555_99"
    assert r["publish"].call_count == 1
    assert json.loads(r["_parents"][0]["collaborators"].replace("%22", '"').replace("%5B", "[").replace("%5D", "]")) == ["amiga"]  # type: ignore[index]
    assert ctx.state.daily.published_count == 1
    assert "POST:1" in ctx.store.published_keys()


@respx.mock
def test_reintento_sin_collaborators(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    mock_happy(respx.mock, collab_fails=True)
    c = cand(ctx, n=1)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.DONE and job.collab_dropped
    assert any("collaborators" in t for _, t in ctx.notifier.sent)


@pytest.mark.parametrize("crash_state", ["CHILDREN_CREATED", "PARENT_CREATED", "READY"])
@respx.mock
def test_caida_en_cada_estado_no_duplica(ctx: Context, tmp_path: Path, crash_state: str) -> None:
    """Simula un run que murió en `crash_state` y otro que lo retoma."""
    wire(ctx, tmp_path, 4)
    r = mock_happy(respx.mock)
    c = cand(ctx)
    job = new_job(ctx, c, PIECE)
    job.media_urls = ["file:///a.jpg"] * 4
    job.local_files = []
    job.ig_children = ["c1", "c2", "c3", "c4"]
    job.ig_container_attempts, job.ig_attempts_date_py = 1, ctx.today_py
    if crash_state != "CHILDREN_CREATED":
        job.ig_container = "parent1"
    job.state = JobState(crash_state)
    JobRunner(ctx).advance(job, c)
    assert job.state == JobState.DONE
    assert r["publish"].call_count == 1


@respx.mock
def test_publicado_sin_registrar_se_recupera_por_ref(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    job.media_urls, job.ig_container, job.state = ["file:///a.jpg"], "parent1", JobState.READY
    r["status"].respond(json={"status_code": "PUBLISHED"})
    respx.get(f"{G}/17841/media").respond(json={"data": [
        {"id": "OTRO", "caption": "otra cosa"}, {"id": "M1", "caption": f"Final #a · ref {job.ref}"}]})
    JobRunner(ctx).advance(job, c)
    assert r["publish"].call_count == 0
    assert job.ig_media_id == "M1" and job.state == JobState.DONE


@respx.mock
def test_fb_falla_ig_no_se_reintenta(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    r["fbphotos"].respond(500, json={"error": {"code": 2, "message": "temporal", "is_transient": True}})
    c = cand(ctx, n=1)
    runner = JobRunner(ctx)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.PUBLISHED_IG and job.fb_status == "PENDING"
    r["fbphotos"].respond(json={"id": "ph1", "post_id": "555_1"})
    runner.advance(job, c)
    assert job.state == JobState.DONE and job.fb_post_id == "555_1"
    assert r["publish"].call_count == 1


@respx.mock
def test_token_invalido_bloquea(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    r["limit"].respond(400, json={"error": {"code": 190, "message": "Invalid OAuth access token"}})
    c = cand(ctx, n=1)
    with pytest.raises(PublishBlocked):
        JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert ctx.publish_blocked
    assert any(level == "CRITICAL" for level, _ in ctx.notifier.sent)
    assert all("tok_secret_123" not in t for _, t in ctx.notifier.sent)


def test_dry_run_no_publica(ctx: Context, tmp_path: Path) -> None:
    ctx.settings.dry_run = True
    ctx.renderer = FakeRenderer(tmp_path, 1)  # type: ignore[assignment]
    c = cand(ctx, n=1)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.DONE
    assert ctx.store.dry_run_keys() == {"POST:1"} and not ctx.store.published_keys()
    assert (ctx.artifacts_dir / "POST_1" / "caption_ig.txt").exists()


@respx.mock
def test_publicado_sin_registrar_se_recupera_por_caption(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    job.caption_ig = "Una caption bastante larga para reconocer el post publicado sin código ref\n\n#a #b"
    job.media_urls, job.ig_container, job.state = ["file:///a.jpg"], "parent1", JobState.READY
    r["status"].respond(json={"status_code": "PUBLISHED"})
    respx.get(f"{G}/17841/media").respond(json={"data": [
        {"id": "OTRO", "caption": "otra cosa"}, {"id": "M1", "caption": job.caption_ig}]})
    JobRunner(ctx).advance(job, c)
    assert r["publish"].call_count == 0
    assert job.ig_media_id == "M1" and job.state == JobState.DONE


@respx.mock
def test_rate_limit_no_consume_intentos_ni_descarta(ctx: Context, tmp_path: Path) -> None:
    """Un código 4 de Meta no cuenta como intento de creación: la pieza no se descarta por reintentos."""
    wire(ctx, tmp_path, 4)
    r = mock_happy(respx.mock)
    r["media"].respond(429, json={"error": {"code": 4, "message": "Application request limit reached"}})
    c = cand(ctx)
    job = new_job(ctx, c, PIECE)
    runner = JobRunner(ctx)
    for _ in range(4):   # cuatro corridas seguidas con rate limit (más que el tope de 2 intentos)
        ctx.publish_blocked = False
        ctx.state.publish_blocked_until = None
        with pytest.raises(PublishBlocked):
            runner.advance(job, c)
        assert job.state != JobState.FAILED
    assert job.ig_container_attempts == 0
    # pasa el rate limit: la misma pieza sale
    respx.reset()
    mock_happy(respx.mock)
    ctx.publish_blocked = False
    ctx.state.publish_blocked_until = None
    runner.advance(job, c)
    assert job.state == JobState.DONE


@respx.mock
def test_error_real_de_contenedor_si_cuenta_el_intento(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    mock_happy(respx.mock)
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    job.ig_container_attempts, job.ig_attempts_date_py = 2, ctx.today_py
    JobRunner(ctx).advance(job, c)
    assert job.state == JobState.FAILED


RATE = {"error": {"code": 4, "error_subcode": 2207051, "message": "Application request limit reached"}}


def _setup_publish_that_errors_but_posts(ctx: Context, tmp_path: Path) -> tuple[Any, Any, Any, JobRunner]:
    """Incidente real (18-dic): media_publish respondió 403 código 4 pero Instagram publicó igual."""
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    r["publish"].respond(403, json=RATE)
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    runner = JobRunner(ctx)
    with pytest.raises(PublishBlocked):
        runner.advance(job, c)
    assert job.state == JobState.READY and job.ig_publish_attempts == 1
    return r, c, job, runner


def _next_run(ctx: Context, minutes: float) -> None:
    ctx.clock.advance(minutes=minutes)  # type: ignore[attr-defined]
    ctx.publish_blocked = False
    ctx.state.publish_blocked_until = None


@respx.mock
def test_error_de_publish_con_post_publicado_no_duplica(ctx: Context, tmp_path: Path) -> None:
    r, c, job, runner = _setup_publish_that_errors_but_posts(ctx, tmp_path)
    # el contenedor ahora figura como ERROR y el post SÍ está en el feed
    r["status"].respond(json={"status_code": "ERROR"})
    r["recent"].respond(json={"data": [{"id": "M9", "caption": job.caption_ig, "timestamp": "x"}]})
    respx.get(f"{G}/M9").respond(json={"permalink": "https://ig/p/9"})
    _next_run(ctx, 10)
    runner.advance(job, c)
    assert job.ig_media_id == "M9" and job.state == JobState.DONE
    assert r["publish"].call_count == 1            # no se volvió a publicar
    assert r["media"].call_count == 1              # ni se creó otro contenedor
    assert ctx.state.daily.published_count == 1


@respx.mock
def test_error_de_publish_espera_antes_de_recrear_contenedor(ctx: Context, tmp_path: Path) -> None:
    r, c, job, runner = _setup_publish_that_errors_but_posts(ctx, tmp_path)
    r["status"].respond(json={"status_code": "ERROR"})
    _next_run(ctx, 2)                              # el feed puede tardar: dentro de la ventana no se recrea
    runner.advance(job, c)
    assert job.state == JobState.READY and r["media"].call_count == 1
    _next_run(ctx, 15)                             # pasó la ventana y el post no aparece: recién ahí se reintenta
    runner.advance(job, c)
    assert r["media"].call_count == 2 and job.ig_container_attempts == 2


@respx.mock
def test_no_republica_si_la_consulta_del_feed_falla(ctx: Context, tmp_path: Path) -> None:
    r, c, job, runner = _setup_publish_that_errors_but_posts(ctx, tmp_path)
    r["recent"].respond(500, json={"error": {"code": 2, "message": "boom"}})
    _next_run(ctx, 30)
    runner.advance(job, c)
    assert r["publish"].call_count == 1            # sin poder verificar, no se publica de nuevo


@respx.mock
def test_pieza_nueva_con_caption_ya_publicado_no_sale_otra_vez(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    r["recent"].respond(json={"data": [{"id": "M7", "caption": job.caption_ig, "timestamp": "x"}]})
    respx.get(f"{G}/M7").respond(json={"permalink": "https://ig/p/7"})
    JobRunner(ctx).advance(job, c)
    assert job.ig_media_id == "M7"
    assert r["publish"].call_count == 0 and r["media"].call_count == 0


@respx.mock
def test_facebook_no_repite_post_si_el_intento_anterior_salio(ctx: Context, tmp_path: Path) -> None:
    wire(ctx, tmp_path, 1)
    r = mock_happy(respx.mock)
    r["fbphotos"].respond(500, json={"error": {"code": 2, "message": "timeout"}})
    c = cand(ctx, n=1)
    job = new_job(ctx, c, PIECE)
    runner = JobRunner(ctx)
    runner.advance(job, c)
    assert job.state == JobState.PUBLISHED_IG and job.fb_attempts == 1
    antes = r["fbphotos"].call_count
    r["fbposts"].respond(json={"data": [{"id": "555_77", "message": job.caption_fb}]})
    runner.advance(job, c)
    assert job.fb_post_id == "555_77" and job.state == JobState.DONE
    assert r["fbphotos"].call_count == antes     # no se subió otra foto
