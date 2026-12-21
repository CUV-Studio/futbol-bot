"""Orquestador de una ejecución: `python -m bot run`."""

from __future__ import annotations

import logging
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import breakers, calendario
from .ai.client import AIRefusal, ClaudeAI, TemplateWriter
from .ai.validators import PiezaInvalida
from .clock import Clock, iso, parse_iso
from .config import ROOT, TEMPLATES_DIR, Settings, load_settings
from .context import Context
from .insights import effective_cap, weekly_report
from .lang import PiezaEnIngles, check_spanish
from .logging_setup import setup_logging
from .notify import approvals, heartbeat
from .notify.telegram import Notifier
from .pillars import (
    fotos_tg,
    historia,
    legionarios,
    monitor,
    news,
    pedido,
    postmatch,
    previa,
    relatos,
    series,
)
from .pillars.base import Candidate
from .planner import plan
from .publish.jobs import JobRunner, NeedBrowser, PublishBlocked, cleanup_jobs, new_job
from .scheduler import due_tasks, mark_done
from .sources.apifootball import ApiFootballError
from .sources.provider import make_provider
from .state.git_store import GitStateStore
from .state.models import TERMINAL, Daily, Job, QueueItem
from .state.store import StateStore
from .summary import build_summary

log = logging.getLogger(__name__)


# ---- construcción ----------------------------------------------------------------------
def make_usage_cb(ctx: Context) -> Any:
    """Cada llamada a la IA: suma al gasto del día y deja una línea en ia_gasto.jsonl (rama bot-state).

    El tope diario (ai.daily_budget_usd) mira solo el costo REAL: Gemini en plan gratis cuenta 0.
    Antes los modelos sin precio cargado (Gemini) se cobraban a 3/15 USD por millón y frenaban noticias e historias.
    """
    from .ai import usage

    cfg = ctx.settings.section("ai")

    def cb(model: str, inp: int, out: int, cache_read: int, cache_write: int) -> None:
        rec = usage.make_record(cfg, ctx.now, ctx.clock.today_local(), model, inp, out, cache_read, cache_write)
        d = ctx.state.daily
        d.anthropic_cost_usd = round(d.anthropic_cost_usd + rec["usd_real"], 6)
        d.ia_costo_lista_usd = round(d.ia_costo_lista_usd + rec["usd_lista"], 6)
        try:
            ctx.store.append_ai_usage(rec)
        except Exception:  # noqa: BLE001 - el registro nunca frena la redacción
            log.exception("no se pudo registrar el gasto de IA")
    return cb


def fix_old_ai_counter(ctx: Context) -> None:
    """Corrige el contador viejo: hasta dic-2026 Gemini gratis se sumaba como costo real (a 3/15 USD por millón)."""
    from .ai import usage

    d = ctx.state.daily
    cfg = ctx.settings.section("ai")
    if ctx.settings.llm_provider == "gemini" and not usage.es_pago(cfg, "gemini") \
            and d.anthropic_cost_usd > 0 and d.ia_costo_lista_usd == 0:
        log.info("contador de IA viejo (%.3f USD) pasa a 'si fuera pago': Gemini gratis no cuesta", d.anthropic_cost_usd)
        d.ia_costo_lista_usd = d.anthropic_cost_usd
        d.anthropic_cost_usd = 0.0


def send_ai_report(ctx: Context) -> None:
    from .ai import usage
    try:
        text = usage.reporte(ctx.store.read_ai_usage(), ctx.clock.today_local())
    except Exception:  # noqa: BLE001
        log.exception("reporte de gasto de IA falló")
        return
    ctx.notifier.send("INFO", text)


def make_gemini(ctx: Context) -> Any:
    """Gemini con cupo repartido por tarea, cadena de modelos gratis y respaldo sin IA (plantillas y heurística)."""
    from .ai.gemini import GeminiAI
    from .ai.heuristics import HeuristicClassifier
    from .ai.quota import GeminiQuota

    s = ctx.settings
    cfg = s.section("ai")

    def alert(level: str, text: str, key: str) -> None:
        ctx.notifier.send(level, text, state=ctx.state, alert_key=key, now=ctx.now)  # type: ignore[arg-type]

    legion = [str(p.get("name", "")) for p in legionarios.load_players()]
    heur = HeuristicClassifier(extra_paraguay=legion, extra_grandes=list(s.high_priority_teams),
                               dup_threshold=float(s.get("news", "similar_titles_threshold", 0.6)))
    return GeminiAI(cfg, s.secret("GEMINI_API_KEY"), on_usage=make_usage_cb(ctx),
                    quota=GeminiQuota(cfg, ctx.state.ai_quota, history=ctx.state.ai_usage_history),
                    alert=alert, cache=ctx.state.ai_cache, fallback_classifier=heur)


