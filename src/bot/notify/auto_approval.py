"""Aprobación mixta: algunos tipos de pieza se publican solos cuando venís aprobando casi todo de ese tipo.

APAGADA por defecto. Se prende con la variable APROBACION_MIXTA=true (GitHub → Settings → Variables) o con
`aprobacion_mixta.activa: true` en config/settings.yaml. No cambia PUBLISH_MODE: solo actúa en modo aprobación.

Reglas (configurables en settings.yaml → aprobacion_mixta):
- Solo los tipos de `tipos_auto` (desde el 15-dic: solo `resultado`, que se aprobó 9 de 9). Noticias, jornadas,
  relatos y pedidos del editor SIEMPRE piden ✅, aunque se los ponga en la lista.
- Un tipo pasa a automático si, de sus últimas `ventana` decisiones (10), aprobaste al menos `min_aprobadas_pct`
  (80 %), y en las últimas `sin_rechazo_texto_ultimas` (5) no hubo un rechazo por el texto.
- Como mucho `max_auto_por_dia` piezas automáticas por día.
- Vuelve a manual (todo pide ✅) si escribís "pausa auto" o si respondés ❌ a una pieza publicada en automático.
  "reanudar auto" lo vuelve a habilitar y "estado auto" muestra cómo viene cada tipo.
"""

from __future__ import annotations

import contextlib
import logging
import re
from typing import TYPE_CHECKING, Any

import httpx

from ..clock import iso
from ..state.models import Job

if TYPE_CHECKING:
    from ..context import Context

log = logging.getLogger(__name__)

NUNCA_AUTO = {"noticia", "jornada", "pedido", "relato"}
PAUSA_RE = re.compile(r"^\s*(pausa|pausar|frenar|parar)\s+(el\s+)?auto(m[aá]tico)?\s*[.!]*$", re.I)
REANUDAR_RE = re.compile(r"^\s*(reanudar|activar|seguir)\s+(el\s+)?auto(m[aá]tico)?\s*[.!]*$", re.I)
ESTADO_RE = re.compile(r"^\s*estado\s+(del\s+)?auto(m[aá]tico)?\s*[?.!]*$", re.I)
CODE_RE = re.compile(r"^\s*(✅|❌)\s*#([0-9a-f]{4})", re.I)
NO_WORDS = {"no", "n", "❌", "👎", "rechazar", "rechazada", "rechazado"}


def tipo(pillar: str, data: dict[str, Any] | None) -> str:
    """Nombre legible del tipo de pieza (el que se usa en settings.yaml)."""
    d = data or {}
    if d.get("pedido"):
        return "pedido"
    from ..pillars.series import es_serie_fija
    if es_serie_fija(pillar, d):   # series fijas: siempre con ✅/❌, nunca en tipos_auto
        return str(d["serie"])
    if pillar == "HISTORIA_DATO":
        return {"dato": "dato_curioso", "relato": "relato"}.get(str(d.get("formato")), "historia")
    return {"NOTICIA": "noticia", "POST_PARTIDO": "resultado", "PREVIA": "previa", "AGENDA": "agenda",
            "JORNADA": "jornada", "LEGIONARIOS": "legionarios"}.get(pillar, pillar.lower())


def cfg(ctx: Context) -> dict[str, Any]:
    return dict(ctx.settings.section("aprobacion_mixta") or {})


def enabled(ctx: Context) -> bool:
    env = str(ctx.settings.env.get("APROBACION_MIXTA", "") or "").strip().lower()
    if env:
        return env in {"true", "1", "si", "sí", "on"}
    return bool(cfg(ctx).get("activa", False))


def store(ctx: Context) -> dict[str, Any]:
    st = ctx.state.auto_aprob
    st.setdefault("historial", {})    # tipo -> [{"key", "r": ok|no, "motivo", "at"}] (últimas 30)
    st.setdefault("pausado", "")      # motivo de la pausa ("" = no pausado)
    st.setdefault("hoy", {})          # {"dia": fecha PY, "n": publicadas en automático}
    return st


