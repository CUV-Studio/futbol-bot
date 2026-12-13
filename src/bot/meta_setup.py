"""Alta del token de Meta sin usuario del sistema (workflow meta-setup) y chequeo del token.

Flujo de ``meta-setup``:
1. Token de usuario corto (Graph API Explorer) -> token de usuario de larga duración (~60 días).
2. Con ese token se pide /me/accounts: el token de Página que devuelve NO caduca.
3. Se buscan FB_PAGE_ID e IG_USER_ID de la Página indicada (META_PAGE_NAME).
4. Los valores se envían SOLO por Telegram al chat privado. En los logs (repo público) no aparecen:
   cada valor sensible se enmascara con ``::add-mask::`` apenas se recibe y nunca se imprime.
"""

from __future__ import annotations

import logging
import os
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .publish.errors import MetaError
from .publish.graph import GraphClient

log = logging.getLogger(__name__)

REQUIRED_SCOPES = {
    "ig": {"instagram_basic", "instagram_content_publish", "pages_read_engagement", "pages_show_list"},
    "fb": {"pages_manage_posts", "pages_read_engagement", "pages_show_list"},
}
WARN_DAYS = 14


class SetupError(RuntimeError):
    """Error con mensaje apto para logs públicos (sin valores sensibles)."""


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(text.lower().split())


def make_masker(env: dict[str, str], emit: Callable[[str], None] = print) -> Callable[[str], None]:
    """Devuelve una función que registra un valor como secreto en GitHub Actions (solo dentro de Actions)."""
    in_actions = env.get("GITHUB_ACTIONS", "").lower() == "true"

    def add_mask(value: str) -> None:
        if in_actions and value:
            emit(f"::add-mask::{value}")

    return add_mask


@dataclass
class TokenInfo:
    valid: bool
    expires_at: datetime | None          # None = no caduca
    data_access_expires_at: datetime | None
    scopes: set[str] = field(default_factory=set)
    token_type: str = ""
    error: str = ""

    def problems(self, now: datetime, targets: set[str]) -> list[str]:
        out: list[str] = []
        if not self.valid:
            out.append("el token NO es válido" + (f" ({self.error})" if self.error else ""))
            return out
        needed: set[str] = set().union(*(REQUIRED_SCOPES[t] for t in targets if t in REQUIRED_SCOPES))
        if missing := sorted(needed - self.scopes):
            out.append("faltan permisos: " + ", ".join(missing))
        for label, when in (("el token vence", self.expires_at), ("el acceso a datos vence", self.data_access_expires_at)):
            if when is not None and when - now < timedelta(days=WARN_DAYS):
                out.append(f"{label} en {max(0, (when - now).days)} días ({when:%d/%m/%Y})")
        return out

    def summary(self) -> str:
        exp = "nunca" if self.expires_at is None else f"{self.expires_at:%d/%m/%Y}"
        data = "sin fecha" if self.data_access_expires_at is None else f"{self.data_access_expires_at:%d/%m/%Y}"
        return f"tipo {self.token_type or '?'} · vence: {exp} · acceso a datos hasta: {data}"


def _ts(value: Any) -> datetime | None:
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(n, tz=UTC) if n > 0 else None


def inspect_token(graph: GraphClient, token: str, app_id: str = "", app_secret: str = "") -> TokenInfo:
    """Consulta /debug_token. Usa el token de app (id|secret) si está, si no el propio token."""
    access = f"{app_id}|{app_secret}" if app_id and app_secret else token
    try:
        data = graph.get("debug_token", {"input_token": token}, token=access, context="debug_token").get("data", {})
    except MetaError as exc:
        return TokenInfo(False, None, None, error=f"código {exc.code}")
    return TokenInfo(
        valid=bool(data.get("is_valid", False)),
        expires_at=_ts(data.get("expires_at")),
        data_access_expires_at=_ts(data.get("data_access_expires_at")),
        scopes={str(s) for s in data.get("scopes", []) or []},
        token_type=str(data.get("type", "")),
        error=str((data.get("error") or {}).get("message", ""))[:120] if not data.get("is_valid") else "",
    )


def telegram_send(token: str, chat_id: str, text: str, client: httpx.Client) -> bool:
    """Envío directo (sin pasar por logs ni por el enmascarador del Notifier)."""
    if not token or not chat_id:
        return False
    try:
        r = client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True},
        )
    except httpx.HTTPError as exc:
        log.warning("telegram no disponible: %s", type(exc).__name__)
        return False
    if r.status_code != 200:
        log.warning("telegram respondió %s", r.status_code)
        return False
    return True


@dataclass
class SetupResult:
    page_id: str
    page_name: str
    page_token: str
    ig_user_id: str
    ig_username: str
    info: TokenInfo


