"""Tareas diarias (workflow maintenance.yml): token, limpieza de medios, poda y collabs."""

from __future__ import annotations

import logging
from datetime import timedelta

import httpx

from .clock import iso, parse_iso
from .context import Context
from .publish.errors import MetaError
from .publish.graph import GraphClient

log = logging.getLogger(__name__)

def token_check(ctx: Context) -> None:
    """Chequeo diario silencioso: solo avisa (con anti-spam) si hay un problema con el token."""
    from .meta_setup import inspect_token

    s = ctx.settings
    token = s.meta_token
    if not token:
        return
    g = GraphClient(token, str(s.get("meta", "graph_version", "v24.0")))
    info = inspect_token(g, token, s.secret("META_APP_ID"), s.secret("META_APP_SECRET"))
    problems = info.problems(ctx.now, s.publish_targets)
    if problems:
        ctx.notifier.send("CRITICAL", "Token de Meta: " + "; ".join(problems) + ". Corré el workflow meta-setup "
                          "con un token corto nuevo.", state=ctx.state, alert_key="token_check", now=ctx.now)
    else:
        log.info("token de Meta OK (%s)", info.summary())


def collab_check(ctx: Context) -> None:
    if ctx.ig is None:
        return
    now = ctx.now
    recent = [
        r for r in ctx.store.read_published()
        if r.get("collaborators") and r.get("ig_media_id")
        and (t := parse_iso(r.get("published_at"))) is not None and now - t < timedelta(hours=72)
    ]
    old_pending, old_total, pending_now = 0, 0, 0
    for r in recent:
        try:
            items = ctx.ig.collaborator_status(str(r["ig_media_id"]))
        except MetaError:
            continue
        pend = any(str(i.get("invite_status", "")).lower() == "pending" for i in items)
        pending_now += int(pend)
        t = parse_iso(r.get("published_at"))
        if t is not None and now - t > timedelta(hours=48):
            old_total += 1
            old_pending += int(pend)
    ctx.state.collab_pending = pending_now
    if old_total and old_pending / old_total > 0.8:
        ctx.notifier.send("WARN", f"{old_pending}/{old_total} invitaciones de colaboración siguen pendientes tras "
                          "48 h. Revisá que la cuenta invitada acepte invitaciones (y aceptalas a mano).",
                          state=ctx.state, alert_key="collab_pending", now=now)


def run_maintenance(ctx: Context) -> None:
    token_check(ctx)
    keep_days = int(ctx.settings.get("media", "retention_days", 7))
    if ctx.media is not None and not ctx.settings.dry_run:
        try:
            ctx.media.cleanup(ctx.now - timedelta(days=keep_days))
        except Exception as exc:  # noqa: BLE001
            ctx.notifier.send("WARN", f"Limpieza de Cloudinary falló: {exc}", state=ctx.state,
                              alert_key="media_cleanup", now=ctx.now)
    ctx.store.prune(ctx.now, int(ctx.settings.get("state", "published_archive_days", 90)))
    if hasattr(ctx.store, "prune_ai_usage"):
        from .ai.usage import KEEP_DAYS
        ctx.store.prune_ai_usage(ctx.now, int(ctx.settings.get("ai", "gasto_dias", KEEP_DAYS)))
    topic_days = int(ctx.settings.get("state", "topics_keep_days", 365))
    cutoff = (ctx.clock.today_local() - timedelta(days=topic_days)).isoformat()
    ctx.state.topics = {k: v for k, v in ctx.state.topics.items() if v >= cutoff}
    ctx.state.entities = {k: v for k, v in ctx.state.entities.items() if v >= cutoff}
    collab_check(ctx)
    ctx.state.task("maintenance").last_done_date_py = ctx.today_py
    ctx.state.updated_at = iso(ctx.now)


def check_workflows(ctx: Context, repo: str, token: str) -> None:
    """Verifica que bot.yml siga activo (GitHub lo desactiva tras 60 días sin actividad en repos públicos)."""
    r = httpx.get(
        f"https://api.github.com/repos/{repo}/actions/workflows",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=20,
    )
    if r.status_code != 200:
        ctx.notifier.send("WARN", f"No se pudo consultar los workflows ({r.status_code}).", state=ctx.state,
                          alert_key="wf_check", now=ctx.now)
        return
    for wf in r.json().get("workflows", []):
        if wf.get("path", "").endswith("/bot.yml") and wf.get("state") != "active":
            ctx.notifier.send("CRITICAL", f"El workflow bot.yml está '{wf.get('state')}'. Reactivalo en Actions.",
                              state=ctx.state, alert_key="wf_inactive", now=ctx.now)