def sync(ctx: Context) -> None:
    """Anota las decisiones nuevas (✅/❌) de cada tipo. Idempotente: se puede llamar en cada corrida."""
    hist: dict[str, list[dict[str, Any]]] = store(ctx)["historial"]
    for job in ctx.state.jobs.values():
        if job.approval not in ("APPROVED", "REJECTED") or not job.approval_decided_at:
            continue
        rows = hist.setdefault(tipo(job.pillar, job.data), [])
        motivo = str(getattr(job, "reject_reason", "") or "")
        found = next((r for r in rows if r.get("key") == job.dedupe_key), None)
        if found is not None:
            found["motivo"] = motivo or found.get("motivo", "")   # el motivo puede llegar después del ❌
            continue
        rows.append({"key": job.dedupe_key, "r": "ok" if job.approval == "APPROVED" else "no", "motivo": motivo,
                     "at": job.approval_decided_at})
        rows.sort(key=lambda r: str(r.get("at", "")))
        del rows[:-30]


def stats(ctx: Context, t: str) -> tuple[int, int, bool]:
    """(aprobadas, decisiones, hubo_rechazo_por_texto_reciente) de las últimas `ventana` decisiones del tipo."""
    c = cfg(ctx)
    rows = store(ctx)["historial"].get(t, [])[-int(c.get("ventana", 10)):]
    recent = rows[-int(c.get("sin_rechazo_texto_ultimas", 5)):]
    texto = any(r.get("r") == "no" and r.get("motivo") == "texto" for r in recent)
    return sum(1 for r in rows if r.get("r") == "ok"), len(rows), texto


def qualifies(ctx: Context, t: str) -> bool:
    c = cfg(ctx)
    if t in NUNCA_AUTO or t not in [str(x) for x in c.get("tipos_auto", ["dato_curioso", "historia"]) or []]:
        return False
    ok, n, texto = stats(ctx, t)
    ventana = int(c.get("ventana", 10))
    return n >= ventana and ok * 100 >= float(c.get("min_aprobadas_pct", 80)) * n and not texto


def allows(ctx: Context, job: Job) -> bool:
    """¿Esta pieza puede publicarse sin pedir ✅? Solo en modo aprobación, con la función prendida."""
    if not enabled(ctx) or ctx.settings.dry_run:
        return False
    sync(ctx)
    st = store(ctx)
    if st["pausado"]:
        return False
    if not qualifies(ctx, tipo(job.pillar, job.data)):
        return False
    hoy = st["hoy"]
    if hoy.get("dia") != ctx.today_py:
        hoy.clear()
        hoy.update({"dia": ctx.today_py, "n": 0})
    return int(hoy.get("n", 0)) < int(cfg(ctx).get("max_auto_por_dia", 3))


def mark(ctx: Context, job: Job) -> None:
    from .approvals import approval_token

    job.approval = "AUTO"
    job.approval_token = approval_token(job)
    job.approval_decided_at = iso(ctx.now)
    st = store(ctx)
    st["hoy"]["n"] = int(st["hoy"].get("n", 0)) + 1
    log.info("%s: aprobación automática (%s)", job.dedupe_key, tipo(job.pillar, job.data))


def announce(ctx: Context, job: Job) -> None:
    """Aviso de lo publicado en automático, con la forma de frenarlo."""
    from .approvals import code

    text = (f"🤖 Publicada en automático · {tipo(job.pillar, job.data).replace('_', ' ')}: {job.title}\n"
            f"Instagram: {job.ig_status or '-'} · Facebook: {job.fb_status or '-'}\n"
            f"Si no te gustó, respondé ❌ #{code(job)} (o \"no\" a este mensaje) y vuelvo a pedirte ✅ en todo. "
            "Escribí \"pausa auto\" para frenarlo cuando quieras.")
    msg_id = _send(ctx, text)
    if msg_id:
        job.approval_msg_id = msg_id


