"""Modo aprobación: nada se publica sin el ✅ en Telegram; rechazo y vencimiento no publican."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import respx

from bot.context import Context
from bot.notify import approvals
from bot.notify.telegram import Notifier
from bot.publish.jobs import JobRunner, new_job
from bot.state.models import JobState

from .test_jobs import PIECE, cand, mock_happy, wire

TG = "https://api.telegram.org/botTGTOKEN99"


def _setup(ctx: Context, tmp: Path) -> dict[str, respx.Route]:
    ctx.settings.env.update({"PUBLISH_MODE": "approval", "TELEGRAM_BOT_TOKEN": "TGTOKEN99", "TELEGRAM_CHAT_ID": "4242"})
    ctx.notifier = Notifier("TGTOKEN99", "4242")
    wire(ctx, tmp, 2)
    routes = mock_happy(respx.mock)
    routes["album"] = respx.post(f"{TG}/sendMediaGroup").respond(json={"ok": True})
    routes["msg"] = respx.post(f"{TG}/sendMessage").respond(json={"ok": True, "result": {"message_id": 501}})
    routes["markup"] = respx.post(f"{TG}/editMessageReplyMarkup").respond(json={"ok": True})
    routes["answer"] = respx.post(f"{TG}/answerCallbackQuery").respond(json={"ok": True})
    return routes


def _press(data: str, chat: str = "4242", update_id: int = 10) -> None:
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{
        "update_id": update_id,
        "callback_query": {"id": "cb1", "data": data, "message": {"message_id": 501, "chat": {"id": int(chat)}}}}]})


@respx.mock
def test_solo_publica_lo_aprobado(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    c = cand(ctx, n=2)
    runner = JobRunner(ctx)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.RENDERED and job.approval == "PENDING"
    assert r["publish"].call_count == 0 and r["media"].call_count == 0
    body = json.loads(r["msg"].calls.last.request.content)
    assert body["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"ap:{job.approval_token}"
    # sigue esperando: no reenvía la vista previa
    runner.advance(job, c)
    assert r["album"].call_count == 1
    # botón desde otro chat: se ignora
    _press(f"ap:{job.approval_token}", chat="666")
    assert approvals.poll(ctx) == 0 and job.approval == "PENDING"
    _press(f"ap:{job.approval_token}", update_id=11)
    assert approvals.poll(ctx) == 1 and job.approval == "APPROVED"
    assert ctx.state.tg_update_offset == 11
    runner.advance(job, c)
    assert job.state == JobState.DONE and r["publish"].call_count == 1


@respx.mock
def test_rechazo_y_vencimiento_no_publican(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    _press(f"rj:{job.approval_token}")
    approvals.poll(ctx)
    runner.advance(job, c)
    assert job.state == JobState.FAILED and r["publish"].call_count == 0

    c2 = cand(ctx, n=2)
    c2.dedupe_key = "POST:2"
    job2 = runner.advance(new_job(ctx, c2, PIECE), c2)
    assert job2.approval == "PENDING"
    ctx.clock.set(ctx.now + timedelta(hours=4))   # la pieza caduca a las 3 h (expires_at)
    runner.advance(job2, c2)
    assert job2.state == JobState.FAILED and job2.approval == "EXPIRED" and r["publish"].call_count == 0


@respx.mock
def test_tope_de_piezas_pendientes(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    for i in range(4):
        c = cand(ctx, n=2)
        c.dedupe_key = f"POST:{i}"
        runner.advance(new_job(ctx, c, PIECE), c)
    assert len(approvals.pending_jobs(ctx)) == 4
    assert not approvals.can_request_more(ctx)


@respx.mock
def test_dry_run_botones_de_practica(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.settings.dry_run = True
    c = cand(ctx, n=2)
    job = JobRunner(ctx).advance(new_job(ctx, c, PIECE), c)
    assert job.state == JobState.DONE and r["publish"].call_count == 0
    _press(f"ap:{job.approval_token}")
    approvals.poll(ctx)
    texts = [json.loads(c.request.content).get("text", "") for c in r["msg"].calls]
    assert any("simulación" in t for t in texts)
    assert r["publish"].call_count == 0
