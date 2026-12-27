"""Modo aprobación (PUBLISH_MODE=approval): cada pieza llega a Telegram y solo se publica lo aprobado.

GitHub Actions no puede recibir webhooks, así que en cada run se leen las respuestas con getUpdates
(polling, gratis). Los toques de botones "inline" (callback_query) que nadie contesta en el momento
desaparecen de la cola de Telegram en pocos minutos (comprobado el 13-dic-2026), así que la respuesta
es un MENSAJE, que Telegram guarda 24 h:
- Teclado de respuesta con "✅ #abcd Título" / "❌ #abcd" por cada pieza pendiente.
- También vale responder (deslizar) al mensaje de la pieza con "sí" / "no", o escribir "sí" / "no"
  si hay una sola pieza pendiente.
El estado vive en la rama bot-state:
- Job.approval: "" (sin pedir) | PENDING | APPROVED | REJECTED | EXPIRED
- State.tg_update_offset: último update de Telegram procesado (no se procesa dos veces).
Seguridad: solo se aceptan botones tocados desde TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from ..clock import iso, parse_iso
from ..media import feedback
from ..state.models import TERMINAL, Job
from . import auto_approval

if TYPE_CHECKING:
    from ..context import Context

log = logging.getLogger(__name__)

STATUS_TEXT = {
    "APPROVED": "✅ Aprobada: se publica en la próxima corrida (≈15 min).",
    "APPROVED_DRY": "✅ Aprobada (simulación: DRY_RUN está activo, no se publica nada).",
    "REJECTED": "❌ Rechazada: no se publica. Si querés, tocá qué no te gustó (foto, diseño, texto o tema).",
    "EXPIRED": "⌛ Venció sin respuesta: no se publica.",
    "REPLACED": "🔁 La rehago con la foto que mandaste: te llega de nuevo para ✅/❌.",
    "GONE": "Esta pieza ya no está disponible.",
}


YES = {"si", "sí", "s", "ok", "dale", "aprobar", "aprobado", "aprobada", "publicar", "publica", "✅", "👍"}
NO = {"no", "n", "rechazar", "rechazado", "rechazada", "❌", "👎"}
CODE_RE = re.compile(r"^\s*(✅|❌)\s*#([0-9a-f]{4})(.*)$", re.I | re.S)
# Motivo del rechazo (opcional): el bot aprende qué fuentes de imagen no gustan (media/feedback.py)
FORGET_RE = re.compile(r"^\s*olvid(ar|á|a)\s+(los\s+)?rechazos\s*[.!]*$", re.I)
REASON_RE = re.compile(r"^\s*(📷|🎨|✍️|✍|🗑️|🗑)\s*#([0-9a-f]{4})", re.I)
REASON_BUTTONS = [("📷", "foto"), ("🎨", "diseño"), ("✍️", "texto"), ("🗑", "tema")]


def reason_keyboard(job: Job) -> dict[str, object]:
    c = code(job)
    rows = [[{"text": f"{e} #{c} {w}"} for e, w in REASON_BUTTONS[:2]], [{"text": f"{e} #{c} {w}"} for e, w in REASON_BUTTONS[2:]]]
    return {"keyboard": rows, "resize_keyboard": True, "one_time_keyboard": True,
            "input_field_placeholder": "¿Qué no te gustó? (opcional)"}


SHOW_CMDS = {"botones", "pendientes", "pendiente", "teclado", "aprobar", "aprobaciones", "menu", "menú"}
REOPEN_CMDS = {"reabrir", "reabrir piezas", "reabrir vencidas", "recuperar", "recuperar piezas"}
GUIDE_CMDS = {"guia", "guía", "guia bot", "guía bot", "ayuda", "help", "comandos", "chuleta"}
REOPEN_HOURS = 48
GUIDE_TEXT = (
    "📌 GUÍA RÁPIDA CANCHA SUR\n\n"
    "APROBAR: ✅ #abcd = publicar · ❌ #abcd = no · o respondé sí / no. "
    "Tras ❌: 📷 foto · 🎨 diseño · ✍️ texto · 🗑 tema (y escribí qué querías).\n\n"
    "COMANDOS (escritos): botones · reabrir · gasto · monitoreo · calendario de posteo (botón 🗓️) · historias · fotos · caption #abcd · guia bot\n\n"
    "PEDIDO POR TEXTO:\npedido: tema | dato | dato\nformato: post/carrusel/dato/alerta\nequipo: Olimpia\n"
    "fuente: ABC Color\nlink: https://…\n\n"
    "PEDIDO POR AUDIO (máx. 3 min): «Haceme un carrusel. Tema… Datos… Equipo… Fuente…» → el bot responde "
    "«Entendí» → tocá ✅ pedido #xxxx. Por voz también: alerta de mercado (jugador, fuentes y cifra). Por voz NO: link, fotos ni comandos.\n\n"
    "FOTO: mandala con el pie «foto: Nombre o equipo | crédito: ABC Color».\n"
    "ÁLBUM de fotos: mandalo sin pie y respondé UNA vez con tus palabras («Cerro Porteño, fixture Apertura 2027. "
    "Fuente: el club») → después escribí «crea el contenido» y armo el carrusel con esas fotos.\n"
    "CAPTURA de noticia: mandala sola → ✅ pedido #xxxx.\n\n"
    "Las respuestas tardan ~10 min. Nada sale sin tu ✅."
)
CAPTION_RE = re.compile(r"^\s*(?:corregir\s+)?caption\s+#([0-9a-f]{4})\s*$", re.I)
CAPTION_FB_RE = re.compile(r"^\s*✅\s*caption\s+#([0-9a-f]{4})\s*$", re.I)


def _resend_buttons(ctx: Context, http: httpx.Client, base: str, pending: list[Job]) -> None:
    """Vuelve a mostrar el teclado ✅/❌ con la lista de piezas que esperan respuesta."""
    if not pending:
        _say(http, base, ctx, "No hay piezas esperando aprobación ahora. Si alguna venció, escribí «reabrir».",
             keyboard([]))
        return
    lines = [f"• #{code(j)} {j.title[:60]} (hasta las {deadline_hhmm(ctx, j)} PY)" for j in pending[-4:]]
    _say(http, base, ctx, "Piezas esperando tu respuesta:\n" + "\n".join(lines) + "\nTocá ✅ o ❌ abajo.",
         keyboard(pending))


def _reopen_expired(ctx: Context, http: httpx.Client, base: str) -> int:
    """Reabre las piezas vencidas sin respuesta en las últimas REOPEN_HOURS: vuelven a pedir aprobación."""
    from datetime import timedelta as _td

    from ..state.models import JobState
    n = 0
    for j in ctx.state.jobs.values():
        sent = parse_iso(j.approval_sent_at)
        if j.approval != "EXPIRED" or sent is None or ctx.now - sent > _td(hours=REOPEN_HOURS):
            continue
        if len(pending_jobs(ctx)) + n >= int(cfg(ctx).get("max_pending", 4)):
            break
        j.approval = ""
        j.approval_msg_id = None
        j.last_error = ""
        j.state = JobState.RENDERED   # el motor la vuelve a mostrar y a pedir ✅/❌ en la próxima corrida
        n += 1
    if n:
        _say(http, base, ctx, f"🔁 Reabrí {n} pieza(s) vencida(s): te las vuelvo a mandar con botones en la próxima "
                              "corrida (≈10 min).", keyboard(pending_jobs(ctx)))
    else:
        _say(http, base, ctx, "No hay piezas vencidas recientes para reabrir.", keyboard(pending_jobs(ctx)))
    return n


def code(job: Job) -> str:
    return (job.approval_token or approval_token(job))[:4]


def keyboard(jobs: list[Job], pedidos: list[str] | None = None,
             investigar: list[str] | None = None) -> dict[str, object]:
    """Teclado de respuesta con un par de botones por pieza pendiente (los toques llegan como mensajes).
    `pedidos`: códigos de pedidos por audio esperando confirmación ("✅ pedido #abcd")."""
    from .. import calendario
    menu = [{"text": calendario.BUTTON}]
    if not jobs and not pedidos and not investigar:
        # sin piezas esperando queda un teclado fijo con el botón del calendario de posteo
        return {"keyboard": [menu], "resize_keyboard": True, "is_persistent": True,
                "input_field_placeholder": "Escribí un comando o un pedido"}
    rows = [[{"text": f"✅ #{code(j)} {j.title[:24]}"}, {"text": f"❌ #{code(j)}"}] for j in jobs[-4:]]
    rows += [[{"text": f"✅ pedido #{c}"}, {"text": f"❌ pedido #{c}"}] for c in (pedidos or [])[-2:]]
    rows += [[{"text": f"✅ investigar #{c}"}, {"text": f"❌ investigar #{c}"}] for c in (investigar or [])[-2:]]
    rows.append(menu)
    # Sin one_time_keyboard: tocar una opción NO esconde el teclado, así los ✅/❌ de las demás piezas siguen a mano
    # hasta que cada una se apruebe o rechace. Cuando el bot registra una respuesta manda el teclado actualizado
    # (solo con las piezas que quedan).
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True,
            "input_field_placeholder": "Tocá ✅ o ❌, o respondé sí / no a la pieza"}


def approval_token(job: Job) -> str:
    return hashlib.sha1(job.dedupe_key.encode()).hexdigest()[:12]


def mode(ctx: Context) -> str:
    return "approval" if ctx.settings.env.get("PUBLISH_MODE", "approval").strip().lower() != "auto" else "auto"


def cfg(ctx: Context) -> dict[str, Any]:
    return ctx.settings.section("approval")


def pending_jobs(ctx: Context) -> list[Job]:
    return [j for j in ctx.state.jobs.values() if j.approval == "PENDING" and j.state not in TERMINAL]


def can_request_more(ctx: Context) -> bool:
    """Tope de piezas esperando respuesta y de pedidos por día, para no saturar el chat."""
    c = cfg(ctx)
    if len(pending_jobs(ctx)) >= int(c.get("max_pending", 4)):
        return False
    return int(getattr(ctx.state.daily, "approvals_sent", 0) or 0) < int(c.get("max_per_day", 14))


def deadline(ctx: Context, job: Job) -> datetime:
    """Hasta cuándo espera tu respuesta. Solo cuenta el tiempo desde que se mandó la pieza (ttl_hours): que la
    noticia "caduque" no la cancela, porque quizá no estabas disponible; al aprobar se le da margen para salir."""
    sent = parse_iso(job.approval_sent_at) or ctx.now
    return sent + timedelta(hours=float(cfg(ctx).get("ttl_hours", 24)))


def grant_publish_window(ctx: Context, job: Job) -> None:
    """Una pieza aprobada tarde no debe caducar antes de salir: se le da al menos `publish_grace_hours` desde ahora."""
    floor = ctx.now + timedelta(hours=float(cfg(ctx).get("publish_grace_hours", 6)))
    exp = parse_iso(job.expires_at)
    if exp is None or exp < floor:
        job.expires_at = iso(floor)


def request(ctx: Context, job: Job, *, dry: bool = False) -> bool:
    """Manda la vista previa con botones. Una sola vez por pieza."""
    n = len(job.local_files)
    tok = approval_token(job)
    header = f"{'🧪 ' if dry else '🗳️ '}¿Publicamos? · {'PEDIDO' if (job.data or {}).get('pedido') else job.pillar}: {job.title} ({n} {'slide' if n == 1 else 'slides'})"
    link = str((job.data or {}).get("link", ""))
    if link:
        header += f"\nFuente: {link}"
    if dry:
        header += "\nSimulación: con DRY_RUN activo no se publica nada; los botones son de práctica."
    else:
        header += f"\nSi no respondés antes de las {deadline_hhmm(ctx, job)} (hora PY), no se publica."
    job.approval_token = tok
    header += f"\nCódigo #{code(job)}: tocá ✅ o ❌ en el teclado de abajo, o respondé sí / no a esta pieza."
    others = [j for j in pending_jobs(ctx) if j.dedupe_key != job.dedupe_key]
    markup = keyboard([*others, job]) if not dry else keyboard([job])
    msg_id = ctx.notifier.send_preview(job.local_files, header, job.caption_ig, reply_markup=markup)
    job.approval_msg_id = msg_id
    if not dry:
        job.approval = "PENDING"
        job.approval_sent_at = iso(ctx.now)
        ctx.state.daily.approvals_sent = int(getattr(ctx.state.daily, "approvals_sent", 0) or 0) + 1
    if msg_id is not None and job.sin_foto:
        from ..pillars import fotos_tg
        fotos_tg.ask_for_photo(ctx, job)   # sale igual con la ilustración; el editor puede mandar la foto
    return msg_id is not None


def deadline_hhmm(ctx: Context, job: Job) -> str:
    sent_backup = job.approval_sent_at
    job.approval_sent_at = job.approval_sent_at or iso(ctx.now)
    d = deadline(ctx, job)
    job.approval_sent_at = sent_backup
    return d.astimezone(ctx.clock.tz).strftime("%H:%M") if hasattr(ctx.clock, "tz") else d.strftime("%H:%M UTC")


def expire_if_late(ctx: Context, job: Job) -> bool:
    if job.approval == "PENDING" and ctx.now >= deadline(ctx, job):
        job.approval = "EXPIRED"
        _edit_status(ctx, job.approval_msg_id, "EXPIRED")
        return True
    return False


def poll(ctx: Context, client: httpx.Client | None = None) -> int:
    """Lee los botones tocados desde el último run. Devuelve cuántas decisiones aplicó."""
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    chat = str(ctx.settings.secret("TELEGRAM_CHAT_ID"))
    if not token or not chat:
        return 0
    http = client or ctx.notifier.client
    base = f"https://api.telegram.org/bot{token}"
    offset = int(getattr(ctx.state, "tg_update_offset", 0) or 0)
    try:
        r = http.get(f"{base}/getUpdates", params={"offset": offset + 1 if offset else 0, "timeout": 0,
                                                   "allowed_updates": '["message","callback_query"]'})
    except httpx.HTTPError as exc:
        log.warning("telegram getUpdates: %s", type(exc).__name__)
        return 0
    if r.status_code != 200:
        log.warning("telegram getUpdates respondió %s (¿hay un webhook configurado?)", r.status_code)
        return 0
    updates = (r.json() or {}).get("result", []) or []
    log.info("telegram: %s actualizaciones nuevas (offset %s)", len(updates), offset)
    applied = 0
    by_token = {j.approval_token: j for j in ctx.state.jobs.values() if getattr(j, "approval_token", "")}
    for upd in updates:
        uid = int(upd.get("update_id", 0))
        ctx.state.tg_update_offset = max(int(getattr(ctx.state, "tg_update_offset", 0) or 0), uid)
        cq = upd.get("callback_query") or {}
        if not cq:
            m = upd.get("message") or {}
            if m and str((m.get("chat") or {}).get("id", "")) == chat:
                from ..pillars import fotos_tg
                from ..pillars.pedido import CONFIRM_RE, is_pedido
                if fotos_tg.is_photo(m):
                    ctx.stats.setdefault("fotos_tg", []).append(m)
                    continue
                if fotos_tg.is_pending_reply(ctx, m):
                    ctx.stats.setdefault("fotos_reply", []).append(m)
                    continue
                voice = m.get("voice") or m.get("audio")
                if voice:
                    # nota de voz = pedido hablado: se transcribe y se confirma antes de armar nada
                    ctx.stats.setdefault("pedidos_voz", []).append({**voice, "message_id": m.get("message_id")})
                    continue
                text = str(m.get("text") or "").strip()
                conf = CONFIRM_RE.match(text)
                reply_to = (m.get("reply_to_message") or {}).get("message_id")
                by_reply = next((c for c, p in (ctx.state.pedidos_voz or {}).items()
                                 if reply_to and p.get("msg_id") == reply_to), None)
                if conf or (by_reply and text.lower().strip(" .!¡") in YES | NO):
                    ok = conf.group(1) == "✅" if conf else text.lower().strip(" .!¡") in YES
                    kind = conf.group(2).lower() if conf else "pedido"
                    ctx.stats.setdefault("pedidos_conf", []).append((ok, conf.group(3).lower() if conf else by_reply,
                                                                     kind))
                    continue
                if text.lower().strip(" /.!¿?") in ("gasto", "gastos", "gasto ia", "tokens"):
                    ctx.stats["pedir_gasto"] = True   # app.run manda el reporte de gasto de IA
                    continue
                if fotos_tg.is_list_command(text):
                    ctx.stats["fotos_lista"] = True
                    continue
                if by_reply and ctx.state.pedidos_voz[by_reply].get("falta_fuente") and not conf \
                        and text.lower().strip(" .!¡") not in YES | NO:
                    ctx.stats.setdefault("captura_fuente", []).append((by_reply, text))
                    continue
                from .. import calendario
                if calendario.is_command(text):
                    ctx.stats["calendario_ahora"] = True   # app.take_pedidos manda el calendario de la semana
                    continue
                if text.lower().strip(" /.!¡¿?") in ("monitoreo", "monitor", "novedades", "que se dice", "qué se dice"):
                    ctx.stats["monitor_ahora"] = True   # app.take_pedidos hace una pasada de monitoreo ya
                    continue
                from ..pillars import relatos as _relatos
                if _relatos.is_command(text):
                    # "historias" (lista de próximos relatos) o "historia: tema" (investigar / armar con datos)
                    ctx.stats.setdefault("relatos_tg", []).append(text)
                    continue
                if fotos_tg.is_make_command(text):   # «crea el contenido» / «prepará el carrusel de…»
                    ctx.stats.setdefault("crear_tg", []).append(text)
                    continue
                if is_pedido(text):
                    # "pedido: tema | dato | dato" → lo arma app.run en esta misma corrida
                    ctx.stats.setdefault("pedidos_tg", []).append(str(m.get("text")))
                    continue
                applied += _text_decision(ctx, http, base, m)
            continue
        msg = cq.get("message") or {}
        if str((msg.get("chat") or {}).get("id", "")) != chat:
            log.warning("botón de un chat no autorizado: ignorado")
            continue
        data = str(cq.get("data", ""))
        action, _, tok = data.partition(":")
        job = by_token.get(tok)
        if job is None:
            status = "GONE"
            log.info("botón de una pieza que ya no está en el estado (%s)", action)
        elif job.state in TERMINAL and job.approval in ("", "DRY"):
            status = "APPROVED_DRY" if action == "ap" else "REJECTED"
        elif job.approval != "PENDING":
            status = job.approval if job.approval in STATUS_TEXT else "GONE"
        else:
            job.approval = "APPROVED" if action == "ap" else "REJECTED"
            job.approval_decided_at = iso(ctx.now)
            if job.approval == "APPROVED":
                grant_publish_window(ctx, job)
            feedback.record(ctx.state, job)
            status = job.approval
            applied += 1
            if job.approval == "REJECTED":
                from ..pillars import fotos_tg as _ft
                _ft.rejected_note(ctx, job)
        _answer(ctx, http, base, str(cq.get("id", "")), STATUS_TEXT[status].split(":")[0])
        _edit_status(ctx, msg.get("message_id"), status, http=http)
    return applied


def _text_decision(ctx: Context, http: httpx.Client, base: str, m: dict[str, Any]) -> int:
    """Aplica una respuesta escrita: '✅ #abcd …', '❌ #abcd', o sí/no (respondiendo a la pieza o si hay una sola)."""
    if auto_approval.handle_text(ctx, m):   # "pausa auto", "estado auto" o ❌ a una pieza publicada en automático
        return 0
    text = str(m.get("text") or "").strip()
    pending = pending_jobs(ctx)
    cmd = text.lower().strip(" /.!¡¿?")
    if cmd in SHOW_CMDS:
        _resend_buttons(ctx, http, base, pending)
        return 0
    if cmd in GUIDE_CMDS:
        _say(http, base, ctx, GUIDE_TEXT, keyboard(pending))
        return 0
    if cmd in REOPEN_CMDS:
        _reopen_expired(ctx, http, base)
        return 0
    cap = CAPTION_RE.match(text) or CAPTION_FB_RE.match(text)
    if cap:
        _fix_caption(ctx, http, base, cap.group(1).lower(), apply_fb=bool(CAPTION_FB_RE.match(text)))
        return 0
    action = ""
    reason = ""
    job: Job | None = None
    why = REASON_RE.match(text)
    if why:   # motivo de un rechazo ya hecho
        job = next((j for j in ctx.state.jobs.values() if code(j) == why.group(2).lower() and j.approval_token), None)
        if job is not None and job.approval == "REJECTED":
            feedback.change_reason(ctx.state, job, feedback.parse_reason(text))
            _say(http, base, ctx, f"Anotado: {job.reject_reason or 'otro motivo'}. Lo tengo en cuenta para las próximas.",
                 keyboard(pending))
        return 0
    if FORGET_RE.match(text):
        from .. import learning
        learning.forget(ctx)
        _say(http, base, ctx, "🧽 Listo: borré lo aprendido de tus rechazos (temas, medios y notas de estilo).",
             keyboard(pending))
        return 0
    note = ""
    hit = CODE_RE.match(text)
    if hit:
        action = "ap" if hit.group(1) == "✅" else "rj"
        reason = feedback.parse_reason(hit.group(3) or "")
        note = (hit.group(3) or "").strip(" :,.-")
        job = next((j for j in ctx.state.jobs.values() if code(j) == hit.group(2).lower() and j.approval_token), None)
    else:
        first, _, rest = text.lower().strip(" .!¡").partition(" ")
        word = text.lower().strip(" .!¡") if text.lower().strip(" .!¡") in YES | NO else first.strip(",.")
        whole = text.lower().strip(" .!¡") in YES | NO
        # "no, foto mala" vale como rechazo con motivo; "no sé" u otras frases no son una decisión
        if word in YES and whole or word in NO and (whole or feedback.parse_reason(rest)):
            action = "ap" if word in YES else "rj"
            reason = "" if whole else feedback.parse_reason(rest)
            note = "" if whole else rest.strip(" :,.-")
            reply_to = (m.get("reply_to_message") or {}).get("message_id")
            if reply_to:
                job = next((j for j in ctx.state.jobs.values() if j.approval_msg_id == reply_to), None)
            elif len(pending) == 1:
                job = pending[0]
            else:
                _say(http, base, ctx, "Hay varias piezas esperando: tocá ✅ o ❌ en el teclado, o respondé sí / no "
                                      "deslizando sobre la pieza.", keyboard(pending))
                return 0
    if not action:
        done = _note_on_rejected(ctx, http, base, m, text)
        if pending and text and not (m.get("reply_to_message") or {}) and _just_rejected(ctx) is None:
            _resend_buttons(ctx, http, base, pending)   # escribís algo y hay piezas esperando: reaparecen los botones
        return done
    if job is None:
        _say(http, base, ctx, STATUS_TEXT["GONE"], keyboard(pending))
        return 0
    if job.approval != "PENDING":
        status = job.approval if job.approval in STATUS_TEXT else "GONE"
        if job.approval in ("", "DRY"):
            status = "APPROVED_DRY" if action == "ap" else "REJECTED"   # práctica en DRY_RUN
        _edit_status(ctx, job.approval_msg_id, status, http=http, markup=keyboard(pending))
        return 0
    job.approval = "APPROVED" if action == "ap" else "REJECTED"
    job.approval_decided_at = iso(ctx.now)
    if job.approval == "APPROVED":
        grant_publish_window(ctx, job)
    job.reject_reason = reason
    job.reject_note = note if job.approval == "REJECTED" else ""
    feedback.record(ctx.state, job)
    if job.approval == "REJECTED":
        from ..pillars import fotos_tg as _ft
        _ft.rejected_note(ctx, job)
    log.info("pieza %s: %s por mensaje%s", job.dedupe_key, job.approval, f" ({reason})" if reason else "")
    # al rechazar sin motivo, se ofrece elegir uno (opcional): así el bot aprende qué imágenes no gustan
    ask = job.approval == "REJECTED" and not reason
    _edit_status(ctx, job.approval_msg_id, job.approval, http=http,
                 markup=reason_keyboard(job) if ask else keyboard(pending_jobs(ctx)))
    return 1


def _note_on_rejected(ctx: Context, http: httpx.Client, base: str, m: dict[str, Any], text: str) -> int:
    """Texto libre respondiendo a una pieza rechazada (o a su aviso): es el porqué, el bot lo anota y aprende."""
    reply_to = (m.get("reply_to_message") or {}).get("message_id")
    if not text:
        return 0
    if reply_to:
        job = next((j for j in ctx.state.jobs.values() if j.approval == "REJECTED" and j.approval_msg_id == reply_to),
                   None)
    else:
        job = _just_rejected(ctx)   # texto suelto justo después de un ❌: es sobre esa pieza
    if job is None:
        return 0
    from ..pillars.pedido import is_redo_request
    if (job.data or {}).get("pedido") and is_redo_request(text) and job.reject_note != text[:300]:
        # "armá la lista", "falta un cuarto jugador", "más corto": se rehace el pedido con esa indicación y, si
        # pide sumar datos, el bot los busca en medios paraguayos (sin inventar nada)
        job.reject_note = text[:300]
        ctx.stats.setdefault("pedidos_rehacer", []).append((job.dedupe_key, text[:300]))
        return 0
    reason = feedback.parse_reason(text)
    if reason and reason != job.reject_reason:
        feedback.change_reason(ctx.state, job, reason)
    job.reject_note = text[:300]
    _say(http, base, ctx, f"Anotado ({job.reject_reason or 'otro motivo'}): lo tengo en cuenta para las próximas.",
         keyboard(pending_jobs(ctx)))
    return 0


def _just_rejected(ctx: Context, minutes: float = 30) -> Job | None:
    """La última pieza rechazada en los últimos `minutes` (para tomar un texto suelto como su motivo)."""
    from datetime import timedelta as _td
    best: Job | None = None
    for j in ctx.state.jobs.values():
        at = parse_iso(j.approval_decided_at)
        if j.approval != "REJECTED" or at is None or ctx.now - at > _td(minutes=minutes):
            continue
        if best is None or at > (parse_iso(best.approval_decided_at) or at):
            best = j
    return best


def _fix_caption(ctx: Context, http: httpx.Client, base: str, c: str, apply_fb: bool) -> None:
    """«caption #abcd»: arma la caption corregida de una pieza ya publicada (créditos en una línea, hashtags con tildes).
    Instagram no deja editar el texto por API: se manda para pegarlo a mano. En Facebook se cambia con «✅ caption #abcd»."""
    from ..publish.caption import normalize_caption
    job = next((j for j in ctx.state.jobs.values() if code(j) == c and j.approval_token), None)
    pending = pending_jobs(ctx)
    if job is None or not job.ig_media_id and not job.fb_post_id:
        _say(http, base, ctx, f"No encuentro una pieza publicada con el código #{c}.", keyboard(pending))
        return
    fixed_ig = normalize_caption(job.caption_ig)
    fixed_fb = normalize_caption(job.caption_fb, limit=60000) if job.caption_fb else ""
    if apply_fb:
        if not job.fb_post_id or ctx.fb is None or not fixed_fb:
            _say(http, base, ctx, "Esa pieza no tiene un post de Facebook que pueda corregir.", keyboard(pending))
            return
        try:
            ctx.fb.update_message(job.fb_post_id, fixed_fb)
        except Exception as exc:  # noqa: BLE001 - la API puede negarse (permisos, post viejo): se avisa
            _say(http, base, ctx, f"⚠️ No pude corregir el post de Facebook: {str(exc)[:200]}", keyboard(pending))
            return
        job.caption_fb = fixed_fb
        _say(http, base, ctx, f"✅ Corregí la caption del post de Facebook de #{c}.", keyboard(pending))
        return
    job.caption_ig = fixed_ig
    lines = [f"📝 Caption corregida de #{c} ({job.title[:50]}). Instagram no deja editar el texto de un post ya "
             "publicado por API: copiala y pegala en la app (⋯ → Editar).", "", fixed_ig]
    markup: dict[str, object] = keyboard(pending)
    if job.fb_post_id and fixed_fb:
        lines += ["", "El post de Facebook lo puedo corregir yo: tocá «✅ caption #" + c + "»."]
        markup = {"keyboard": [[{"text": f"✅ caption #{c}"}]], "resize_keyboard": True, "one_time_keyboard": True}
    _say(http, base, ctx, "\n".join(lines)[:4000], markup)