def build_context(settings: Settings, clock: Clock | None = None, store: StateStore | None = None,
                  **overrides: Any) -> Context:
    clock = clock or Clock(settings.timezone)
    if store is None:
        state_dir = Path(settings.env.get("STATE_DIR", str(ROOT / "state")))
        store = GitStateStore(state_dir, retries=settings.get("state", "push_retries", [2, 5, 10]))
    state = store.load()
    notifier = overrides.pop("notifier", None) or Notifier(
        settings.secret("TELEGRAM_BOT_TOKEN"), settings.secret("TELEGRAM_CHAT_ID"),
        dedupe_hours=float(settings.get("alerts", "dedupe_hours", 6)), dry_run=settings.dry_run,
    )
    ctx = Context(settings=settings, clock=clock, store=store, state=state, notifier=notifier,
                  run_started=clock.now())
    for k, v in overrides.items():
        setattr(ctx, k, v)
    warning = getattr(store, "restore_warning", None)
    if warning:
        notifier.send("CRITICAL", warning, state=state, alert_key="state_restored", now=ctx.now)
    return ctx


def photo_roots(ctx: Context) -> list[Path]:
    """Fotos propias: assets/fotos/ del repo y las que manda el editor por Telegram (rama bot-state, fotos/)."""
    from .media.photos import OWN_DIR
    return [OWN_DIR, ctx.store.root / "fotos"]


