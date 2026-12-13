"""Tareas diarias (workflow maintenance.yml): token, limpieza de medios, poda y collabs."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import httpx

from .clock import iso, parse_iso
from .context import Context
from .publish.errors import MetaError
from .publish.graph import GraphClient

log = logging.getLogger(__name__)

IG_SCOPES = {"instagram_basic", "instagram_content_publish", "pages_read_engagement"}
FB_SCOPES = {"pages_manage_posts", "pages_read_engagement", "pages_show_list"}


def token_check(ctx: Context) -> None:
    s = ctx.settings
    token = s.secret("META_SYSTEM_USER_TOKEN")
    if not token:
        return
    g = GraphClient(token, str(s.get("meta", "graph_version", "v24.0")))
    try:
        data = g.get("debug_token", {"input_token": token}).get("data", {})
    except MetaError as exc:
        ctx.notifier.send("CRITICAL", f"No se pudo verificar el token de Meta: {exc}", state=ctx.state,
                          alert_key="token_check", now=ctx.now)
        return
    problems = []
    if not data.get("is_valid", False):
        problems.append("el token NO es válido")
    scopes = set(data.get("scopes", []))
    needed = (IG_SCOPES if "ig" in s.publish_targets else set()) | (FB_SCOPES if "fb" in s.publish_targets else set())
    if missing := sorted(needed - scopes):
        problems.append(f"faltan permisos: {', '.join(missing)}")
    exp = int(data.get("expires_at", 0) or 0)
    if exp:
        left = datetime.fromtimestamp(exp, tz=UTC) - ctx.now
        if left < timedelta(days=10):
            problems.append(f"vence en {left.days} días")
    if problems:
        ctx.notifier.send("CRITICAL", "Token de Meta: " + "; ".join(problems), state=ctx.state,
                          alert_key="token_check", now=ctx.now)
    else:
        log.info("token de Meta OK (scopes: %s)", sorted(scopes))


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
