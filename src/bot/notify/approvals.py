"""Modo aprobación (PUBLISH_MODE=approval): cada pieza llega a Telegram con botones Aprobar / Rechazar
y solo se publica lo aprobado.

GitHub Actions no puede recibir webhooks, así que en cada run (cada 15 min) se leen los botones tocados
con getUpdates (polling, gratis). El estado vive en la rama bot-state:
- Job.approval: "" (sin pedir) | PENDING | APPROVED | REJECTED | EXPIRED
- State.tg_update_offset: último update de Telegram procesado (no se procesa dos veces).
Seguridad: solo se aceptan botones tocados desde TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from ..clock import iso, parse_iso
from ..state.models import TERMINAL, Job

if TYPE_CHECKING:
    from ..context import Context

log = logging.getLogger(__name__)

STATUS_TEXT = {
    "APPROVED": "✅ Aprobada: se publica en la próxima corrida (≈15 min).",
    "APPROVED_DRY": "✅ Aprobada (simulación: DRY_RUN está activo, no se publica nada).",
    "REJECTED": "❌ Rechazada: no se publica.",
    "EXPIRED": "⌛ Venció sin respuesta: no se publica.",
    "GONE": "Esta pieza ya no está disponible.",
}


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
    sent = parse_iso(job.approval_sent_at) or ctx.now
    limit = sent + timedelta(hours=float(cfg(ctx).get("ttl_hours", 12)))
    exp = parse_iso(job.expires_at)
    return min(limit, exp) if exp else limit


def request(ctx: Context, job: Job, *, dry: bool = False) -> bool:
    """Manda la vista previa con botones. Una sola vez por pieza."""
    n = len(job.local_files)
    tok = approval_token(job)
    header = f"{'🧪 ' if dry else '🗳️ '}¿Publicamos? · {job.pillar}: {job.title} ({n} {'slide' if n == 1 else 'slides'})"
    link = str((job.data or {}).get("link", ""))
    if link:
        header += f"\nFuente: {link}"
    if dry:
        header += "\nSimulación: con DRY_RUN activo no se publica nada; los botones son de práctica."
    else:
        header += f"\nSi no respondés antes de las {deadline_hhmm(ctx, job)} (hora PY), no se publica."
    buttons = [[{"text": "✅ Aprobar", "callback_data": f"ap:{tok}"}, {"text": "❌ Rechazar", "callback_data": f"rj:{tok}"}]]
    msg_id = ctx.notifier.send_preview(job.local_files, header, job.caption_ig, buttons=buttons)
    job.approval_token = tok
    job.approval_msg_id = msg_id
    if not dry:
        job.approval = "PENDING"
        job.approval_sent_at = iso(ctx.now)
        ctx.state.daily.approvals_sent = int(getattr(ctx.state.daily, "approvals_sent", 0) or 0) + 1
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
                                                   "allowed_updates": '["callback_query"]'})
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
            status = job.approval
            applied += 1
        _answer(ctx, http, base, str(cq.get("id", "")), STATUS_TEXT[status].split(":")[0])
        _edit_status(ctx, msg.get("message_id"), status, http=http)
    return applied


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


def _edit_status(ctx: Context, message_id: Any, status: str, http: httpx.Client | None = None) -> None:
    """Quita los botones del mensaje y le agrega el resultado al final."""
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    chat = ctx.settings.secret("TELEGRAM_CHAT_ID")
    if not message_id or not token or not chat:
        return
    client = http or ctx.notifier.client
    base = f"https://api.telegram.org/bot{token}"
    try:
        client.post(f"{base}/editMessageReplyMarkup", json={"chat_id": chat, "message_id": message_id,
                                                            "reply_markup": {"inline_keyboard": []}})
        client.post(f"{base}/sendMessage", json={"chat_id": chat, "text": STATUS_TEXT[status],
                                                 "reply_to_message_id": message_id, "disable_notification": True})
    except httpx.HTTPError as exc:
        log.info("telegram (estado de aprobación): %s", type(exc).__name__)