def wire_clients(ctx: Context) -> None:
    """Crea los clientes reales que falten (los tests inyectan dobles)."""
    s = ctx.settings
    if ctx.api is None:
        def on_rem(n: int) -> None:
            ctx.state.daily.apifootball_remaining = n
        ctx.api = make_provider(s, on_remaining=on_rem)
    if ctx.writer is None or ctx.classifier is None:
        ai: Any = None
        if s.llm_provider == "gemini" and s.secret("GEMINI_API_KEY"):
            ai = make_gemini(ctx)
        elif s.llm_provider == "claude" and s.secret("ANTHROPIC_API_KEY"):
            ai = ClaudeAI(s.section("ai"), s.secret("ANTHROPIC_API_KEY"), on_usage=make_usage_cb(ctx))
        if ai is not None:
            from . import learning
            ai.system_writer += learning.writer_notes(ctx)   # correcciones de estilo aprendidas de tus ❌
            ctx.writer = ctx.writer or ai
            ctx.classifier = ctx.classifier or ai
        else:
            # Sin IA: resultados, previas, agenda e historias salen con textos de plantilla;
            # las noticias se omiten porque necesitan el filtro de relevancia.
            log.warning("sin proveedor de IA: se usa el redactor de plantillas y se omiten noticias")
            ctx.writer = ctx.writer or TemplateWriter()
    if ctx.rss is None and s.feeds:
        from .sources.rss import RSSReader
        ctx.rss = RSSReader(s.feeds, s.section("news"))
    if ctx.renderer is None:
        from .render.images import LogoCache
        from .render.renderer import Renderer
        state_root = ctx.store.root
        logos = LogoCache(state_root / "cache" / "logos", TEMPLATES_DIR / "assets" / "img" / "generic_crest.svg")
        out = Path(s.env.get("RENDER_OUT_DIR", str(ROOT / "out" / "render")))
        ctx.renderer = Renderer(TEMPLATES_DIR, s.section("render"), out, logos)
    if ctx.visuals is None and s.get("render", "photos", True) and s.env.get("PHOTOS", "true").lower() != "false":
        from .media.photos import CrestFinder, PhotoFinder, Visuals
        state_root = ctx.store.root
        photo_dir = Path(s.env.get("PHOTO_CACHE_DIR", str(ROOT / "out" / "cache" / "photos")))
        ctx.visuals = Visuals(PhotoFinder(state_root / "cache" / "photos.json", photo_dir),
                              CrestFinder(state_root / "cache" / "crests.json", s.secret("THESPORTSDB_KEY") or "123",
                                          league_ids=[str(lg["tsdb_id"]) for lg in s.leagues if lg.get("tsdb_id")][:3],
                                          apifootball_key=s.secret("API_FOOTBALL_KEY") or ""),
                              generic=[str(q) for q in s.get("render", "fondos_genericos", []) or []],
                              generic_pillars=[str(x) for x in s.get("render", "fondos_genericos_en",
                                                                      ["HISTORIA_DATO"]) or []],
                              styles=[str(x) for x in s.get("render", "estilos_foto", []) or []],
                              cover_style=str(s.get("render", "estilo_portada", "natural") or "natural"),
                              aliases={str(k): str(v) for k, v in (s.get("render", "alias_equipos", {}) or {}).items()},
                              covers={str(k): str(v) for k, v in (s.get("render", "portadas_club", {}) or {}).items()},
                              club_colors={str(k): list(v) for k, v in
                                           (s.get("render", "colores_clubes", {}) or {}).items()},
                              web_credit=bool(s.get("fotos", "web_con_credito", False)),
                              own_roots=photo_roots(ctx))
    if ctx.artifacts_dir is None:
        ctx.artifacts_dir = Path(s.env.get("ARTIFACTS_DIR", str(ROOT / "out" / "artifacts")))
    if s.dry_run:
        if ctx.media is None:
            from .media.cloudinary_host import LocalMediaHost
            ctx.media = LocalMediaHost()
        return
    from .publish.graph import GraphClient
    meta = s.section("meta")
    graph = GraphClient(s.meta_token, str(meta.get("graph_version", "v24.0")))
    if ctx.media is None:
        if s.media_host == "cloudinary":
            from .media.cloudinary_host import CloudinaryHost
            ctx.media = CloudinaryHost(s.secret("CLOUDINARY_URL"), str(s.get("media", "folder", "football-bot")))
        else:
            from .media.github_host import GitHubMediaHost
            ctx.media = GitHubMediaHost(s.env.get("GITHUB_REPOSITORY", ""), s.secret("GITHUB_TOKEN"),
                                        str(s.get("media", "github_branch", "bot-media")))
    if ctx.ig is None and "ig" in s.publish_targets:
        from .publish.instagram import InstagramPublisher
        ctx.ig = InstagramPublisher(graph, s.secret("IG_USER_ID"),
                                    first_wait=float(meta.get("status_first_wait_seconds", 3)),
                                    poll=float(meta.get("status_poll_seconds", 10)),
                                    max_wait=float(meta.get("status_max_seconds", 120)))
    if ctx.fb is None and "fb" in s.publish_targets:
        from .publish.facebook import FacebookPublisher
        ctx.fb = FacebookPublisher(graph, s.secret("FB_PAGE_ID"))


# ---- utilidades -------------------------------------------------------------------------
def rollover(ctx: Context) -> None:
    if ctx.state.daily.date_py != ctx.today_py:
        prev_rem = ctx.state.daily.apifootball_remaining
        ctx.state.daily = Daily(date_py=ctx.today_py, apifootball_remaining=prev_rem)
        # fixtures de días anteriores ya resueltos
        cutoff = ctx.clock.today_local() - timedelta(days=2)
        for fid in list(ctx.state.fixtures):
            f = ctx.state.fixtures[fid]
            if f.date_py and f.date_py < cutoff.isoformat():
                del ctx.state.fixtures[fid]


def blocked_keys(ctx: Context) -> set[str]:
    keys = set(ctx.store.published_keys()) | set(ctx.state.jobs)
    if ctx.settings.dry_run:
        keys |= ctx.store.dry_run_keys()
    return keys


def publishing_allowed(ctx: Context) -> bool:
    until = parse_iso(ctx.state.publish_blocked_until)
    if until is not None and ctx.now < until:
        log.info("publicaciones en pausa hasta %s", ctx.state.publish_blocked_until)
        return False
    return not ctx.publish_blocked


