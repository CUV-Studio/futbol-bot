"""Carga de configuración: config/*.yaml + variables de entorno (GitHub Secrets / Variables)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("BOT_CONFIG_DIR", ROOT / "config"))
TEMPLATES_DIR = Path(os.environ.get("BOT_TEMPLATES_DIR", ROOT / "templates"))

SECRET_NAMES = [
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "THESPORTSDB_KEY",
    "API_FOOTBALL_KEY",
    "META_ACCESS_TOKEN",
    "META_SYSTEM_USER_TOKEN",
    "META_APP_SECRET",
    "META_SHORT_TOKEN",
    "CLOUDINARY_URL",
    "TELEGRAM_BOT_TOKEN",
    "HEARTBEAT_URL",
    "GH_SECRETS_PAT",
    "GITHUB_TOKEN",
]


class ConfigError(RuntimeError):
    pass


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def load_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{name} debe ser un mapa YAML")
    return data


@dataclass
class Settings:
    raw: dict[str, Any]
    leagues: list[dict[str, Any]]
    high_priority_teams: list[str]
    feeds: list[dict[str, Any]]
    historias: list[dict[str, Any]]
    relatos: list[dict[str, Any]] = field(default_factory=list)   # config/relatos.yaml
    paraguay: dict[str, Any] = field(default_factory=dict)   # config/paraguay.yaml (monitoreo del fútbol paraguayo)
    dry_run: bool = True
    paused: bool = False
    publish_targets: set[str] = field(default_factory=lambda: {"ig", "fb"})
    force_task: str = ""
    collaborators: list[str] = field(default_factory=list)
    collab_pillars: set[str] = field(default_factory=set)
    env: dict[str, str] = field(default_factory=dict)
    sports_provider: str = "auto"          # auto (API-Football Free si hay clave + TheSportsDB de respaldo) | espn | thesportsdb | apifootball | none
    llm_provider: str = "template"         # gemini (gratis) | claude | template (sin IA)
    media_host: str = "github"             # github (gratis, rama bot-media) | cloudinary

    # ---- acceso cómodo -------------------------------------------------
    def section(self, name: str) -> dict[str, Any]:
        value = self.raw.get(name, {})
        return value if isinstance(value, dict) else {}

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.section(section).get(key, default)

    def secret(self, name: str) -> str:
        return self.env.get(name, "")

    @property
    def meta_token(self) -> str:
        """Token para la Graph API: el de Página (META_ACCESS_TOKEN) o, si no hay, el de system user."""
        return self.env.get("META_ACCESS_TOKEN", "") or self.env.get("META_SYSTEM_USER_TOKEN", "")

    @property
    def timezone(self) -> str:
        return str(self.raw.get("timezone", "America/Asuncion"))

    def league(self, league_id: int) -> dict[str, Any] | None:
        for lg in self.leagues:
            if int(lg["id"]) == int(league_id):
                return lg
        return None

    def secret_values(self) -> list[str]:
        values = [self.env.get(n, "") for n in SECRET_NAMES]
        cl = self.env.get("CLOUDINARY_URL", "")
        if "@" in cl and ":" in cl:
            # también enmascara el api_secret suelto
            values.append(cl.split("://", 1)[-1].split("@", 1)[0].split(":", 1)[-1])
        return [v for v in values if v and len(v) >= 6]

    def missing_secrets(self) -> list[str]:
        needed: list[str] = []
        if self.sports_provider == "apifootball":
            needed.append("API_FOOTBALL_KEY")
        if self.llm_provider == "claude":
            needed.append("ANTHROPIC_API_KEY")
        if self.llm_provider == "gemini":
            needed.append("GEMINI_API_KEY")
        if not self.dry_run and not self.paused:
            if not self.meta_token:
                needed.append("META_ACCESS_TOKEN")
            needed.append("CLOUDINARY_URL" if self.media_host == "cloudinary" else "GITHUB_TOKEN")
            if "ig" in self.publish_targets:
                needed.append("IG_USER_ID")
            if "fb" in self.publish_targets:
                needed.append("FB_PAGE_ID")
        return [n for n in needed if not self.env.get(n)]

    def collab_enabled_for(self, pillar: str) -> bool:
        if not self.collaborators:
            return False
        return "ALL" in self.collab_pillars or pillar in self.collab_pillars


def load_settings(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ if env is None else env)
    raw = load_yaml("settings.yaml")
    leagues_doc = load_yaml("leagues.yaml")
    feeds_doc = load_yaml("feeds.yaml")
    hist_doc = load_yaml("historias.yaml")
    try:
        cur_doc = load_yaml("curiosidades.yaml")
    except FileNotFoundError:
        cur_doc = {}
    try:
        rel_doc = load_yaml("relatos.yaml")
    except FileNotFoundError:
        rel_doc = {}
    try:
        py_doc = load_yaml("paraguay.yaml")
    except FileNotFoundError:
        py_doc = {}

    # Overrides por entorno (variables del repo) ------------------------------------
    ai = raw.setdefault("ai", {})
    if env.get("ANTHROPIC_MODEL_FILTER"):
        ai["model_filter"] = env["ANTHROPIC_MODEL_FILTER"]
    if env.get("ANTHROPIC_MODEL_WRITER"):
        ai["model_writer"] = env["ANTHROPIC_MODEL_WRITER"]
    if env.get("ANTHROPIC_DAILY_BUDGET_USD"):
        ai["daily_budget_usd"] = float(env["ANTHROPIC_DAILY_BUDGET_USD"])
    if env.get("META_GRAPH_VERSION"):
        raw.setdefault("meta", {})["graph_version"] = env["META_GRAPH_VERSION"]
    if env.get("DAILY_CAP"):
        raw.setdefault("planner", {})["daily_cap"] = max(6, min(10, int(env["DAILY_CAP"])))

    targets = {t.strip().lower() for t in env.get("PUBLISH_TARGETS", "ig,fb").split(",") if t.strip()}
    if not targets <= {"ig", "fb"}:
        raise ConfigError(f"PUBLISH_TARGETS inválido: {sorted(targets)} (usa ig, fb o ig,fb)")

    max_collabs = int(raw.get("meta", {}).get("max_collaborators", 3))
    collabs = [c.strip().lstrip("@") for c in env.get("IG_COLLABORATOR_USERNAME", "").split(",") if c.strip()]
    collab_pillars = {
        p.strip().upper() for p in env.get("COLLAB_PILLARS", "POST_PARTIDO,HISTORIA_DATO").split(",") if p.strip()
    }

    sports = env.get("SPORTS_PROVIDER", "").strip().lower() or "auto"
    if sports not in {"auto", "espn", "thesportsdb", "apifootball", "none"}:
        raise ConfigError(f"SPORTS_PROVIDER inválido: {sports} (auto | espn | thesportsdb | apifootball | none)")
    llm = env.get("LLM_PROVIDER", "").strip().lower()
    if not llm:   # automático: el gratuito si hay clave, si no Claude, si no plantillas
        llm = "gemini" if env.get("GEMINI_API_KEY") else "claude" if env.get("ANTHROPIC_API_KEY") else "template"
    if llm not in {"gemini", "claude", "template"}:
        raise ConfigError(f"LLM_PROVIDER inválido: {llm} (gemini | claude | template)")
    media = env.get("MEDIA_HOST", "").strip().lower() or "github"
    if media not in {"github", "cloudinary"}:
        raise ConfigError(f"MEDIA_HOST inválido: {media} (github | cloudinary)")
    if env.get("GEMINI_MODEL"):
        ai["model_gemini"] = env["GEMINI_MODEL"]

    return Settings(
        raw=raw,
        leagues=list(leagues_doc.get("leagues", [])),
        high_priority_teams=[str(t).lower() for t in leagues_doc.get("high_priority_teams", []) or []],
        feeds=[f for f in feeds_doc.get("feeds", []) if f.get("enabled", True)],
        historias=list(hist_doc.get("historias", []))
        + [{**c, "formato": "dato"} for c in (cur_doc or {}).get("curiosidades", [])],
        relatos=list((rel_doc or {}).get("relatos", []) or []),
        paraguay=dict(py_doc or {}),
        dry_run=_bool(env.get("DRY_RUN"), True),
        paused=_bool(env.get("PAUSED"), False),
        publish_targets=targets,
        force_task=env.get("FORCE_TASK", "").strip(),
        collaborators=collabs[:max_collabs],
        collab_pillars=collab_pillars,
        env=env,
        sports_provider=sports,
        llm_provider=llm,
        media_host=media,
    )