def _say(http: httpx.Client, base: str, ctx: Context, text: str, markup: dict[str, object]) -> None:
    with contextlib.suppress(httpx.HTTPError):
        http.post(f"{base}/sendMessage", json={"chat_id": ctx.settings.secret("TELEGRAM_CHAT_ID"), "text": text,
                                               "reply_markup": markup})


def _answer(ctx: Context, http: httpx.Client, base: str, cq_id: str, text: str) -> None:
    with contextlib.suppress(httpx.HTTPError):
        http.post(f"{base}/answerCallbackQuery", json={"callback_query_id": cq_id, "text": text[:190]})


def notify(ctx: Context, message_id: Any, text: str) -> None:
    """Respuesta al mensaje de la pieza (sin tocar botones): por ejemplo, cuando ya se publicó."""
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    chat = ctx.settings.secret("TELEGRAM_CHAT_ID")
    if not message_id or not token or not chat:
        return
    try:
        ctx.notifier.client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                 json={"chat_id": chat, "text": text, "reply_to_message_id": message_id})
    except httpx.HTTPError as exc:
        log.info("telegram (aviso de publicación): %s", type(exc).__name__)


def _edit_status(ctx: Context, message_id: Any, status: str, http: httpx.Client | None = None,
                 markup: dict[str, object] | None = None) -> None:
    """Quita los botones del mensaje, responde con el resultado y actualiza el teclado de respuesta."""
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    chat = ctx.settings.secret("TELEGRAM_CHAT_ID")
    if not message_id or not token or not chat:
        return
    client = http or ctx.notifier.client
    base = f"https://api.telegram.org/bot{token}"
    try:
        client.post(f"{base}/editMessageReplyMarkup", json={"chat_id": chat, "message_id": message_id,
                                                            "reply_markup": {"inline_keyboard": []}})
        body: dict[str, Any] = {"chat_id": chat, "text": STATUS_TEXT[status], "reply_to_message_id": message_id}
        body["reply_markup"] = markup if markup is not None else keyboard(pending_jobs(ctx))
        client.post(f"{base}/sendMessage", json=body)
    except httpx.HTTPError as exc:
        log.info("telegram (estado de aprobación): %s", type(exc).__name__)