def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def resume_jobs(ctx: Context, runner: JobRunner) -> None:
    for job in list(ctx.state.jobs.values()):
        if job.state in TERMINAL:
            continue
        if not publishing_allowed(ctx) and job.state not in ("WRITTEN",):
            continue
        log.info("reanudando job %s en %s", job.dedupe_key, job.state)
        cand = Candidate(dedupe_key=job.dedupe_key, pillar=job.pillar, priority_score=job.priority_score,
                         expires_at=parse_iso(job.expires_at) or ctx.now, title=job.title, high=job.high,
                         topic_key=job.topic_key, template=job.template, data=job.data,
                         n_slides=len(job.piece.get("slides", [])) or 1)
        try:
            runner.advance(job, cand)
        except NeedBrowser:
            ctx.needs_browser = True
            return
        except PublishBlocked as exc:
            log.warning("publicación bloqueada: %s", exc)
            return


def gather(ctx: Context, due: list[str]) -> None:
    s = ctx.settings
    if ctx.api is not None:
        for task in ("daily_fixtures", "fixtures_refresh"):
            if task in due:
                t = ctx.state.task(task)
                t.attempts += 1
                t.last_attempt_at = iso(ctx.now)
                try:
                    previa.load_daily_fixtures(ctx, refresh=task == "fixtures_refresh")
                    mark_done(ctx.state, task, ctx.today_py)
                except ApiFootballError as exc:
                    log.warning("%s falló (se reintenta en el próximo run): %s", task, exc)
                    if t.attempts >= 3:
                        ctx.notifier.send("WARN", f"{task} falló {t.attempts} veces: {exc}",
                                          state=ctx.state, alert_key=f"task:{task}", now=ctx.now)
        if not breakers.is_open(ctx, "PREVIA"):
            previa.previa_candidates(ctx)
        if not breakers.is_open(ctx, "POST_PARTIDO"):
            try:
                postmatch.poll(ctx)
            except ApiFootballError as exc:
                log.warning("post-partido falló: %s", exc)
    if not breakers.is_open(ctx, "NOTICIA"):
        try:
            news.news_candidates(ctx)
        except Exception as exc:  # noqa: BLE001 - un pilar no debe tumbar el run
            log.exception("pilar NOTICIA falló")
            breakers.failure(ctx, "NOTICIA", str(exc))
    for slot in s.get("schedule", "monitor_slots", []) or []:
        name = f"monitor_{slot.split(':')[0]}"
        if name in due:
            try:
                monitor.scan(ctx)
            except Exception:  # noqa: BLE001 - el monitoreo es un extra: nunca tumba el run
                log.exception("monitoreo del fútbol paraguayo falló")
            mark_done(ctx.state, name, ctx.today_py)
    if "legionarios" in due:
        if not breakers.is_open(ctx, "LEGIONARIOS"):
            try:
                legionarios.legionarios_candidate(ctx)
            except ApiFootballError as exc:
                log.warning("legionarios falló: %s", exc)
        mark_done(ctx.state, "legionarios", ctx.today_py)
    for slot in s.get("schedule", "historia_slots", ["11:00", "17:00"]):
        name = f"historia_{slot.split(':')[0]}"
        if name in due:
            if relatos.replaces_slot(ctx, slot):
                log.info("slot %s saltado: hoy sale un relato", name)
            elif not breakers.is_open(ctx, "HISTORIA_DATO"):
                historia.historia_candidate(ctx, name, slot)
            mark_done(ctx.state, name, ctx.today_py)   # el slot no se acumula
    for slot in s.get("schedule", "dato_slots", ["14:00"]):
        name = f"dato_{slot.split(':')[0]}"
        if name in due:
            if not breakers.is_open(ctx, "HISTORIA_DATO"):
                historia.historia_candidate(ctx, name, slot, formato="dato")
            mark_done(ctx.state, name, ctx.today_py)
    for dia, hora in relatos.slots(ctx):
        name = relatos.task_name(dia, hora)
        if name in due:
            if relatos.skip_day(ctx, ctx.clock.today_local()):
                log.info("relato %s saltado: fecha marcada en relatos.saltar_fechas", name)
            elif not breakers.is_open(ctx, "HISTORIA_DATO"):
                relatos.relato_candidate(ctx, hora)
            mark_done(ctx.state, name, ctx.today_py)