def pause(ctx: Context, reason: str) -> None:
    store(ctx)["pausado"] = reason
    log.info("aprobación automática en pausa: %s", reason)


def status_text(ctx: Context) -> str:
    c = cfg(ctx)
    st = store(ctx)
    if not enabled(ctx):
        head = "Aprobación mixta: APAGADA (todo pide ✅). Se prende con la variable APROBACION_MIXTA=true (o activa: true en settings)."
    elif st["pausado"]:
        head = f"Aprobación mixta: EN PAUSA ({st['pausado']}). Escribí \"reanudar auto\" para volver."
    else:
        head = "Aprobación mixta: prendida."
    lines = [head]
    for t in [str(x) for x in c.get("tipos_auto", ["dato_curioso", "historia"]) or []]:
        ok, n, texto = stats(ctx, t)
        state = "automático" if enabled(ctx) and not st["pausado"] and qualifies(ctx, t) else "pide ✅"
        extra = " · hubo un rechazo por el texto" if texto else ""
        lines.append(f"  · {t.replace('_', ' ')}: {ok}/{n} aprobadas (necesita {int(c.get('ventana', 10))} "
                     f"decisiones y {int(c.get('min_aprobadas_pct', 80))} %) → {state}{extra}")
    lines.append("  · noticias, jornadas, relatos y pedidos: siempre piden ✅")
    return "\n".join(lines)


def handle_text(ctx: Context, m: dict[str, Any]) -> bool:
    """Mensajes de Telegram de esta función. True si el mensaje era para acá (no sigue al flujo normal)."""
    text = str(m.get("text") or "").strip()
    if not text:
        return False
    if PAUSA_RE.match(text):
        pause(ctx, "la pediste por Telegram")
        _send(ctx, "⏸️ Listo: todo vuelve a pedir ✅. Escribí \"reanudar auto\" cuando quieras retomarlo.")
        return True
    if REANUDAR_RE.match(text):
        store(ctx)["pausado"] = ""
        _send(ctx, "▶️ " + status_text(ctx))
        return True
    if ESTADO_RE.match(text):
        sync(ctx)
        _send(ctx, status_text(ctx))
        return True
    job: Job | None = None
    hit = CODE_RE.match(text)
    if hit:
        from .approvals import code

        job = next((j for j in ctx.state.jobs.values() if j.approval == "AUTO" and code(j) == hit.group(2).lower()),
                   None)
        rejected = hit.group(1) == "❌"
    else:
        reply_to = (m.get("reply_to_message") or {}).get("message_id")
        if reply_to and text.lower().strip(" .!¡") in NO_WORDS:
            job = next((j for j in ctx.state.jobs.values() if j.approval == "AUTO" and j.approval_msg_id == reply_to),
                       None)
        rejected = True
    if job is None:
        return False
    if not rejected:
        _send(ctx, "👍 Esa ya está publicada.")
        return True
    rows = store(ctx)["historial"].setdefault(tipo(job.pillar, job.data), [])
    rows.append({"key": job.dedupe_key, "r": "no", "motivo": "publicada en automático", "at": iso(ctx.now)})
    pause(ctx, f"rechazaste «{job.title[:40]}», publicada en automático")
    _send(ctx, "⏸️ Entendido: pausé el automático y todo vuelve a pedir ✅. La pieza ya está publicada: si querés, "
               "borrala desde la app de Instagram/Facebook. Escribí \"reanudar auto\" para retomarlo.")
    return True


def _send(ctx: Context, text: str) -> int | None:
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    chat = ctx.settings.secret("TELEGRAM_CHAT_ID")
    if not token or not chat:
        ctx.notifier.sent.append(("INFO", text))
        return None
    with contextlib.suppress(httpx.HTTPError, ValueError):
        r = ctx.notifier.client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                     json={"chat_id": chat, "text": text})
        return int(((r.json() or {}).get("result") or {}).get("message_id") or 0) or None
    return None
