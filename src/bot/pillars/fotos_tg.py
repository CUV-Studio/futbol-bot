"""Fotos que manda el editor por Telegram (pensado para el celular).

- Foto con pie "foto: olimpia | crédito: ABC Color" (o solo "olimpia | ABC Color") → se guarda en la rama
  bot-state, en fotos/olimpia/, con su .txt de crédito. Se usa en las piezas siguientes de ese equipo.
- Foto con pie "pedido: tema | dato | dato" → se guarda en la carpeta del pedido y se arma esa pieza con ella.
- Foto sin pie → el bot pregunta de qué equipo es; se responde (deslizando sobre la foto) "foto: olimpia".
Solo del chat autorizado (lo filtra approvals.poll), JPEG o PNG, hasta 10 MB. Nunca va a main.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..clock import iso, parse_iso
from ..context import Context
from . import pedido

log = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
PENDING_TTL_HOURS = 24
KEY_RE = re.compile(r"^\s*(fotos?|equipo|carpeta|cr[eé]dito|fuente|autor)\s*[:=]\s*(.+?)\s*$", re.I)


def parse_caption(text: str) -> tuple[str, str]:
    """'foto: olimpia | crédito: ABC Color' o 'olimpia | ABC Color' → (carpeta, crédito)."""
    folder, credit, loose = "", "", []
    for raw in re.split(r"[\n|]", text or ""):
        part = raw.strip()
        if not part:
            continue
        m = KEY_RE.match(part)
        if m:
            key = m.group(1).lower()
            if key.startswith(("foto", "equipo", "carpeta")):
                folder = m.group(2)
            else:
                credit = m.group(2)
        else:
            loose.append(part)
    if not folder and loose:
        folder = loose.pop(0)
    if not credit and loose:
        credit = loose.pop(0)
    credit = re.sub(r"^fotos?:\s*", "", credit, flags=re.I).strip()[:80]
    return (pedido.slug(folder, 60) if folder else ""), credit


def root(ctx: Context) -> Path:
    return ctx.store.root / "fotos"


def _file_of(m: dict[str, Any]) -> dict[str, Any] | None:
    if m.get("photo"):
        return dict(m["photo"][-1])   # la versión más grande
    doc = m.get("document") or {}
    if str(doc.get("mime_type", "")) in ("image/jpeg", "image/png"):
        return dict(doc)
    return None


def is_photo(m: dict[str, Any]) -> bool:
    return _file_of(m) is not None


def save(ctx: Context, file: dict[str, Any], folder: str, credit: str) -> Path:
    if int(file.get("file_size") or 0) > MAX_BYTES:
        raise ValueError("la foto pesa más de 10 MB")
    data = pedido._download(ctx, str(file.get("file_id", "")))
    if len(data) > MAX_BYTES:
        raise ValueError("la foto pesa más de 10 MB")
    if data[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    else:
        raise ValueError("solo acepto fotos JPEG o PNG")
    dest = root(ctx) / folder
    dest.mkdir(parents=True, exist_ok=True)
    stamp = ctx.clock.to_local(ctx.now).strftime("%Y%m%d-%H%M%S")
    uid = re.sub(r"[^A-Za-z0-9]", "", str(file.get("file_unique_id") or ""))[:8] or "tg"
    path = dest / f"{stamp}-{uid}{ext}"
    path.write_bytes(data)
    if credit:
        path.with_suffix(".txt").write_text(credit, encoding="utf-8")
    log.info("foto de Telegram guardada en fotos/%s/%s", folder, path.name)
    return path


def _saved_msg(folder: str, credit: str) -> str:
    who = (f"Crédito: {credit}." if credit else
           "Sin crédito: la tomo como foto tuya (si es de otro, mandala de nuevo con «crédito: …»).")
    return f"📷 Guardada para {folder}. {who} La uso en las próximas piezas de {folder}."


def handle(ctx: Context, messages: list[dict[str, Any]]) -> int:
    """Guarda las fotos recibidas. Un álbum comparte el pie de la primera foto. Devuelve cuántas guardó."""
    saved = 0
    captions: dict[str, str] = {m["media_group_id"]: str(m.get("caption") or "")
                                for m in messages if m.get("media_group_id") and m.get("caption")}
    pedidos: dict[str, tuple[dict[str, str], Any]] = {}
    for m in messages:
        file = _file_of(m)
        if file is None:
            continue
        caption = str(m.get("caption") or captions.get(str(m.get("media_group_id") or ""), ""))
        msg_id = m.get("message_id")
        if pedido.is_pedido(caption):
            req = pedido.parse_message(caption)
            folder = pedido.slug(req.get("fotos") or req.get("equipo") or req.get("tema") or "", 60)
            credit = ""
            for line in re.split(r"[\n|]", caption):
                km = KEY_RE.match(line)
                if km and not km.group(1).lower().startswith(("foto", "equipo", "carpeta")):
                    credit = km.group(2)[:80]
        else:
            folder, credit = parse_caption(caption)
            req = {}
        if not folder:
            ctx.state.fotos_pendientes[str(msg_id)] = {"file": file, "at": iso(ctx.now)}
            pedido._send(ctx, "📷 ¿De qué equipo o tema es esta foto? Respondé deslizando sobre la foto con: "
                              "foto: olimpia | crédito: ABC Color", msg_id)
            continue
        try:
            save(ctx, file, folder, credit)
        except Exception as exc:  # noqa: BLE001 - una foto rota no tumba el run
            pedido._send(ctx, f"⚠️ No pude guardar la foto: {str(exc)[:150]}.", msg_id)
            continue
        saved += 1
        if req:
            req["fotos"] = folder
            key = str(m.get("media_group_id") or msg_id)
            pedidos.setdefault(key, (req, msg_id))   # un álbum = un solo pedido
        elif not m.get("media_group_id") or caption:
            pedido._send(ctx, _saved_msg(folder, credit), msg_id)
    for req, msg_id in pedidos.values():
        ok, text = pedido.add(ctx, req, "telegram")
        pedido._send(ctx, f"{text}\n\n{pedido.AYUDA}" if pedido.needs_help(text) else text, msg_id,
                     pedido._keyboard(ctx))
    return saved


def handle_reply(ctx: Context, reply_to: Any, text: str) -> bool:
    """'foto: olimpia | crédito: X' respondiendo a una foto que llegó sin pie."""
    p = (ctx.state.fotos_pendientes or {}).get(str(reply_to))
    if p is None:
        return False
    folder, credit = parse_caption(text)
    if not folder:
        return False
    del ctx.state.fotos_pendientes[str(reply_to)]
    try:
        save(ctx, p["file"], folder, credit)
    except Exception as exc:  # noqa: BLE001
        pedido._send(ctx, f"⚠️ No pude guardar la foto: {str(exc)[:150]}.", reply_to)
        return True
    pedido._send(ctx, _saved_msg(folder, credit), reply_to)
    return True


def is_pending_reply(ctx: Context, m: dict[str, Any]) -> bool:
    reply_to = (m.get("reply_to_message") or {}).get("message_id")
    return bool(reply_to) and str(reply_to) in (ctx.state.fotos_pendientes or {})


def expire(ctx: Context) -> None:
    for k, p in list((ctx.state.fotos_pendientes or {}).items()):
        at = parse_iso(p.get("at"))
        if at is None or ctx.now - at > timedelta(hours=PENDING_TTL_HOURS):
            del ctx.state.fotos_pendientes[k]