def force_task(ctx: Context, spec: str) -> list[QueueItem]:
    """FORCE_TASK=previa:<id> | post:<id> | historia | dato | relato[:<topic_key>] | agenda | serie:<nombre> —
    ignora cooldown y topes (pruebas). serie: verdad_o_mentira, tal_dia_como_hoy o numeros_de_la_fecha."""
    kind, _, arg = spec.partition(":")
    kind = kind.lower()
    before = {q.dedupe_key for q in ctx.state.queue}
    if kind in ("previa", "post") and arg and ctx.api is not None:
        from zoneinfo import ZoneInfo

        from .sources.apifootball import normalize_fixture
        raw = ctx.api.fixture(int(arg))
        if raw is None:
            raise SystemExit(f"fixture {arg} no encontrado")
        data = normalize_fixture(raw, ZoneInfo(ctx.settings.timezone))
        from .state.models import FixtureState
        ctx.state.fixtures[arg] = FixtureState(
            league_id=int(data["league"]["id"]), league_name=str(data["league"]["name"]), priority="high",
            kickoff_utc=str(data["kickoff_utc"]), status=str(data["status"]), home=str(data["home"]["name"]),
            away=str(data["away"]["name"]), date_py=str(data["date_py"]), data=data,
        )
        if kind == "previa":
            from .pillars.common import enqueue
            enqueue(ctx, Candidate(dedupe_key=f"PREVIA:{arg}:forced", pillar="PREVIA", priority_score=999,
                                   expires_at=ctx.now + timedelta(hours=1), title=f"{data['home']['name']} vs "
                                   f"{data['away']['name']}", high=True, template="previa", data=data))
        else:
            postmatch._enqueue_results(ctx, [(arg, raw)])
            for q in ctx.state.queue:
                if q.dedupe_key == f"POST:{arg}":
                    q.dedupe_key += ":forced"
                    q.candidate["dedupe_key"] = q.dedupe_key
    elif kind in ("historia", "dato"):
        historia.historia_candidate(ctx, "forced", ctx.clock.to_local(ctx.now).strftime("%H:%M"),
                                    formato="dato" if kind == "dato" else "historia")
    elif kind == "relato":   # FORCE_TASK=relato (el próximo del banco) o relato:<topic_key>
        hhmm = ctx.clock.to_local(ctx.now).strftime("%H:%M")
        r = next((x for x in ctx.settings.relatos if x.get("topic_key") == arg), None) if arg else relatos.pick(ctx)
        if r is None:
            raise SystemExit(f"relato {arg or '(próximo)'} no encontrado en config/relatos.yaml")
        from .pillars.common import enqueue
        cand = relatos.build_candidate(ctx, r, hhmm)
        cand.dedupe_key += ":forced"
        cand.priority_score = 999
        enqueue(ctx, cand)
    elif kind == "serie" and arg:
        historia.historia_candidate(ctx, "forced", ctx.clock.to_local(ctx.now).strftime("%H:%M"), serie=arg)
    elif kind == "reset-breakers":
        ctx.state.circuit_breakers.clear()
        log.info("breakers reiniciados a mano")
    elif kind == "agenda":
        previa._maybe_agenda(ctx)
    return [q for q in ctx.state.queue if q.dedupe_key not in before]


def _drop(ctx: Context, cand: Candidate, exc: Exception) -> None:
    ctx.discard(cand.dedupe_key, f"redacción: {exc}")
    if cand.data.get("pedido"):
        # un pedido que no se pudo redactar no es una falla del pilar: se avisa al editor y listo
        ctx.notifier.send("WARN", f"No pude redactar el pedido «{cand.title}» con los datos que pasaste: "
                          f"{str(exc)[:300]}. Revisá los datos y pedilo de nuevo.")
        return
    breakers.failure(ctx, cand.pillar, str(exc))


