"""Pedidos a demanda: workflow manual y mensajes 'pedido:' por Telegram. Nada inventado, siempre con aprobación."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import respx

from bot import app
from bot.ai.client import TemplateWriter, expected_slides
from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, validate_piece
from bot.config import TEMPLATES_DIR
from bot.context import Context
from bot.notify import approvals
from bot.pillars import pedido
from bot.pillars.base import Candidate
from bot.publish.jobs import JobRunner, new_job
from bot.render.templates import SlideBuilder
from bot.state.models import JobState

from .test_approvals import TG, _setup

REQ = {"tema": "Olimpia campeón del Clausura 2026", "texto": "Olimpia ganó el Clausura 2026 | La final fue el 5 de diciembre",
       "formato": "carrusel", "fuente": "APF"}


def test_parse_message_con_opciones() -> None:
    r = pedido.parse_message("Pedido: Olimpia campeón | Ganó el Clausura 2026 | Fue el 5 de diciembre\n"
                             "formato: post\nfotos: olimpia\nequipo: Olimpia\nhttps://ejemplo.com/nota")
    assert r["tema"] == "Olimpia campeón"
    assert r["texto"] == "Ganó el Clausura 2026 | Fue el 5 de diciembre"
    assert (r["formato"], r["fotos"], r["equipo"], r["link"]) == ("post", "olimpia", "Olimpia", "https://ejemplo.com/nota")
    assert pedido.is_pedido("/pedido algo") and pedido.is_pedido("pedido: x") and not pedido.is_pedido("sí")


def test_sin_datos_no_se_arma(ctx: Context) -> None:
    with pytest.raises(pedido.PedidoInvalido):
        pedido.build_candidate(ctx, {"tema": "Algo"}, "workflow")
    with pytest.raises(pedido.PedidoInvalido):
        pedido.build_candidate(ctx, {"tema": "", "texto": "dato"}, "workflow")
    ok, msg = pedido.add(ctx, {"tema": "Algo"}, "telegram")
    assert not ok and "no invento" in msg and not ctx.state.queue


def test_formatos_y_plantilla(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, REQ, "workflow")
    assert c.dedupe_key.startswith("PEDIDO:olimpia-campeon-del-clausura-2026:")
    assert c.pillar == "HISTORIA_DATO" and c.n_slides == 3 and c.data["pedido"] and c.data["fuente"] == "APF"
    piece = TemplateWriter().write(c)
    assert len(piece.slides) == 3
    validate_piece(piece, expected_slides=expected_slides(c), data=c.data, cfg={})
    post = pedido.build_candidate(ctx, {**REQ, "formato": "post"}, "workflow")
    p1 = TemplateWriter().write(post)
    assert post.n_slides == 1 and len(p1.slides) == 1 and "Clausura" in p1.slides[0].cuerpo
    validate_piece(p1, expected_slides=expected_slides(post), data=post.data, cfg={})


def test_validador_rechaza_nombres_inventados(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, REQ, "workflow")
    bad = Pieza(pilar="HISTORIA_DATO", caption="Olimpia campeón con goles de Riquelme",
                slides=[Slide(titulo="Olimpia campeón", cuerpo="x")] * 3, hashtags=list("abcde"), datos_usados=[])
    with pytest.raises(PiezaInvalida, match="Riquelme"):
        validate_piece(bad, expected_slides=expected_slides(c), data=c.data, cfg={})


def test_etiqueta_en_la_portada(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, REQ, "workflow")
    piece = TemplateWriter().write(c).model_dump()
    html = SlideBuilder(TEMPLATES_DIR, ctx.settings.section("render")).build(c.pillar, piece, c.data, c.dedupe_key)
    assert "Especial" in html[0] and "Clave 1" in html[1]


@respx.mock
def test_pedido_pide_aprobacion_aunque_sea_auto(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.settings.env["PUBLISH_MODE"] = "auto"
    c: Candidate = pedido.build_candidate(ctx, REQ, "workflow")
    runner = JobRunner(ctx)
    job = runner.advance(new_job(ctx, c, TemplateWriter().write(c).model_dump()), c)
    assert job.state == JobState.RENDERED and job.approval == "PENDING"
    assert r["publish"].call_count == 0
    assert "Fuente: APF" in job.caption_ig


@respx.mock
def test_mensaje_de_telegram_se_encola(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 7, "message": {"message_id": 9, "chat": {"id": 4242},
                                     "text": "pedido: Olimpia campeón | Ganó el Clausura 2026"}},
        {"update_id": 8, "message": {"message_id": 10, "chat": {"id": 999}, "text": "pedido: intruso | dato"}},
        {"update_id": 9, "message": {"message_id": 11, "chat": {"id": 4242}, "text": "pedido"}},
    ]})
    assert approvals.poll(ctx) == 0
    assert app.take_pedidos(ctx) == 1
    assert [q.dedupe_key.split(":")[1] for q in pedido.queued(ctx)] == ["olimpia-campeon"]
    texts = [t for _, t in ctx.notifier.sent]
    assert any("Pedido recibido" in t for t in texts) and any("pedido: Tema de la pieza" in t for t in texts)
    assert ctx.state.tg_update_offset == 9


def test_pedido_del_workflow_por_entorno(ctx: Context) -> None:
    ctx.settings.env.update({"PEDIDO_TEMA": "Dato del día", "PEDIDO_TEXTO": "Cerro Porteño fue fundado en 1912",
                             "PEDIDO_FORMATO": "dato"})
    assert app.take_pedidos(ctx) == 1
    q = pedido.queued(ctx)[0]
    data = json.loads(json.dumps(q.candidate))["data"]
    assert data["formato"] == "dato" and data["etiqueta"] == "Dato curioso" and data["origen"] == "workflow"


class FakeEar:
    def __init__(self, tema: str = "Cerro Porteño cumple 114 años") -> None:
        self.tema = tema

    def transcribe_pedido(self, audio: bytes, mime: str = "audio/ogg") -> object:
        from bot.ai.schemas import PedidoVoz
        assert audio == b"OGG" and mime == "audio/ogg"
        return PedidoVoz(transcripcion="haceme un post: Cerro Porteño cumple 114 años, fue fundado en 1912",
                         tema=self.tema, datos=["Cerro Porteño fue fundado en 1912"] if self.tema else [],
                         formato="post", equipo="Cerro Porteño", fuente="")


def _voice_update(update_id: int = 20) -> dict[str, object]:
    return {"update_id": update_id, "message": {"message_id": 30, "chat": {"id": 4242},
                                                "voice": {"file_id": "F1", "file_unique_id": "U1", "duration": 12,
                                                          "mime_type": "audio/ogg"}}}


@respx.mock
def test_audio_se_confirma_antes_de_armar(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.writer = FakeEar()  # type: ignore[assignment]
    respx.get(f"{TG}/getFile").respond(json={"ok": True, "result": {"file_path": "voice/f.oga"}})
    respx.get("https://api.telegram.org/file/botTGTOKEN99/voice/f.oga").respond(content=b"OGG")
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [_voice_update()]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    assert not pedido.queued(ctx)          # todavía no: primero confirma lo entendido
    code = next(iter(ctx.state.pedidos_voz))
    body = json.loads(r["msg"].calls.last.request.content)
    assert "Entendí" in body["text"] and "Cerro Porteño fue fundado en 1912" in body["text"]
    assert body["reply_markup"]["keyboard"][-1][0]["text"] == f"✅ pedido #{code}"
    assert ctx.state.pedidos_voz[code]["msg_id"] == 501
    # responde "sí" deslizando sobre el mensaje de "Entendí"
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 21, "message": {"message_id": 31, "chat": {"id": 4242}, "text": "sí",
                                      "reply_to_message": {"message_id": 501}}}]})
    assert approvals.poll(ctx) == 0
    assert app.take_pedidos(ctx) == 1
    q = pedido.queued(ctx)[0]
    assert q.candidate["data"]["origen"] == "voz" and q.candidate["n_slides"] == 1 and not ctx.state.pedidos_voz


@respx.mock
def test_audio_rechazado_o_sin_entender(ctx: Context, tmp_path: Path) -> None:
    _setup(ctx, tmp_path)
    ctx.writer = FakeEar()  # type: ignore[assignment]
    respx.get(f"{TG}/getFile").respond(json={"ok": True, "result": {"file_path": "voice/f.oga"}})
    respx.get("https://api.telegram.org/file/botTGTOKEN99/voice/f.oga").respond(content=b"OGG")
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [_voice_update()]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    code = next(iter(ctx.state.pedidos_voz))
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 22, "message": {"message_id": 32, "chat": {"id": 4242}, "text": f"❌ pedido #{code}"}}]})
    approvals.poll(ctx)
    assert app.take_pedidos(ctx) == 0 and not pedido.queued(ctx) and not ctx.state.pedidos_voz
    # audio que no es un pedido: no queda nada pendiente
    ctx.writer = FakeEar(tema="")  # type: ignore[assignment]
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [_voice_update(23)]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    assert not ctx.state.pedidos_voz


@respx.mock
def test_audio_sin_gemini_pide_que_lo_escriba(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [_voice_update()]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    assert "GEMINI_API_KEY" in json.loads(r["msg"].calls.last.request.content)["text"]
    assert not ctx.state.pedidos_voz


@respx.mock
def test_gemini_recibe_el_audio_en_linea() -> None:
    from bot.ai.gemini import BASE, GeminiAI
    out = {"transcripcion": "hola", "tema": "Tema", "datos": ["dato"], "formato": "carrusel", "equipo": "",
           "fuente": ""}
    route = respx.post(f"{BASE}/m:generateContent").respond(json={"candidates": [
        {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(out)}]}}]})
    ai = GeminiAI({"model_gemini": "m"}, "k", sleep=lambda s: None)
    res = ai.transcribe_pedido(b"OGG")
    parts = json.loads(route.calls.last.request.content)["contents"][0]["parts"]
    assert parts[0]["inlineData"] == {"mimeType": "audio/ogg", "data": "T0dH"} and res.tema == "Tema"