def discover(
    env: dict[str, str],
    graph: GraphClient,
    add_mask: Callable[[str], None],
) -> SetupResult:
    app_id = env.get("META_APP_ID", "").strip()
    app_secret = env.get("META_APP_SECRET", "").strip()
    short = env.get("META_SHORT_TOKEN", "").strip()
    page_name = env.get("META_PAGE_NAME", "").strip() or "Cancha Sur"
    for v in (app_id, app_secret, short):
        add_mask(v)
    missing = [n for n, v in (("META_APP_ID", app_id), ("META_APP_SECRET", app_secret), ("META_SHORT_TOKEN", short)) if not v]
    if missing:
        raise SetupError("Faltan secretos: " + ", ".join(missing))

    # 1) token corto -> token de usuario de larga duración
    try:
        ex = graph.get("oauth/access_token", {
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short,
        }, token=short, context="exchange")
    except MetaError as exc:
        raise SetupError(f"Meta rechazó el canje del token corto (código {exc.code}). Generá uno nuevo en el "
                         "Graph API Explorer con la misma app y volvé a intentar.") from exc
    long_user = str(ex.get("access_token", ""))
    add_mask(long_user)
    if not long_user:
        raise SetupError("Meta no devolvió el token de larga duración")

    # 2) Páginas del usuario (con token de Página, que no caduca al venir de un token largo)
    pages: list[dict[str, Any]] = []
    params: dict[str, Any] = {"fields": "id,name,access_token,instagram_business_account{id,username}", "limit": 100}
    try:
        body = graph.get("me/accounts", params, token=long_user, context="me/accounts")
    except MetaError as exc:
        raise SetupError(f"No se pudieron leer las Páginas (código {exc.code}). ¿Diste pages_show_list?") from exc
    pages.extend(body.get("data", []) or [])
    for p in pages:
        add_mask(str(p.get("access_token", "")))

    target = next((p for p in pages if _norm(str(p.get("name", ""))) == _norm(page_name)), None)
    if target is None:
        names = ", ".join(sorted(str(p.get("name", "?")) for p in pages)) or "ninguna"
        raise SetupError(f"No encontré la Página «{page_name}». Páginas visibles con ese token: {names}. "
                         "Revisá META_PAGE_NAME o que hayas elegido esa Página al dar permisos.")
    page_id = str(target["id"])
    page_token = str(target.get("access_token", ""))
    if not page_token:
        raise SetupError("Meta no devolvió el token de la Página (¿te falta un rol de admin en la Página?)")

    # 3) Cuenta de Instagram conectada a la Página
    iga = target.get("instagram_business_account") or {}
    if not iga.get("id"):
        try:
            extra = graph.get(page_id, {"fields": "instagram_business_account{id,username}"}, token=page_token,
                              context="page ig")
            iga = extra.get("instagram_business_account") or {}
        except MetaError:
            iga = {}

    info = inspect_token(graph, page_token, app_id, app_secret)
    return SetupResult(page_id, str(target.get("name", page_name)), page_token,
                       str(iga.get("id", "")), str(iga.get("username", "")), info)


def build_message(res: SetupResult, now: datetime, targets: set[str]) -> str:
    ig = (f"{res.ig_user_id} (@{res.ig_username})" if res.ig_username else res.ig_user_id) if res.ig_user_id else \
        "NO encontrada: conectá la cuenta profesional de Instagram a la Página y repetí."
    problems = res.info.problems(now, targets)
    lines = [
        "🔐 meta-setup: valores para GitHub (Settings > Secrets and variables > Actions > Secrets)",
        f"Página: {res.page_name}",
        "",
        f"FB_PAGE_ID = {res.page_id}",
        f"IG_USER_ID = {ig}",
        "META_ACCESS_TOKEN =",
        res.page_token,
        "",
        f"Token: {res.info.summary()}",
    ]
    if problems:
        lines.append("⚠️ " + "; ".join(problems))
    lines += [
        "",
        "Después de cargarlos: borrá este mensaje y el secreto META_SHORT_TOKEN.",
    ]
    return "\n".join(lines)


