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
    assert body["reply_markup"]["keyboard"][0][0]["text"].startswith(f"✅ #{approvals.code(job)}")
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
    ctx.clock.set(ctx.now + timedelta(hours=25))   # vence a las 24 h de enviada (ttl_hours), no por la caducidad de la noticia
    runner.advance(job2, c2)
    assert job2.state == JobState.FAILED and job2.approval == "EXPIRED" and r["publish"].call_count == 0


@respx.mock
def test_tope_de_piezas_pendientes(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    tope = int(approvals.cfg(ctx).get("max_pending", 6))
    for i in range(tope):
        c = cand(ctx, n=2)
        c.dedupe_key = f"POST:{i}"
        runner.advance(new_job(ctx, c, PIECE), c)
    assert len(approvals.pending_jobs(ctx)) == tope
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


def _say(text: str, update_id: int = 20, reply_to: int | None = None, chat: str = "4242") -> None:
    msg: dict[str, object] = {"message_id": 900 + update_id, "chat": {"id": int(chat)}, "text": text}
    if reply_to:
        msg["reply_to_message"] = {"message_id": reply_to}
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": update_id, "message": msg}]})


@respx.mock
def test_aprobacion_por_mensaje(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    # mensaje de otro chat: se ignora
    _say(f"✅ #{approvals.code(job)} algo", chat="666")
    assert approvals.poll(ctx) == 0 and job.approval == "PENDING"
    # botón del teclado de respuesta (llega como mensaje)
    _say(f"✅ #{approvals.code(job)} {job.title[:24]}", update_id=21)
    assert approvals.poll(ctx) == 1 and job.approval == "APPROVED"
    runner.advance(job, c)
    assert job.state == JobState.DONE and r["publish"].call_count == 1


@respx.mock
def test_si_no_respondiendo_o_con_una_sola_pendiente(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c1 = cand(ctx, n=2)
    job1 = runner.advance(new_job(ctx, c1, PIECE), c1)
    _say("No", update_id=30)                       # una sola pendiente: vale "no" a secas
    assert approvals.poll(ctx) == 1 and job1.approval == "REJECTED"
    c2 = cand(ctx, n=2)
    c2.dedupe_key = "POST:2"
    job2 = runner.advance(new_job(ctx, c2, PIECE), c2)
    c3 = cand(ctx, n=2)
    c3.dedupe_key = "POST:3"
    job3 = runner.advance(new_job(ctx, c3, PIECE), c3)
    job3.approval_msg_id = 777
    _say("sí", update_id=31)                       # dos pendientes: pide aclarar
    assert approvals.poll(ctx) == 0 and job2.approval == job3.approval == "PENDING"
    _say("sí", update_id=32, reply_to=777)          # respondiendo a la pieza
    assert approvals.poll(ctx) == 1 and job3.approval == "APPROVED" and job2.approval == "PENDING"


def _text(text: str, update_id: int) -> None:
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{
        "update_id": update_id, "message": {"message_id": 900 + update_id, "chat": {"id": 4242}, "text": text}}]})


@respx.mock
def test_motivo_del_rechazo_y_aprendizaje(ctx: Context, tmp_path: Path) -> None:
    from bot.media import feedback

    r = _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    job.visual_source = "club"
    cd = approvals.code(job)
    _text(f"❌ #{cd}", 20)   # sin motivo: ofrece los motivos
    assert approvals.poll(ctx) == 1 and job.approval == "REJECTED" and job.reject_reason == ""
    body = json.loads(r["msg"].calls.last.request.content)
    assert "📷" in body["reply_markup"]["keyboard"][0][0]["text"]
    assert ctx.state.visual_feedback["club"] == {"ok": 0, "foto": 0, "otro": 1}
    _text(f"📷 #{cd} foto", 21)
    approvals.poll(ctx)
    assert job.reject_reason == "foto" and ctx.state.visual_feedback["club"] == {"ok": 0, "foto": 1, "otro": 0}
    # tras varias portadas de club rechazadas por la foto, el bot deja de usar esa fuente
    ctx.state.visual_feedback["club"] = {"ok": 1, "foto": 4, "otro": 0}
    assert feedback.avoided(ctx.state) == {"club"}
    ctx.state.visual_feedback["bosquejo"] = {"ok": 0, "foto": 9, "otro": 0}
    assert "bosquejo" not in feedback.avoided(ctx.state)   # el respaldo nunca se saltea


