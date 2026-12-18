"""Modelos Pydantic del estado persistente (state/state.json)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1

Pillar = Literal["NOTICIA", "PREVIA", "POST_PARTIDO", "HISTORIA_DATO", "AGENDA", "JORNADA", "LEGIONARIOS"]


class JobState(StrEnum):
    WRITTEN = "WRITTEN"            # texto redactado, falta render
    RENDERED = "RENDERED"          # JPEG en disco
    UPLOADED = "UPLOADED"          # medios en Cloudinary
    CHILDREN_CREATED = "CHILDREN_CREATED"
    PARENT_CREATED = "PARENT_CREATED"
    READY = "READY"                # contenedor FINISHED
    PUBLISHED_IG = "PUBLISHED_IG"
    DONE = "DONE"                  # terminal: todo lo que había que publicar salió
    FAILED = "FAILED"              # terminal: descartado


TERMINAL = {JobState.DONE, JobState.FAILED}


class _M(BaseModel):
    model_config = ConfigDict(extra="allow")


class Daily(_M):
    date_py: str = ""
    published_count: int = 0
    published_high_post: int = 0
    last_published_at: str | None = None
    anthropic_cost_usd: float = 0.0      # costo REAL de IA del día (lo que se cobra); Gemini gratis = 0
    ia_costo_lista_usd: float = 0.0      # lo que costaría a precio de lista (para análisis)
    apifootball_remaining: int | None = None
    discarded: list[dict[str, str]] = Field(default_factory=list)
    breaker_opens: int = 0
    approvals_sent: int = 0
    news_classified: int = 0            # noticias enviadas a la IA hoy (tope news.max_classify_per_day)


class TaskState(_M):
    last_done_date_py: str | None = None
    attempts: int = 0
    last_attempt_at: str | None = None


class FixtureState(_M):
    league_id: int
    league_name: str = ""
    priority: Literal["high", "normal"] = "normal"
    paraguayo: bool = False       # juega un club de un legionario o un equipo paraguayo: primero en el cupo
    last_poll_at: str | None = None
    kickoff_utc: str
    status: str = "NS"
    home: str = ""
    away: str = ""
    finished_seen_at: str | None = None
    previa: str = "PENDING"       # PENDING | PUBLISHED | IN_AGENDA | SKIPPED | EXPIRED
    post: str = "PENDING"         # PENDING | PUBLISHED | IN_JORNADA | SKIPPED | EXPIRED
    date_py: str = ""
    data: dict[str, Any] = Field(default_factory=dict)   # fixture normalizado (para plantillas)


class Job(_M):
    dedupe_key: str
    pillar: Pillar
    state: JobState = JobState.WRITTEN
    created_at: str
    updated_at: str
    title: str = ""
    priority_score: int = 0
    high: bool = False
    expires_at: str | None = None
    topic_key: str | None = None
    entity: str | None = None
    template: str = ""
    piece: dict[str, Any] = Field(default_factory=dict)        # salida del redactor (Pieza)
    data: dict[str, Any] = Field(default_factory=dict)         # datos estructurados para la plantilla
    caption_ig: str = ""
    caption_fb: str = ""
    ref: str = ""
    local_files: list[str] = Field(default_factory=list)
    media_urls: list[str] = Field(default_factory=list)
    collaborators: list[str] = Field(default_factory=list)
    collab_dropped: bool = False
    ig_children: list[str] = Field(default_factory=list)
    ig_container: str | None = None
    ig_media_id: str | None = None
    ig_permalink: str | None = None
    ig_container_attempts: int = 0
    ig_publish_attempts: int = 0          # veces que se llamó a media_publish (aunque Meta respondiera error)
    ig_publish_last_at: str | None = None  # cuándo fue el último intento de media_publish
    ig_attempts_date_py: str | None = None
    fb_post_id: str | None = None
    fb_attempts: int = 0
    fb_first_attempt_at: str | None = None
    fb_status: str = "PENDING"    # PENDING | DONE | SKIPPED | FAILED
    ig_status: str = "PENDING"    # PENDING | DONE | SKIPPED | FAILED
    last_error: str | None = None
    render_attempts: int = 0
    counted: bool = False         # ya sumó al tope diario
    story_status: str = ""        # historia vertical: "" | PUBLISHING | DONE | DRY | SKIPPED | FAILED
    story_ig_id: str | None = None
    story_at: str | None = None
    approval: str = ""            # modo aprobación: "" | PENDING | APPROVED | REJECTED | EXPIRED
    approval_token: str = ""
    approval_msg_id: int | None = None
    approval_sent_at: str | None = None
    approval_decided_at: str | None = None
    visual_source: str = ""       # de dónde salió la imagen de portada: propia | partido | persona | club | bosquejo
    reject_reason: str = ""       # motivo al rechazar en Telegram: foto | diseno | texto | tema
    reject_note: str = ""         # lo que escribiste al rechazar ("muy largo", "no me interesa"): lo aprende el bot
    sin_foto: list[str] = Field(default_factory=list)          # protagonistas sin foto libre ni guardada
    fotos_preguntadas: list[str] = Field(default_factory=list)  # a quién ya se le pidió la foto al editor
    errors: int = 0


class QueueItem(_M):
    dedupe_key: str
    pillar: Pillar
    priority_score: int
    expires_at: str
    high: bool = False
    candidate: dict[str, Any] = Field(default_factory=dict)


class FeedState(_M):
    etag: str | None = None
    modified: str | None = None
    fail_count: int = 0
    status: str = "ok"            # ok | degraded
    last_try_at: str | None = None
    alerted: bool = False


class Breaker(_M):
    consecutive_failures: int = 0
    open_until: str | None = None
    opens_today: int = 0
    opens_date_py: str | None = None


class State(_M):
    schema_version: int = SCHEMA_VERSION
    updated_at: str | None = None
    daily: Daily = Field(default_factory=Daily)
    tasks: dict[str, TaskState] = Field(default_factory=dict)
    fixtures: dict[str, FixtureState] = Field(default_factory=dict)
    jobs: dict[str, Job] = Field(default_factory=dict)
    queue: list[QueueItem] = Field(default_factory=list)
    topics: dict[str, str] = Field(default_factory=dict)         # topic_key -> fecha PY
    entities: dict[str, str] = Field(default_factory=dict)       # entidad -> fecha PY
    aprendizaje: dict[str, Any] = Field(default_factory=dict)    # decisiones de Telegram (learning.py)
    feeds: dict[str, FeedState] = Field(default_factory=dict)
    alerts: dict[str, str] = Field(default_factory=dict)         # alert_key -> último envío UTC
    circuit_breakers: dict[str, Breaker] = Field(default_factory=dict)
    standings_cache: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # Cupo gratis de Gemini: uso del día de Google (por modelo y tarea), historial de 30 días y cache de redacción
    ai_quota: dict[str, Any] = Field(default_factory=dict)
    ai_usage_history: list[dict[str, Any]] = Field(default_factory=list)
    ai_cache: dict[str, Any] = Field(default_factory=dict)
    publish_blocked_until: str | None = None                     # p. ej. token inválido / rate limit
    recent_titles: list[dict[str, str]] = Field(default_factory=list)  # para dedupe semántico (48 h)
    auto_aprob: dict[str, Any] = Field(default_factory=dict)   # aprobación mixta: historial por tipo y pausa
    news_pending: list[dict[str, Any]] = Field(default_factory=list)   # esperan segunda fuente (6 h)
    rate_limit_hits: list[str] = Field(default_factory=list)
    collab_pending: int = 0
    pedidos_voz: dict[str, dict[str, Any]] = Field(default_factory=dict)  # código -> pedido por audio sin confirmar
    calendarios: dict[str, dict[str, Any]] = Field(default_factory=dict)   # torneo -> fechas conocidas (pillars/calendario)
    pedidos_investigar: dict[str, dict[str, Any]] = Field(default_factory=dict)  # lista sin datos -> ¿investigar?
    fotos_pendientes: dict[str, dict[str, Any]] = Field(default_factory=dict)  # foto sin pie -> esperando carpeta
    fotos_pedidas: dict[str, dict[str, Any]] = Field(default_factory=dict)   # msg de «¿tenés foto de X?» -> pieza
    fotos_orden: dict[str, Any] = Field(default_factory=dict)  # «crea el contenido» que llegó antes de guardar las fotos
    fotos_lote: dict[str, Any] = Field(default_factory=dict)   # último lote de fotos guardado (para «crea el contenido»)
    fotos_faltantes: dict[str, dict[str, Any]] = Field(default_factory=dict)  # slug -> {name, count, last}
    tg_update_offset: int = 0               # último update de Telegram leído (botones de aprobación)
    media_used: dict[str, str] = Field(default_factory=dict)   # archivo de Commons -> fecha PY (rotación de fondos)
    # Aprendizaje de imágenes: por fuente de portada, cuántas se aprobaron y cuántas se rechazaron por la foto
    visual_feedback: dict[str, dict[str, int]] = Field(default_factory=dict)
    first_live_date_py: str | None = None   # primer día con publicación real (para el calentamiento)
    weekly_followers: dict[str, Any] = Field(default_factory=dict)   # foto de seguidores del último reporte
    calendario_partidos: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)   # día -> partidos (calendario.py)

    def task(self, name: str) -> TaskState:
        if name not in self.tasks:
            self.tasks[name] = TaskState()
        return self.tasks[name]