def take_pedidos(ctx: Context) -> int:
    """Encola los pedidos del editor: el del workflow manual (PEDIDO_*), los mensajes 'pedido:' de Telegram y los
    audios ya confirmados con ✅ (un audio nuevo se transcribe y primero se confirma lo entendido)."""
    added = 0

    def reply(ok: bool, msg: str) -> None:
        text = f"{msg}\n\n{pedido.AYUDA}" if not ok and pedido.needs_help(msg) else msg
        pedido._send(ctx, text, markup=pedido._keyboard(ctx))

    req = pedido.from_env(ctx)
    if req is not None:
        ok, msg = pedido.add(ctx, req, "workflow")
        reply(ok, msg)
        added += ok
    pedido.expire_voice(ctx)
    fotos_tg.expire(ctx)
    fotos_tg.expire_requests(ctx)
    fotos_tg.handle(ctx, ctx.stats.pop("fotos_tg", []) or [])   # antes que los pedidos: así ya las usan
    for m in ctx.stats.pop("fotos_reply", []) or []:
        fotos_tg.handle_reply(ctx, (m.get("reply_to_message") or {}).get("message_id"), str(m.get("text") or ""))
    for text in ctx.stats.pop("crear_tg", []) or []:   # «crea el contenido»: pedido con las fotos recién cargadas
        mreq, mmsg = fotos_tg.make_request(ctx, text)
        if mreq is None:
            pedido._send(ctx, mmsg, markup=pedido._keyboard(ctx))
        else:
            ok, msg = pedido.add(ctx, mreq, "album")
            reply(ok, (mmsg + "\n\n" + msg) if ok else msg)
            added += ok
    for code, text in ctx.stats.pop("captura_fuente", []) or []:
        pedido.set_captura_fuente(ctx, code, text)
    if ctx.stats.pop("fotos_lista", False):   # "fotos": qué personas y clubes tienen fotos y a quién le faltan
        pedido._send(ctx, fotos_tg.inventory_message(ctx), markup=pedido._keyboard(ctx))
    for ok, code, kind in ctx.stats.pop("pedidos_conf", []) or []:
        if kind == "investigar":
            pedido.handle_research(ctx, ok, code)
        else:
            added += pedido.handle_confirmation(ctx, ok, code)
    for key, nota in ctx.stats.pop("pedidos_rehacer", []) or []:
        job = ctx.state.jobs.get(key)
        if job is not None:   # "❌" y enseguida "armá la lista…": se rehace con esa indicación
            ok, msg = pedido.redo(ctx, dict(job.data or {}), nota)
            reply(ok, ("🔁 Lo rehago con tu indicación. " + msg) if ok else msg)
            added += ok
    for voice in ctx.stats.pop("pedidos_voz", []) or []:
        pedido.handle_voice(ctx, voice)
    for text in ctx.stats.pop("pedidos_tg", []) or []:
        ok, msg = pedido.add(ctx, pedido.parse_message(text), "telegram")
        reply(ok, msg)
        added += ok
    if ctx.stats.pop("calendario_ahora", False):   # "calendario": el plan de contenido de los próximos 7 días
        calendario.send(ctx)
    if ctx.stats.pop("monitor_ahora", False):   # "monitoreo": pasada a pedido, propone ya lo más caliente
        n = monitor.scan(ctx, force=True)
        msg = (f"🛰️ Monitoreo: encontré {n} tema(s) caliente(s) en medios paraguayos; te llegan para aprobar con ✅/❌."
               if n else "🛰️ Monitoreo: no hay nada caliente ahora en los medios paraguayos (miré ABC, Última Hora, "
                         "La Nación, D10, Tigo Sports, Hoy, Versus y APF).")
        pedido._send(ctx, msg, markup=pedido._keyboard(ctx))
        added += n
    for text in ctx.stats.pop("relatos_tg", []) or []:
        msg, req = relatos.handle_command(ctx, text)
        if req is not None:   # "historia: tema | dato | dato | dato": sale ya como pedido, con aprobación
            ok, msg = pedido.add(ctx, req, "telegram")
            reply(ok, msg)
            added += ok
        else:
            pedido._send(ctx, msg, markup=pedido._keyboard(ctx))
    return added


