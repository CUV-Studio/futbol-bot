"""Simulación de un día completo en DRY_RUN con datos falsos: `python -m bot demo`."""

from __future__ import annotations

import logging
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .ai.client import TemplateWriter
from .ai.schemas import Clasificacion
from .clock import FixedClock
from .config import TEMPLATES_DIR, load_settings
from .demo import FakeApiFootball, fake_news
from .notify.telegram import Notifier
from .render.images import LogoCache
from .render.renderer import Renderer
from .sources.rss import NewsItem
from .state.models import FeedState
from .state.store import FileStateStore

log = logging.getLogger(__name__)


class FakeRSS:
    def __init__(self, now: Any) -> None:
        self.now = now

    def fetch_all(self, feed_states: dict[str, FeedState], now: datetime) -> tuple[list[NewsItem], list[str]]:
        return fake_news(now), []

    def label(self, feed: str) -> str:
        return "ABC Color (demo)"

    def fetch_article(self, url: str, max_chars: int = 2500) -> str:
        return ("Olimpia anunció oficialmente la incorporación de un nuevo delantero para la temporada 2027. "
                "El atacante firmó contrato por dos temporadas con el club franjeado. "
                "Según el comunicado del club, el jugador se sumará a la pretemporada en enero junto al resto del "
                "plantel. La dirigencia buscaba reforzar el ataque después de una temporada con pocos goles. "
                "El cuerpo técnico pidió un delantero de área y el club cerró la operación esta semana. "
                "La presentación oficial será en los próximos días, según informó Olimpia en sus redes.")[:max_chars]


class FakeClassifier:
    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion:
        return Clasificacion(relevante=True, score=88, categoria="fichaje_oficial", entidades=["Olimpia"],
                             es_oficial=True, es_duplicado=False, duplicado_de=None, motivo="demo")


class PreviewOnlyNotifier(Notifier):
    """Para revisar el diseño: solo manda las vistas previas (imágenes + caption), no los avisos de la demo."""

    def send(self, level: Any, text: str, **kw: Any) -> bool:
        self.sent.append((level, text))
        return False

    def send_preview(self, files: list[str], header: str, caption: str, *args: Any, **kw: Any) -> Any:
        # Que nunca se confunda con una pieza real: datos de demostración, no espera aprobación ni se publica.
        return super().send_preview(files, "🧪 PRUEBA DE DISEÑO (datos de demo, no se publica ni pide ✅/❌) · " + header,
                                    caption, *args, **kw)


