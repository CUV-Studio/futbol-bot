"""Aprobación mixta: apagada por defecto; datos e historias pasan a automático con buena aprobación; nunca noticias."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import respx

from bot.context import Context
from bot.notify import approvals, auto_approval
from bot.pillars.base import Candidate
from bot.publish.jobs import JobRunner, new_job
from bot.state.models import Job, JobState

from .test_approvals import TG, _setup
from .test_jobs import PIECE, cand


@pytest.fixture(autouse=True)
def _config_clasica(ctx: Context) -> None:
    """Estas pruebas parten de la config clásica (datos e historias, apagada); la de producción se prueba aparte."""
    ctx.settings.raw["aprobacion_mixta"] = {"activa": False, "tipos_auto": ["dato_curioso", "historia"],
                                            "ventana": 10, "min_aprobadas_pct": 80, "sin_rechazo_texto_ultimas": 5,
                                            "max_auto_por_dia": 3}


def dato(ctx: Context, key: str = "HIST:1", formato: str = "dato") -> Candidate:
    c = cand(ctx, pillar="HISTORIA_DATO", n=2)
    c.dedupe_key = key
    c.data = {"formato": formato, "facts": ["x"]}
    return c


def history(ctx: Context, t: str, results: list[str], motivo_ultimo: str = "") -> None:
    rows = [{"key": f"k{i}", "r": r, "motivo": "", "at": f"2026-12-{i + 1:02d}T10:00:00Z"} for i, r in enumerate(results)]
    if motivo_ultimo:
        rows[-1]["motivo"] = motivo_ultimo
    auto_approval.store(ctx)["historial"][t] = rows


def _msg(text: str, update_id: int, reply_to: int | None = None) -> None:
    m: dict[str, object] = {"message_id": 900 + update_id, "chat": {"id": 4242}, "text": text}
    if reply_to:
        m["reply_to_message"] = {"message_id": reply_to}
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": update_id, "message": m}]})


def test_tipos() -> None:
    assert auto_approval.tipo("HISTORIA_DATO", {"formato": "dato"}) == "dato_curioso"
    assert auto_approval.tipo("HISTORIA_DATO", {}) == "historia"
    assert auto_approval.tipo("HISTORIA_DATO", {"pedido": True}) == "pedido"
    assert auto_approval.tipo("POST_PARTIDO", {}) == "resultado"


@respx.mock
def test_apagada_por_defecto_pide_aprobacion(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    history(ctx, "dato_curioso", ["ok"] * 10)
    c = dato(ctx)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.approval == "PENDING"


@respx.mock
def test_dato_con_buena_aprobacion_sale_solo_y_avisa(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.settings.env["APROBACION_MIXTA"] = "true"
    history(ctx, "dato_curioso", ["ok"] * 8 + ["no", "ok"])   # 9/10
    c = dato(ctx)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.approval == "AUTO" and job.state == JobState.DONE and r["publish"].call_count == 1
    assert r["album"].call_count == 0   # no se pidió vista previa con ✅/❌
    texts = [json.loads(call.request.content)["text"] for call in r["msg"].calls]
    auto = [t for t in texts if t.startswith("🤖 Publicada en automático")]
    assert len(auto) == 1 and f"#{approvals.code(job)}" in auto[0]
    assert job.approval_msg_id == 501


@respx.mock
def test_reglas_que_mantienen_la_aprobacion_manual(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    ctx.settings.env["APROBACION_MIXTA"] = "true"
    j = Job.model_validate({"dedupe_key": "X", "pillar": "HISTORIA_DATO", "title": "t", "data": {"formato": "dato"},
                            "state": "RENDERED", "expires_at": ctx.now.isoformat(),
                            "created_at": ctx.now.isoformat(), "updated_at": ctx.now.isoformat()})
    history(ctx, "dato_curioso", ["ok"] * 7 + ["no"] * 3)          # 70 %: no alcanza
    assert not auto_approval.allows(ctx, j)
    history(ctx, "dato_curioso", ["ok"] * 9)                        # pocas decisiones todavía
    assert not auto_approval.allows(ctx, j)
    history(ctx, "dato_curioso", ["ok"] * 9 + ["no"], motivo_ultimo="texto")   # rechazo reciente por el texto
    assert not auto_approval.allows(ctx, j)
    history(ctx, "dato_curioso", ["ok"] * 10)
    assert auto_approval.allows(ctx, j)
    # noticias y pedidos nunca, aunque estén en la lista
    ctx.settings.raw.setdefault("aprobacion_mixta", {})["tipos_auto"] = ["dato_curioso", "noticia", "pedido"]
    history(ctx, "noticia", ["ok"] * 10)
    history(ctx, "pedido", ["ok"] * 10)
    news = j.model_copy(update={"pillar": "NOTICIA", "data": {}})
    ped = j.model_copy(update={"data": {"pedido": True, "formato": "dato"}})
    assert not auto_approval.allows(ctx, news) and not auto_approval.allows(ctx, ped)
    # tope diario
    auto_approval.store(ctx)["hoy"] = {"dia": ctx.today_py, "n": 3}
    assert not auto_approval.allows(ctx, j)


@respx.mock
def test_decisiones_se_anotan_por_tipo(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    for i in range(3):
        c = dato(ctx, f"HIST:{i}")
        job = runner.advance(new_job(ctx, c, PIECE), c)
        job.approval = "APPROVED" if i else "REJECTED"
        job.approval_decided_at = f"2026-12-13T1{i}:00:00Z"
    auto_approval.sync(ctx)
    auto_approval.sync(ctx)   # idempotente
    assert auto_approval.stats(ctx, "dato_curioso") == (2, 3, False)


@respx.mock
def test_pausa_y_rechazo_de_lo_publicado(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    ctx.settings.env["APROBACION_MIXTA"] = "true"
    history(ctx, "historia", ["ok"] * 10)
    c = dato(ctx, formato="historia")
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.approval == "AUTO"
    _msg(f"❌ #{approvals.code(job)}", 40)
    approvals.poll(ctx)
    assert auto_approval.store(ctx)["pausado"].startswith("rechazaste")
    c2 = dato(ctx, "HIST:2", formato="historia")
    job2 = JobRunner(ctx).advance(new_job(ctx, c2, PIECE), c2)
    assert job2.approval == "PENDING"            # en pausa: vuelve a pedir ✅
    _msg("reanudar auto", 41)
    approvals.poll(ctx)
    assert auto_approval.store(ctx)["pausado"] == ""
    _msg("Pausa auto", 42)
    approvals.poll(ctx)
    assert auto_approval.store(ctx)["pausado"] == "la pediste por Telegram"
    _msg("no", 43, reply_to=999)                   # "no" a otra cosa: sigue el flujo normal sin romper
    approvals.poll(ctx)
    assert "siempre piden ✅" in auto_approval.status_text(ctx)


def test_resultados_pasan_a_automatico_con_la_config_de_produccion(ctx: Context) -> None:
    """15-dic: solo los resultados salen solos (9 de 9 aprobados); noticias y datos siguen pidiendo ✅."""
    from bot.config import load_settings  # noqa: PLC0415

    ctx.settings.raw["aprobacion_mixta"] = dict(load_settings().raw["aprobacion_mixta"])
    ctx.settings.env.pop("APROBACION_MIXTA", None)
    ctx.settings.dry_run = False
    c = cand(ctx, pillar="POST_PARTIDO", n=2)
    c.dedupe_key = "POST:1"
    c.data = {}
    j = new_job(ctx, c, PIECE)
    assert auto_approval.enabled(ctx) and auto_approval.tipo("POST_PARTIDO", {}) == "resultado"
    history(ctx, "resultado", ["ok"] * 9)
    assert not auto_approval.allows(ctx, j)            # todavía no hay 10 decisiones
    history(ctx, "resultado", ["ok"] * 10)
    assert auto_approval.allows(ctx, j)
    for t, pillar, d in (("dato_curioso", "HISTORIA_DATO", {"formato": "dato"}), ("noticia", "NOTICIA", {})):
        history(ctx, t, ["ok"] * 10)
        assert not auto_approval.allows(ctx, j.model_copy(update={"pillar": pillar, "data": d}))
    auto_approval.pause(ctx, "la pediste por Telegram")
    assert not auto_approval.allows(ctx, j)            # «pausa auto» vuelve todo a ✅