def run_meta_setup(
    env: dict[str, str] | None = None,
    *,
    http: httpx.Client | None = None,
    emit: Callable[[str], None] = print,
    now: datetime | None = None,
) -> int:
    env = dict(os.environ if env is None else env)
    add_mask = make_masker(env, emit)
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        add_mask(env.get(name, ""))
    tg_token, tg_chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not (tg_token and tg_chat):
        emit("ERROR: faltan TELEGRAM_BOT_TOKEN y/o TELEGRAM_CHAT_ID; los valores solo se envían por Telegram.")
        return 1
    client = http or httpx.Client(timeout=30)
    graph = GraphClient("", env.get("META_GRAPH_VERSION") or "v24.0", client=client, backoff=(2, 5))
    targets = {t.strip() for t in env.get("PUBLISH_TARGETS", "ig,fb").split(",") if t.strip()}
    now = now or datetime.now(UTC)
    try:
        res = discover(env, graph, add_mask)
    except SetupError as exc:
        emit(f"ERROR: {exc}")
        telegram_send(tg_token, tg_chat, f"🚨 meta-setup falló: {exc}", client)
        return 1
    for v in (res.page_id, res.ig_user_id):
        add_mask(v)
    if not telegram_send(tg_token, tg_chat, build_message(res, now, targets), client):
        emit("ERROR: no se pudo enviar el resultado por Telegram (revisá TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID "
             "y que le hayas escrito /start al bot).")
        return 1
    emit("OK: valores enviados por Telegram. Página encontrada"
         + ("" if res.ig_user_id else "; ATENCIÓN: sin cuenta de Instagram conectada")
         + ("; ATENCIÓN: revisá el aviso del token" if res.info.problems(now, targets) else "") + ".")
    return 0 if res.ig_user_id or "ig" not in targets else 2


def check_assets(
    graph: GraphClient, env: dict[str, str], targets: set[str], emit: Callable[[str], None]
) -> list[str]:
    """Comprueba que la Página y la cuenta de IG respondan con el token (sin imprimir IDs ni tokens)."""
    problems: list[str] = []
    page_id, ig_id = env.get("FB_PAGE_ID", "").strip(), env.get("IG_USER_ID", "").strip()
    if "fb" in targets or page_id:
        if not page_id:
            problems.append("falta FB_PAGE_ID")
        else:
            try:
                page = graph.get(page_id, {"fields": "name,instagram_business_account"}, context="page")
                emit(f"Página OK: {page.get('name', '?')}")
                linked = str((page.get("instagram_business_account") or {}).get("id", ""))
                if ig_id and linked and linked != ig_id:
                    problems.append("IG_USER_ID no coincide con la cuenta de Instagram conectada a la Página")
            except MetaError as exc:
                problems.append(f"la Página no responde (código {exc.code}: {exc.message[:120]})")
    if "ig" in targets or ig_id:
        if not ig_id:
            problems.append("falta IG_USER_ID")
        else:
            try:
                ig = graph.get(ig_id, {"fields": "username"}, context="ig")
                emit(f"Instagram OK: @{ig.get('username', '?')}")
            except MetaError as exc:
                problems.append(f"la cuenta de Instagram no responde (código {exc.code}: {exc.message[:120]})")
            try:
                lim = graph.get(f"{ig_id}/content_publishing_limit", {"fields": "quota_usage,config"},
                                context="ig limit")
                data = (lim.get("data") or [{}])[0]
                emit(f"Cupo de publicación IG: usado {data.get('quota_usage', '?')} de "
                     f"{(data.get('config') or {}).get('quota_total', '?')} en 24 h")
            except MetaError as exc:
                problems.append(f"no se puede consultar el cupo de publicación de IG (código {exc.code}: "
                                f"{exc.message[:120]})")
    return problems


def run_token_check(
    env: dict[str, str] | None = None,
    *,
    http: httpx.Client | None = None,
    emit: Callable[[str], None] = print,
    now: datetime | None = None,
    report_ok: bool = True,
) -> int:
    """Chequeo semanal: avisa por Telegram si el token es inválido, le faltan permisos o vence pronto."""
    env = dict(os.environ if env is None else env)
    token = env.get("META_ACCESS_TOKEN", "") or env.get("META_SYSTEM_USER_TOKEN", "")
    client = http or httpx.Client(timeout=30)
    tg_token, tg_chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not token:
        emit("Sin META_ACCESS_TOKEN: nada que verificar.")
        return 0
    graph = GraphClient(token, env.get("META_GRAPH_VERSION") or "v24.0", client=client, backoff=(2, 5))
    info = inspect_token(graph, token, env.get("META_APP_ID", ""), env.get("META_APP_SECRET", ""))
    targets = {t.strip() for t in env.get("PUBLISH_TARGETS", "ig,fb").split(",") if t.strip()}
    problems = info.problems(now or datetime.now(UTC), targets)
    problems += check_assets(graph, env, targets, emit)
    if problems:
        text = ("🚨 Token de Meta: " + "; ".join(problems) +
                ".\nSolución: sacá un token corto nuevo en el Graph API Explorer, actualizá META_SHORT_TOKEN y "
                "corré el workflow meta-setup.")
        telegram_send(tg_token, tg_chat, text, client)
        emit("PROBLEMA: " + "; ".join(problems))
        return 1
    if report_ok:
        telegram_send(tg_token, tg_chat, "✅ Conexión con Meta OK (Página e Instagram responden) · "
                      + info.summary(), client)
    emit("Token OK · " + info.summary())
    return 0