def produce(ctx: Context, runner: JobRunner, item: QueueItem) -> bool:
    """Redacta y publica un ítem de la cola. True si avanzó."""
    cand = Candidate.model_validate(item.candidate)
    if cand.pillar == "PREVIA" and cand.meta.get("fixture_id") and not item.dedupe_key.endswith(":forced") \
            and not previa.confirm_previa(ctx, int(cand.meta["fixture_id"])):
        return False
    if ctx.writer is None:
        log.warning("sin redactor disponible")
        return False
    if cand.pillar in ("NOTICIA", "HISTORIA_DATO") and not ctx.ai_budget_ok():
        ctx.notifier.send("WARN", f"Tope diario de IA paga alcanzado ({ctx.state.daily.anthropic_cost_usd:.2f} USD "
                          "de costo real): se pausan NOTICIA e HISTORIA hasta mañana. Mandá 'gasto' para ver el "
                          "detalle por pieza.",
                          state=ctx.state, alert_key="ai_budget", now=ctx.now)
        return False
    writer = ctx.writer
    if cand.data.get("formato") == "relato" and relatos.use_template(ctx):
        writer = TemplateWriter()   # relatos: texto del banco curado, sin IA (gratis y sin riesgo de invento)
    elif cand.data.get("origen") == "captura" or cand.data.get("alerta") \
            or cand.data.get("fixtures"):
        writer = TemplateWriter()   # capturas: los datos ya vienen leídos y reescritos; sin segunda pasada de IA
    elif series.es_serie_fija(cand.pillar, cand.data):
        writer = TemplateWriter()   # series fijas: solo hechos verificados, sin IA (gratis y sin inventar)
    try:
        piece = writer.write(cand)
        check_spanish(piece)   # última barrera: ninguna pieza en inglés llega a aprobación ni a publicarse
    except PiezaEnIngles as exc:
        # no es una falla del pilar (no frena el circuito): la fuente está en inglés y no hubo cupo para traducirla
        log.warning("pieza en inglés descartada: %s (%s)", cand.dedupe_key, exc)
        ctx.discard(cand.dedupe_key, f"en inglés: {exc}")
        return False
    except PiezaInvalida as exc:
        # Si la IA no responde, los formatos con datos estructurados se arman con plantilla (sin inventar nada).
        transient = any(k in str(exc) for k in ("sin respuesta", "HTTP 5", "HTTP 429", "no respondió"))
        # un pedido usa solo los datos del editor: si la IA no pasa la validación, va con plantilla
        if (transient or cand.data.get("pedido")) and cand.pillar != "NOTICIA" \
                and not isinstance(ctx.writer, TemplateWriter):
            log.warning("IA sin respuesta o inválida: %s se redacta con plantilla", cand.dedupe_key)
            piece = TemplateWriter().write(cand)
        else:
            _drop(ctx, cand, exc)
            return False
    except AIRefusal as exc:
        _drop(ctx, cand, exc)
        return False
    job: Job = new_job(ctx, cand, piece.model_dump())
    ctx.state.jobs[job.dedupe_key] = job
    runner.advance(job, cand)
    return True


