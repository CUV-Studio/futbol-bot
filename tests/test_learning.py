"""Aprender de los rechazos: temas que no interesan, medios rechazados seguido y notas de estilo."""

from __future__ import annotations

import json
from pathlib import Path

import respx

from bot import learning
from bot.context import Context
from bot.notify import approvals
from bot.publish.jobs import JobRunner, new_job

from .test_approvals import TG, _setup
from .test_jobs import PIECE, cand


def _msg(text: str, update_id: int, reply_to: int | None = None) -> None:
    m: dict[str, object] = {"message_id": 900 + update_id, "chat": {"id": 4242}, "text": text}
    if reply_to:
        m["reply_to_message"] = {"message_id": reply_to}
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": update_id, "message": m}]})


def _job(ctx: Context, key: str, pillar: str = "NOTICIA", data: dict[str, object] | None = None):  # type: ignore[no-untyped-def]
    c = cand(ctx, pillar=pillar, n=2)
    c.dedupe_key = key
    c.data = data or {}
    return JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)


@respx.mock
def test_rechazo_por_tema_evita_esa_entidad(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    for i in range(2):
        job = _job(ctx, f"NEWS:{i}", data={"entidades": ["Club Fulano"], "fuentes": ["ole"]})
        _msg(f"❌ #{approvals.code(job)} tema, no interesa", 10 + i)
        approvals.poll(ctx)
        assert job.reject_reason == "tema"
    ok, _, why = learning.news_verdict(ctx, ["club fulano", "Otro"], ["abc"], 85)
    assert not ok and "club fulano" in why
    assert learning.news_verdict(ctx, ["Olimpia"], ["abc"], 85)[0]
    assert "evito: club fulano" in learning.summary_line(ctx)


@respx.mock
def test_medio_con_muchos_rechazos_por_tema_baja_puntaje(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    rows = learning.store(ctx)["decisiones"]
    for i in range(5):
        rows.append({"key": f"k{i}", "r": "no" if i < 4 else "ok", "motivo": "tema" if i < 4 else "",
                     "ents": [], "feeds": ["marca"], "at": f"2026-12-1{i}T00:00:00Z"})
    assert learning.news_verdict(ctx, [], ["marca"], 95) == (True, 85, "")
    assert not learning.news_verdict(ctx, [], ["marca"], 80)[0]


@respx.mock
def test_historia_rechazada_por_tema_se_bloquea_180_dias(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    job = _job(ctx, "HIST:x", "HISTORIA_DATO", {"topic_key": "maracanazo", "formato": "historia"})
    _msg(f"❌ #{approvals.code(job)} tema", 20)
    approvals.poll(ctx)
    learning.sync(ctx)
    assert ctx.state.topics["maracanazo"] > ctx.today_py   # historia.py lo considera bloqueado ~180 días


@respx.mock
def test_notas_de_texto_llegan_al_redactor(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    job = _job(ctx, "NEWS:9")
    _msg(f"❌ #{approvals.code(job)}", 30)          # rechazo sin motivo
    approvals.poll(ctx)
    _msg("el título exagera, texto muy largo", 31, reply_to=job.approval_msg_id)   # el porqué, respondiendo
    approvals.poll(ctx)
    assert job.reject_reason == "texto" and job.reject_note.startswith("el título exagera")
    assert "Anotado (texto)" in json.loads(r["msg"].calls.last.request.content)["text"]
    notes = learning.writer_notes(ctx)
    assert "el título exagera" in notes and "Correcciones del editor" in notes
    _msg("olvidar rechazos", 32)
    approvals.poll(ctx)
    learning.sync(ctx)
    assert learning.store(ctx)["decisiones"] == [] and learning.writer_notes(ctx) == ""


@respx.mock
def test_aprobadas_no_generan_notas(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    job = _job(ctx, "NEWS:10", data={"entidades": ["Olimpia"]})
    _msg(f"✅ #{approvals.code(job)} buenísima", 40)
    approvals.poll(ctx)
    assert job.reject_note == "" and learning.writer_notes(ctx) == ""
    assert not learning.avoided_entities(ctx)