def run_demo(out: Path, use_ai: bool = False, telegram: bool = False) -> int:
    from . import app

    env = {"DRY_RUN": "true", "PUBLISH_TARGETS": "ig,fb", "IG_COLLABORATOR_USERNAME": "cuenta_amiga",
           "PUBLISH_MODE": "auto", "HISTORIAS_IG": "true"}
    import os
    if use_ai and os.environ.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = os.environ["ANTHROPIC_API_KEY"]
    settings = load_settings(env)
    # La demo no consulta la web ni arma el «próximos partidos» (ocuparía el lugar de la historia del día).
    if isinstance(settings.paraguay, dict):
        settings.paraguay.setdefault("monitor", {})["activo"] = False
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="bot-demo-"))
    store = FileStateStore(tmp / "state")
    # Lunes: así también sale "Legionarios del finde" (con jugadores de demostración)
    clock = FixedClock(datetime(2026, 12, 14, 7, 40, tzinfo=settings_tz(settings)))
    from .demo import DEMO_PLAYERS
    from .pillars import legionarios
    legionarios.load_players = lambda: DEMO_PLAYERS
    kickoff = clock.local_at(clock.today_local(), "20:00")
    api = FakeApiFootball(clock.now, kickoff)
    notifier: Notifier = Notifier("", "", dry_run=True)
    if telegram:
        notifier = PreviewOnlyNotifier(os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", ""),
                                       dry_run=True)
        if not notifier.enabled:
            print("Faltan TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
            return 1
    logos = LogoCache(tmp / "logos", TEMPLATES_DIR / "assets" / "img" / "generic_crest.svg", offline=True)
    renderer = Renderer(TEMPLATES_DIR, settings.section("render"), tmp / "render", logos)
    from .media.photos import CrestFinder, PhotoFinder, Visuals
    # Con --telegram se buscan fotos libres y escudos de verdad (Wikimedia / TheSportsDB) para ver el diseño final.
    aliases = {str(k): str(v) for k, v in (settings.get("render", "alias_equipos", {}) or {}).items()}
    cover = str(settings.get("render", "estilo_portada", "natural") or "natural")
    visuals = Visuals(PhotoFinder(tmp / "photos.json", tmp / "photos"), CrestFinder(tmp / "crests.json"),
                      cover_style=cover, aliases=aliases) if telegram else Visuals(None, None, aliases=aliases)
    writer: Any = TemplateWriter()
    classifier: Any = FakeClassifier()
    if use_ai and settings.secret("ANTHROPIC_API_KEY"):
        writer = classifier = None   # wire_clients crea ClaudeAI

    # Horas PY de cada ejecución simulada
    times = ["07:40", "08:30", "09:20", "11:05", "18:05", "19:00", "21:55", "22:05", "22:50", "23:35"]
    try:
        for hhmm in times:
            clock.set(clock.local_at(clock.today_local(), hhmm))
            ctx = app.build_context(settings, clock=clock, store=store, notifier=notifier, api=api,
                                    rss=FakeRSS(clock.now), writer=writer, classifier=classifier,
                                    renderer=renderer, artifacts_dir=out, visuals=visuals)
            code = app.run(settings, ctx=ctx)
            log.info("run simulado %s PY -> código %s, cola=%s", hhmm, code, len(ctx.state.queue))
        if telegram:
            _showcase_historias(settings, renderer, visuals, notifier, out)
    finally:
        renderer.close()
    print(f"\nDemo terminada. Piezas en: {out.resolve()}")
    for d in sorted(out.iterdir()):
        if d.is_dir():
            print(f"  - {d.name}: {len(list(d.glob('*.jpg')))} slides")
    print("\nAvisos de Telegram simulados:")
    for level, text in notifier.sent:
        print(f"  [{level}] {text.splitlines()[0][:120]}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


def settings_tz(settings: Any) -> Any:
    from zoneinfo import ZoneInfo
    return ZoneInfo(settings.timezone)


def _showcase_historias(settings: Any, renderer: Renderer, visuals: Any, notifier: Notifier, out: Path) -> None:
    """Muestra extra para revisar el diseño: cada historia del banco que tenga foto o escudo."""
    from .config import load_yaml
    from .pillars.base import Candidate
    from .publish.jobs import build_captions

    writer = TemplateWriter()
    historias = list(load_yaml("historias.yaml").get("historias", []) or [])
    historias.sort(key=lambda h: len(h.get("equipos") or []) < 2)   # primero las de dos clubes (dos escudos)
    for h in historias:
        if not h.get("verified") or not (h.get("foto") or h.get("equipo") or h.get("equipos")):
            continue
        data = {"tema": h.get("title"), "facts": list(h.get("facts", [])), "fuente": h.get("source"),
                "foto": h.get("foto"), "equipo": h.get("equipo"), "equipos": list(h.get("equipos") or [])}
        cand = Candidate(dedupe_key=f"SHOW:{h['topic_key']}", pillar="HISTORIA_DATO", priority_score=50,
                         expires_at=datetime.now().astimezone(), title=str(h.get("title")), template="historia", data=data,
                         n_slides=min(6, 1 + len(data["facts"])))
        piece = writer.write(cand).model_dump()
        full = {**data, **visuals.resolve("HISTORIA_DATO", data)}
        files = renderer.render(cand.dedupe_key, cand.pillar, piece, full)
        dest = out / cand.dedupe_key.replace(":", "_")
        dest.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dest / f.name)
        caption, _ = build_captions(piece, "demo", [], 3)
        photo = full.get("photo", {}).get("credit", "sin foto libre: fondo propio")
        notifier.send_preview([str(f) for f in files], f"Vista previa · HISTORIA: {cand.title} ({len(files)} slides)\n{photo}",
                              caption)