# ---- run ------------------------------------------------------------------------------------
def run(settings: Settings | None = None, *, resume_only: bool = False, ctx: Context | None = None) -> int:
    settings = settings or load_settings()
    setup_logging(settings.secret_values())
    if ctx is None:
        ctx = build_context(settings)
    missing = settings.missing_secrets()
    if missing:
        ctx.notifier.send("CRITICAL", f"Faltan secretos: {', '.join(missing)}", state=ctx.state,
                          alert_key="missing_secrets", now=ctx.now)
        log.error("faltan secretos: %s", missing)
        ctx.store.save(ctx.state)
        return 2
    wire_clients(ctx)
    rollover(ctx)
    # Telegram se lee siempre: trae las aprobaciones (✅/❌) y los pedidos ("pedido: tema | dato").
    n = approvals.poll(ctx)
    if n:
        log.info("aprobaciones recibidas por Telegram: %s", n)
    take_pedidos(ctx)
    fix_old_ai_counter(ctx)
    if ctx.stats.pop("pedir_gasto", False):   # mensaje "gasto" en Telegram
        send_ai_report(ctx)
    runner = JobRunner(ctx)
    exit_code = 0
    try:
        cleanup_jobs(ctx, float(settings.get("state", "terminal_jobs_keep_hours", 48)))
        if not settings.paused:
            resume_jobs(ctx, runner)
        if resume_only:
            return 0
        due = due_tasks(ctx.state, ctx.clock, ctx.now, settings.section("schedule"))
        gather(ctx, due)
        forced = force_task(ctx, settings.force_task) if settings.force_task else []
        # Los pedidos del editor no esperan turno: se arman en esta corrida (y siempre piden aprobación).
        for q in pedido.queued(ctx):
            exp = parse_iso(q.expires_at)
            if q not in forced and exp is not None and exp > ctx.now and q.dedupe_key not in ctx.state.jobs:
                forced.append(q)

        monitor.purgar_ruido(ctx)   # propuestas del monitoreo que no son fútbol salen de la cola
        blocked = blocked_keys(ctx)
        blocked_pillars = {p for p in ("NOTICIA", "PREVIA", "POST_PARTIDO", "HISTORIA_DATO", "AGENDA", "JORNADA",
                                       "LEGIONARIOS")
                           if breakers.is_open(ctx, p)}
        if not ctx.ai_budget_ok():
            blocked_pillars |= {"NOTICIA", "HISTORIA_DATO"}
        planner_cfg = dict(settings.section("planner"))
        planner_cfg["daily_cap"] = effective_cap(ctx, planner_cfg)
        result = plan(ctx.state.queue, ctx.state, ctx.now, ctx.clock, planner_cfg, blocked, blocked_pillars)
        selected = forced or result.selected
        for item in result.expired:
            ctx.discard(item.dedupe_key, "caducado en cola")
            _mark_expired(ctx, item)
        keep = [q for q in result.keep if q not in selected]
        if forced:
            keep = [q for q in ctx.state.queue if q not in forced and q not in result.expired
                    and q not in result.duplicates]
        ctx.state.queue = keep
        log.info("plan: %s seleccionados, %s en cola, %s caducados", len(selected), len(keep), len(result.expired))

        if settings.paused:
            if selected:
                ctx.notifier.send("WARN", f"Bot en PAUSA: se omiten {len(selected)} publicaciones "
                                  f"({', '.join(s.dedupe_key for s in selected)}).", state=ctx.state,
                                  alert_key="paused", now=ctx.now)
            ctx.state.queue = keep + selected
        else:
            for i, item in enumerate(selected):
                if not publishing_allowed(ctx) or ctx.needs_browser:
                    ctx.state.queue.extend(selected[i:])
                    break
                if approvals.mode(ctx) == "approval" and not settings.dry_run and not approvals.can_request_more(ctx) \
                        and not item.dedupe_key.startswith(pedido.PREFIX):
                    log.info("modo aprobación: ya hay piezas esperando respuesta; no se generan más por ahora")
                    ctx.state.queue.extend(selected[i:])
                    break
                try:
                    produce(ctx, runner, item)
                except NeedBrowser:
                    ctx.needs_browser = True
                    ctx.state.queue.extend(selected[i + 1 :])
                except PublishBlocked as exc:
                    log.warning("publicación bloqueada: %s", exc)
                    ctx.state.queue.extend(selected[i + 1 :])
                    break

        if not settings.paused and publishing_allowed(ctx) and not ctx.needs_browser:
            from .publish import stories
            stories.publish_pending(ctx)   # historias verticales de lo recién publicado (si están prendidas)

        if "weekly_report" in due:
            try:
                ctx.notifier.send("INFO", weekly_report(ctx))
            except Exception:  # noqa: BLE001 - el reporte nunca debe frenar el run
                log.exception("reporte semanal falló")
            mark_done(ctx.state, "weekly_report", ctx.today_py)
        if "calendario_semanal" in due:
            try:
                calendario.refresh_partidos(ctx)
                calendario.send(ctx)
            except Exception:  # noqa: BLE001 - el calendario nunca debe frenar el run
                log.exception("calendario semanal falló")
            mark_done(ctx.state, "calendario_semanal", ctx.today_py)
        if "daily_summary" in due:
            ctx.notifier.send("INFO", build_summary(ctx))
            mark_done(ctx.state, "daily_summary", ctx.today_py)
    except Exception:
        log.exception("error no controlado en el run")
        ctx.notifier.send("CRITICAL", "Error no controlado en el run (ver logs de Actions).",
                          state=ctx.state, alert_key="unhandled", now=ctx.now)
        exit_code = 1
    finally:
        ctx.state.updated_at = iso(ctx.now)
        try:
            ctx.store.checkpoint(ctx.state, "fin de run")
        except Exception:  # noqa: BLE001
            log.exception("no se pudo guardar el estado al final")
            exit_code = exit_code or 1
        if ctx.renderer is not None:
            ctx.renderer.close()
        write_output("needs_browser", "true" if ctx.needs_browser else "false")
        heartbeat.ping(settings.secret("HEARTBEAT_URL"), fail=exit_code != 0)
    return exit_code


def _mark_expired(ctx: Context, item: QueueItem) -> None:
    key = item.dedupe_key.removeprefix(pedido.PREFIX)
    if key.startswith(("PREVIA:", "POST:")):
        fid = key.split(":")[1]
        f = ctx.state.fixtures.get(fid)
        if f is not None:
            setattr(f, "previa" if item.pillar == "PREVIA" else "post", "EXPIRED")