def test_respuestas_escritas_con_motivo() -> None:
    from bot.media.feedback import parse_reason

    assert parse_reason("foto mala") == "foto" and parse_reason("el título está mal") == "texto"
    assert parse_reason("no me gusta el diseño") == "diseno" and parse_reason("ok") == ""


@respx.mock
def test_pieza_no_vence_por_caducidad_de_la_noticia_y_aprobada_tarde_sale(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    ctx.clock.set(ctx.now + timedelta(hours=5))   # la noticia ya caducó (3 h) pero no estabas: sigue pendiente
    runner.advance(job, c)
    assert job.approval == "PENDING"
    _say(f"✅ #{approvals.code(job)}", update_id=30)
    assert approvals.poll(ctx) == 1
    runner.advance(job, c)
    assert job.state == JobState.DONE and r["publish"].call_count == 1


@respx.mock
def test_comando_botones_y_reabrir(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    _say("botones", update_id=40)
    approvals.poll(ctx)
    body = json.loads(r["msg"].calls.last.request.content)
    assert "esperando" in body["text"] and body["reply_markup"]["keyboard"]
    ctx.clock.set(ctx.now + timedelta(hours=25))
    runner.advance(job, c)
    assert job.approval == "EXPIRED" and job.state == JobState.FAILED
    _say("reabrir", update_id=41)
    approvals.poll(ctx)
    assert job.approval == "" and job.state == JobState.RENDERED
    runner.advance(job, c)
    assert job.approval == "PENDING"


@respx.mock
def test_comando_guia_responde_la_chuleta(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    for i, word in enumerate(("guia bot", "Guía", "ayuda")):
        _say(word, update_id=60 + i)
        approvals.poll(ctx)
        body = json.loads(r["msg"].calls.last.request.content)
        assert "GUÍA RÁPIDA" in body["text"] and "pedido:" in body["text"]


@respx.mock
def test_reabrir_en_run_nuevo_vuelve_a_pedir_aprobacion(ctx: Context, tmp_path: Path) -> None:
    """En Actions cada corrida es nueva: los JPEG ya no están en disco. La pieza reabierta se re-renderiza y
    pide ✅/❌ en esa misma corrida (antes quedaba re-renderizando para siempre)."""
    _setup(ctx, tmp_path)
    runner = JobRunner(ctx)
    c = cand(ctx, n=2)
    job = runner.advance(new_job(ctx, c, PIECE), c)
    ctx.clock.set(ctx.now + timedelta(hours=25))
    runner.advance(job, c)
    assert job.approval == "EXPIRED"
    _say("reabrir", update_id=50)
    approvals.poll(ctx)
    for f in job.local_files:
        Path(f).unlink(missing_ok=True)
    runner.advance(job, c)
    assert job.approval == "PENDING" and job.state == JobState.RENDERED


@respx.mock
def test_comando_caption_corrige_facebook_y_manda_la_de_instagram(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    c = cand(ctx, n=2)
    job = new_job(ctx, c, PIECE)
    job.approval_token = "abcd1234"
    job.ig_media_id, job.fb_post_id = "17900", "555_777"
    dup = "\n\n📷 Fotos (editadas): Ana (CC BY 2.0, Wikimedia Commons)"
    job.caption_ig = "Final\n\n#FutbolIngles #Brighton #Everton" + dup * 3
    job.caption_fb = "Final\n\n#FutbolIngles" + dup * 3
    ctx.state.jobs[job.dedupe_key] = job
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 80, "message": {"message_id": 70, "chat": {"id": 4242}, "text": "caption #abcd"}}]})
    approvals.poll(ctx)
    text = json.loads(r["msg"].calls.last.request.content)["text"]
    assert text.count("📷") == 1 and "Instagram no deja editar" in text and "✅ caption #abcd" in text
    graph = respx.post("https://graph.facebook.com/v24.0/555_777").respond(json={"success": True})
    respx.get("https://graph.facebook.com/v24.0/555").respond(json={"access_token": "pagetok"})
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 81, "message": {"message_id": 71, "chat": {"id": 4242}, "text": "✅ caption #abcd"}}]})
    approvals.poll(ctx)
    assert graph.called
    assert job.caption_fb.count("📷") == 1
