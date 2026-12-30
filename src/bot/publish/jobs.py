"""Máquina de estados idempotente de publicación (§7.3).

WRITTEN → RENDERED → UPLOADED → CHILDREN_CREATED → PARENT_CREATED → READY → PUBLISHED_IG → DONE

Cada transición se guarda en state.jobs[dedupe_key] y se hace checkpoint (commit + push) antes y
después de cada efecto externo irreversible (crear contenedor padre y publicar).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import breakers
from ..ai.client import AIRefusal
from ..ai.validators import PiezaInvalida
from ..clock import iso, parse_iso
from ..context import Context
from ..media.base import MediaError, safe_public_id
from ..notify import approvals, auto_approval
from ..pillars.base import Candidate
from ..render.renderer import BrowserUnavailable, RenderError, TextOverflow
from ..state.models import TERMINAL, Job, JobState
from ..state.store import StatePushError
from .caption import (  # noqa: F401 - clean_tag se reexporta
    accent_map,
    clean_tag,
    compose,
    credit_items,
    credit_line,
    with_credits,
)
from .errors import ErrorKind, MetaError
from .instagram import ContainerTimeout

log = logging.getLogger(__name__)


class NeedBrowser(RuntimeError):
    pass


class PublishBlocked(RuntimeError):
    pass


def ref_code(dedupe_key: str) -> str:
    return hashlib.sha1(dedupe_key.encode()).hexdigest()[:4].upper()


def pick(key: str, n: int) -> int:
    """Índice estable (mismo key => misma variante) para temas y CTAs."""
    return int(hashlib.sha1(key.encode()).hexdigest(), 16) % max(1, n)


def has_cta(caption: str) -> bool:
    """¿El texto ya cierra con una invitación (pregunta o 👇)? Entonces no se suma otra: un solo CTA por pieza."""
    last = caption.strip().split("\n\n")[-1].strip()
    return last.endswith(("?", "👇", "?👇")) or "👇" in last[-4:]


def build_captions(piece: dict[str, Any], ref: str, collaborators: list[str], fb_max_hashtags: int,
                   cta: str = "", source: str = "") -> tuple[str, str]:
    """Caption + CTA único + hashtags. `ref` ya no se imprime: la recuperación tras un corte busca por el texto."""
    caption = str(piece.get("caption", "")).strip()
    texts = [caption, *(f"{sl.get('titulo', '')} {sl.get('cuerpo', '')}" for sl in piece.get("slides", []) or [])]
    vocab = accent_map(*texts)   # los hashtags llevan las tildes con que está escrito el texto (#DiegoGómez)
    tags = [f"#{t}" for t in dict.fromkeys(clean_tag(str(h), vocab) for h in piece.get("hashtags", [])) if t]
    if cta and cta not in caption and not has_cta(caption):
        caption = f"{caption}\n\n{cta}"
    if source and "fuente:" not in caption.lower() and "vía:" not in caption.lower():
        caption = f"{caption}\n\n📰 Fuente: {source}"
    ig = compose(caption, tags)   # tope de 2200: primero el texto y la fuente; los hashtags se recortan de atrás
    fb = f"{caption}\n\n{' '.join(tags[:fb_max_hashtags])}".strip()
    return ig, fb


def new_job(ctx: Context, cand: Candidate, piece: dict[str, Any]) -> Job:
    now = iso(ctx.now) or ""
    collabs = ctx.settings.collaborators if ctx.settings.collab_enabled_for(cand.pillar) else []
    ref = ref_code(cand.dedupe_key)
    ctas = (ctx.settings.get("render", f"ctas_{cand.pillar.lower()}", []) or ctx.settings.get("render", "ctas", [])
            or [])
    cta = str(ctas[pick(cand.dedupe_key + "cta", len(ctas))].get("caption", "")) if ctas else ""
    source = str(cand.data.get("fuente", "")) if cand.pillar == "NOTICIA" or cand.data.get("pedido") \
        or cand.data.get("formato") == "relato" else ""
    ig_cap, fb_cap = build_captions(piece, ref, collabs, int(ctx.settings.get("meta", "fb_max_hashtags", 3)), cta,
                                    source)
    return Job(
        dedupe_key=cand.dedupe_key, pillar=cand.pillar, created_at=now, updated_at=now, title=cand.title,
        priority_score=cand.priority_score, high=cand.high, expires_at=iso(cand.expires_at),
        topic_key=cand.topic_key, entity=cand.entity, template=cand.template, piece=piece, data=cand.data,
        caption_ig=ig_cap, caption_fb=fb_cap, ref=ref, collaborators=list(collabs),
        ig_status="PENDING" if "ig" in ctx.settings.publish_targets else "SKIPPED",
        fb_status="PENDING" if "fb" in ctx.settings.publish_targets else "SKIPPED",
    )


def credit_chunks(data: dict[str, Any]) -> list[str]:
    """Créditos de todas las fotos de la pieza ('Autor (licencia, Wikimedia Commons)' o el crédito propio)."""
    chunks: list[str] = []
    for ph in [data.get("photo") or {}, *(data.get("backgrounds") or []), *(data.get("slide_photos") or {}).values()]:
        credit = str(ph.get("credit") or "")
        if credit.startswith("Foto: "):
            chunks.append(credit.removeprefix("Foto: ").replace(" · editada", "").replace(" · Wikimedia Commons",
                                                                                          " (Wikimedia Commons)"))
    return chunks


def photo_links(data: dict[str, Any]) -> list[str]:
    """Enlaces de origen de las fotos tomadas de la web (sin repetir)."""
    out: list[str] = []
    for ph in [data.get("photo") or {}, *(data.get("backgrounds") or [])]:
        link = str(ph.get("link") or "")
        if link and link not in out:
            out.append(link)
    return out


def photo_credits(data: dict[str, Any]) -> str:
    """'Fotos (editadas): A (CC BY 2.0), B (CC0) · Wikimedia Commons': una sola línea, sin autores repetidos."""
    return credit_line(credit_items([_license_inside(c) for c in credit_chunks(data)]))


def _license_inside(chunk: str) -> str:
    """'Autor / CC BY 2.0 (Wikimedia Commons)' → 'Autor (CC BY 2.0, Wikimedia Commons)'; los propios quedan igual."""
    if "(Wikimedia Commons)" not in chunk:
        return chunk
    author, _, lic = chunk.replace(" (Wikimedia Commons)", "").partition(" / ")
    return f"{author} ({lic}, Wikimedia Commons)" if lic else f"{author} (Wikimedia Commons)"


class JobRunner:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.cfg = ctx.settings.section("meta")

    # ---- utilidades ---------------------------------------------------------------
    def _set(self, job: Job, state: JobState) -> None:
        job.state = state
        job.updated_at = iso(self.ctx.now) or ""
        if state == JobState.DONE and job.approval == "APPROVED" and not self.ctx.settings.dry_run \
                and job.approval_msg_id:
            approvals.notify(self.ctx, job.approval_msg_id,
                             f"📣 Publicada · Instagram: {job.ig_status or '-'} · Facebook: {job.fb_status or '-'}")
        elif state == JobState.DONE and job.approval == "AUTO" and not self.ctx.settings.dry_run:
            auto_approval.announce(self.ctx, job)

    def _checkpoint(self, job: Job, msg: str) -> None:
        self.ctx.state.jobs[job.dedupe_key] = job
        try:
            self.ctx.store.checkpoint(self.ctx.state, f"{job.dedupe_key} {msg}")
        except StatePushError as exc:
            self.ctx.publish_blocked = True
            self.ctx.notifier.send("CRITICAL", f"No se pudo guardar el estado tras {msg} de {job.dedupe_key}: {exc}. "
                                   "Se bloquean nuevas publicaciones en este run.", state=self.ctx.state,
                                   alert_key="state_push", now=self.ctx.now)
            raise PublishBlocked(str(exc)) from exc

    def _fail(self, job: Job, reason: str, alert: bool = True, by_user: bool = False) -> None:
        job.last_error = reason[:500]
        self._set(job, JobState.FAILED)
        self.ctx.discard(job.dedupe_key, reason)
        self._release_sources(job, failed=True)
        if by_user:
            return   # rechazo o vencimiento de la aprobación: no es un error del bot (sin aviso ni breaker)
        if alert:
            self.ctx.notifier.send("WARN", f"Descartado {job.dedupe_key}: {reason[:300]}",
                                   state=self.ctx.state, alert_key=f"fail:{job.dedupe_key}", now=self.ctx.now)
        breakers.failure(self.ctx, job.pillar, reason)

    def _expired(self, job: Job) -> bool:
        exp = parse_iso(job.expires_at)
        return exp is not None and self.ctx.now >= exp

    def _release_sources(self, job: Job, failed: bool) -> None:
        """Actualiza fixtures/temas según el resultado final del job."""
        st = self.ctx.state
        key = job.dedupe_key.removeprefix("PEDIDO:")   # un resultado pedido por el editor (PEDIDO:POST:<id>)
        fid = key.split(":", 1)[1] if key.startswith(("PREVIA:", "POST:")) else None
        if fid and fid in st.fixtures:
            field = "previa" if job.pillar == "PREVIA" else "post"
            setattr(st.fixtures[fid], field, "FAILED" if failed else "PUBLISHED")
        if failed and job.pillar in ("AGENDA", "JORNADA"):
            # la cartelera/jornada no salió: los partidos vuelven a su flujo individual
            field = "previa" if job.pillar == "AGENDA" else "post"
            for fx in job.data.get("fixtures", []):
                f = st.fixtures.get(str(fx.get("fixture_id")))
                if f is not None and getattr(f, field) in ("IN_AGENDA", "IN_JORNADA"):
                    setattr(f, field, "PENDING")
        if not failed and job.topic_key:
            st.topics[job.topic_key] = self.ctx.today_py
        if not failed and job.entity:
            st.entities[job.entity] = self.ctx.today_py

    def _count(self, job: Job) -> None:
        if job.counted:
            return
        d = self.ctx.state.daily
        d.published_count += 1
        if job.pillar == "POST_PARTIDO" and job.high:
            d.published_high_post += 1
        d.last_published_at = iso(self.ctx.now)
        if self.ctx.state.first_live_date_py is None:
            self.ctx.state.first_live_date_py = self.ctx.today_py
        job.counted = True
        self.ctx.published_this_run += 1

    def _handle_meta(self, job: Job, exc: MetaError, target: str) -> None:
        ctx = self.ctx
        job.last_error = str(exc)[:500]
        job.errors += 1
        now = ctx.now
        if exc.kind == ErrorKind.TOKEN:
            ctx.publish_blocked = True
            ctx.notifier.send("CRITICAL", f"Token de Meta inválido o vencido ({exc.code}). Volvé a correr el "
                              "workflow meta-setup con un token corto nuevo (secreto META_SHORT_TOKEN, con todos los permisos). "
                              "La pieza aprobada no se pierde: sale sola cuando el token funcione.", state=ctx.state,
                              alert_key="token_invalid", now=now)
            raise PublishBlocked(str(exc))
        if exc.kind == ErrorKind.PERMISSION:
            ctx.publish_blocked = True
            ctx.notifier.send("CRITICAL", f"Falta un permiso en Meta para {target}: {exc.message[:200]}",
                              state=ctx.state, alert_key=f"permission:{target}", now=now)
            raise PublishBlocked(str(exc))
        if exc.kind == ErrorKind.RATE_LIMIT:
            hits = [h for h in ctx.state.rate_limit_hits if (t := parse_iso(h)) and now - t < timedelta(hours=2)]
            hits.append(iso(now) or "")
            ctx.state.rate_limit_hits = hits
            wait = timedelta(hours=1) if len(hits) > 1 else timedelta(minutes=10)
            ctx.state.publish_blocked_until = iso(now + wait)
            ctx.publish_blocked = True
            ctx.notifier.send("WARN", f"Rate limit de Meta ({exc.code}); pausa de {int(wait.total_seconds() // 60)} min.",
                              state=ctx.state, alert_key="meta_rate_limit", now=now)
            raise PublishBlocked(str(exc))
        if exc.kind == ErrorKind.BAD_MEDIA:
            self._fail(job, f"imagen rechazada por Meta: {exc.message[:200]}")
            return
        breakers.failure(ctx, target, str(exc))
        if job.errors >= 3 or (exc.kind == ErrorKind.UNKNOWN and job.errors >= 2):
            self._fail(job, f"errores repetidos de Meta: {exc}")

    # ---- motor ------------------------------------------------------------------------
    def advance(self, job: Job, writer_candidate: Candidate | None = None) -> Job:
        """Avanza el job lo más posible. Nunca republica algo ya publicado."""
        ctx = self.ctx
        ctx.state.jobs[job.dedupe_key] = job
        for _ in range(12):   # cota de seguridad contra bucles
            if job.state in TERMINAL:
                break
            before = job.state
            attempts_before = job.ig_container_attempts
            try:
                self._step(job, writer_candidate)
            except MetaError as exc:
                if exc.kind in (ErrorKind.RATE_LIMIT, ErrorKind.TRANSIENT, ErrorKind.TOKEN, ErrorKind.PERMISSION):
                    # el intento no llegó a ejecutarse por culpa de Meta (límite, caída, token): no se cuenta
                    job.ig_container_attempts = attempts_before
                target = "fb" if job.state == JobState.PUBLISHED_IG else "ig"
                self._handle_meta(job, exc, target)
                break
            except ContainerTimeout as exc:
                job.last_error = str(exc)
                break
            if job.state == before:
                break   # esperando (FB pendiente, contenedor en proceso, etc.)
        if job.state in TERMINAL:
            self._finalize(job)
        return job

    def _step(self, job: Job, cand: Candidate | None) -> None:
        ctx = self.ctx
        s = job.state
        if s == JobState.WRITTEN:
            self._render(job, cand)
        elif s == JobState.RENDERED:
            if ctx.settings.dry_run:
                self._dry_run_finish(job)
                return
            # Los pedidos del editor piden aprobación siempre, aunque PUBLISH_MODE=auto.
            if approvals.mode(ctx) == "approval" or (job.data or {}).get("pedido"):
                if job.approval == "":
                    if not all(Path(p).exists() for p in job.local_files):
                        self._set(job, JobState.WRITTEN)
                        self._render(job, cand)
                        if job.state != JobState.RENDERED:
                            return
                        # re-renderizada en esta corrida (pieza reabierta o run nuevo): sigue y pide la aprobación
                    # Se suben YA las imágenes: lo que se aprueba es exactamente lo que se publica
                    # (los archivos locales no sobreviven entre corridas de GitHub Actions).
                    if not job.media_urls:
                        self._upload(job, keep_state=True)
                        if not job.media_urls:
                            return
                    if auto_approval.allows(ctx, job):
                        auto_approval.mark(ctx, job)   # tipo con muy buena aprobación reciente: sale sin esperar
                    else:
                        if approvals.request(ctx, job):
                            log.info("%s: esperando aprobación por Telegram", job.dedupe_key)
                        else:
                            log.warning("%s: no se pudo pedir la aprobación (se reintenta)", job.dedupe_key)
                        return
                if job.approval == "PENDING":
                    if approvals.expire_if_late(ctx, job):
                        self._fail(job, "sin aprobación a tiempo", by_user=True)
                    return
                if job.approval in ("REJECTED", "EXPIRED"):
                    self._fail(job, "rechazado por el usuario" if job.approval == "REJECTED" else "sin aprobación a tiempo",
                               by_user=True)
                    return
            if job.media_urls:
                self._set(job, JobState.UPLOADED)   # ya subidas antes de pedir la aprobación
                return
            if not all(Path(p).exists() for p in job.local_files):
                log.info("archivos de %s no están en disco (run nuevo): se re-renderiza y se sube", job.dedupe_key)
                self._set(job, JobState.WRITTEN)
                self._render(job, cand)
                if job.state != JobState.RENDERED:
                    return
            self._upload(job)
        elif s == JobState.UPLOADED:
            if job.ig_status != "PENDING":
                self._set(job, JobState.PUBLISHED_IG)   # solo FB
                return
            self._ig_children(job)
        elif s == JobState.CHILDREN_CREATED:
            self._ig_parent(job)
        elif s == JobState.PARENT_CREATED:
            self._ig_wait(job)
        elif s == JobState.READY:
            self._ig_publish(job)
        elif s == JobState.PUBLISHED_IG:
            self._fb(job)

    # ---- pasos ------------------------------------------------------------------------
    def _render(self, job: Job, cand: Candidate | None) -> None:
        ctx = self.ctx
        if ctx.renderer is None:
            raise NeedBrowser("sin renderer")
        try:
            data = dict(job.data or {})
            if ctx.visuals is not None:
                if ctx.visuals.crests is not None:
                    known: dict[str, str] = {}
                    for fx in ctx.state.fixtures.values():
                        for side in ("home", "away"):
                            team = (fx.data or {}).get(side) or {}
                            if team.get("name") and team.get("logo"):
                                known[str(team["name"])] = str(team["logo"])
                    ctx.visuals.crests.learn(known)
                try:   # escudos de cada club en partidos, agenda y resultados
                    data = ctx.visuals.fill_logos(data)
                except Exception as exc:  # noqa: BLE001 - un escudo nunca frena una pieza
                    log.warning("escudos de %s: %s", job.dedupe_key, type(exc).__name__)
                try:
                    from ..media.feedback import avoided

                    ctx.visuals.avoid = avoided(ctx.state)
                    data.update(ctx.visuals.resolve(job.pillar, data, ctx.state.media_used, ctx.today_py))
                    job.visual_source = str(data.get("visual_source") or "")
                    from ..pillars import fotos_tg
                    fotos_tg.note_missing(ctx, job, [str(x) for x in data.get("sin_foto") or []])
                    n = len((job.piece or {}).get("slides", []) or []) or 1
                    need = n - (1 if (data.get("photo") or {}).get("uri") else 0)
                    if job.pillar in ("NOTICIA", "HISTORIA_DATO", "PREVIA", "LEGIONARIOS") and need > 0 \
                            and not data.get("fixtures"):
                        used = ctx.state.media_used
                        data["backgrounds"] = ctx.visuals.backgrounds(job.pillar, data, need, used, ctx.today_py)
                        cutoff = sorted(used.values())[-300:] if len(used) > 300 else None
                        if cutoff:   # el estado no crece sin límite
                            keep = set(cutoff)
                            ctx.state.media_used = {k: v for k, v in used.items() if v in keep}
                except Exception as exc:  # noqa: BLE001 - una foto nunca frena una pieza
                    log.warning("visuales de %s: %s", job.dedupe_key, type(exc).__name__)
            files = ctx.renderer.render(job.dedupe_key, job.pillar, job.piece, data)
        except BrowserUnavailable as exc:
            ctx.needs_browser = True
            raise NeedBrowser(str(exc)) from exc
        except TextOverflow as exc:
            job.render_attempts += 1
            if job.render_attempts >= 2 or ctx.writer is None or cand is None:
                self._fail(job, str(exc))
                return
            try:
                piece = ctx.writer.write(cand, feedback=f"{exc}. Acortá esos textos un 30 %.")
            except (AIRefusal, PiezaInvalida) as e2:
                self._fail(job, f"re-redacción falló: {e2}")
                return
            job.piece = piece.model_dump()
            return   # sigue en WRITTEN; el bucle reintenta el render
        except RenderError as exc:
            self._fail(job, f"render inválido: {exc}")
            return
        job.local_files = [str(p) for p in files]
        items = credit_items([_license_inside(c) for c in credit_chunks(data)])
        links = photo_links(data)
        if items:   # UNA línea de créditos: reemplaza la de un render anterior (antes se sumaba una por render)
            job.caption_ig = with_credits(job.caption_ig, items)
            if job.caption_fb:
                job.caption_fb = with_credits(job.caption_fb, items, limit=60000)
            if links:   # fotos de la web: enlace a la fuente (el crédito del sitio ya va en la línea 📷)
                for attr, limit in (("caption_ig", 2200), ("caption_fb", 60000)):
                    cur = getattr(job, attr)
                    extra = "\n🔗 Fuente de la foto: " + " · ".join(links)
                    if cur and "🔗 Fuente de la foto" not in cur and len(cur) + len(extra) <= limit:
                        setattr(job, attr, cur + extra)
        self._set(job, JobState.RENDERED)

    def _dry_run_finish(self, job: Job) -> None:
        ctx = self.ctx
        if ctx.artifacts_dir:
            dest = Path(ctx.artifacts_dir) / job.dedupe_key.replace(":", "_")
            dest.mkdir(parents=True, exist_ok=True)
            for p in job.local_files:
                shutil.copy2(p, dest / Path(p).name)
            (dest / "caption_ig.txt").write_text(job.caption_ig, encoding="utf-8")
            (dest / "caption_fb.txt").write_text(job.caption_fb, encoding="utf-8")
        ctx.store.append_dry_run({
            "dedupe_key": job.dedupe_key, "pillar": job.pillar, "at": iso(ctx.now), "title": job.title,
            "slides": len(job.local_files), "collaborators": job.collaborators, "caption_ig": job.caption_ig,
        })
        n = len(job.local_files)
        link = str((job.data or {}).get("link", ""))
        header = f"Vista previa · {job.pillar}: {job.title} ({n} {'slide' if n == 1 else 'slides'})"
        if link:
            header += f"\nFuente: {link}"
        if approvals.mode(ctx) == "approval" or (job.data or {}).get("pedido"):
            approvals.request(ctx, job, dry=True)   # botones de práctica: en DRY_RUN nunca se publica
        else:
            ctx.notifier.send_preview(job.local_files, header, job.caption_ig)
        job.ig_status = job.fb_status = "SKIPPED"
        self._set(job, JobState.DONE)
        job.counted = True   # en dry-run no suma al tope real

    def _upload(self, job: Job, keep_state: bool = False) -> None:
        ctx = self.ctx
        assert ctx.media is not None
        folder = str(ctx.settings.get("media", "folder", "football-bot"))
        urls = []
        try:
            for i, p in enumerate(job.local_files, 1):
                url = ctx.media.upload(Path(p), safe_public_id(job.dedupe_key, i, folder))
                ctx.media.verify(url)
                urls.append(url)
        except MediaError as exc:
            job.last_error = str(exc)
            job.errors += 1
            breakers.failure(ctx, "media", str(exc))
            if job.errors >= 3:
                self._fail(job, f"subida de medios falló: {exc}")
            return
        job.media_urls = urls
        if not keep_state:
            self._set(job, JobState.UPLOADED)

    def _ig_attempt_allowed(self, job: Job) -> bool:
        today = self.ctx.today_py
        if job.ig_attempts_date_py != today:
            job.ig_attempts_date_py, job.ig_container_attempts = today, 0
        return job.ig_container_attempts < int(self.cfg.get("max_container_attempts_per_day", 2))

    def _ig_children(self, job: Job) -> None:
        ctx = self.ctx
        assert ctx.ig is not None
        if self._expired(job):
            self._fail(job, "caducó antes de publicarse en Instagram", alert=False)
            return
        usage, total = ctx.ig.publishing_limit()
        if usage >= total - int(self.cfg.get("quota_safety_margin", 2)):
            ctx.publish_blocked = True
            ctx.notifier.send("WARN", f"Cupo de publicación de IG casi agotado ({usage}/{total}).",
                              state=ctx.state, alert_key="ig_quota", now=ctx.now)
            raise PublishBlocked("cupo IG")
        if self._already_on_instagram(job):
            return
        if not self._ig_attempt_allowed(job):
            self._fail(job, f"se alcanzó el máximo de {int(self.cfg.get('max_container_attempts_per_day', 2))} "
                             "intentos de creación de contenedores hoy")
            return
        job.ig_container_attempts += 1
        if len(job.media_urls) > 1:
            job.ig_children = [ctx.ig.create_carousel_item(u) for u in job.media_urls]
        self._set(job, JobState.CHILDREN_CREATED)
        self._checkpoint(job, "children")

    def _ig_parent(self, job: Job) -> None:
        ctx = self.ctx
        assert ctx.ig is not None
        container, dropped = ctx.ig.create_parent(job.media_urls, job.ig_children, job.caption_ig, job.collaborators)
        job.ig_container = container
        if dropped:
            job.collab_dropped = True
            ctx.notifier.send("WARN", f"{job.dedupe_key}: la invitación de colaboración falló; se publica sin "
                              f"collaborators ({', '.join(job.collaborators)}).", state=ctx.state,
                              alert_key="collab_dropped", now=ctx.now)
        self._set(job, JobState.PARENT_CREATED)
        self._checkpoint(job, "parent")

    def _verify_wait(self) -> timedelta:
        return timedelta(minutes=float(self.cfg.get("publish_verify_wait_minutes", 10)))

    def _already_on_instagram(self, job: Job) -> bool:
        """Antes de crear OTRO contenedor: ¿la pieza ya salió en el feed de IG?

        Meta a veces devuelve error en media_publish (p. ej. código 4, «Application request limit
        reached») y publica igual. Si volviéramos a publicar, saldría duplicada. Por eso:
        - si ya hubo un intento de publicar, se busca el post en el feed (si la consulta falla, se
          espera: nunca se republica a ciegas) y se espera un rato a que el feed se refleje;
        - en una pieza nueva también se busca por caption idéntico (red de seguridad entre jobs).
        Devuelve True si no hay que seguir (ya salió, o hay que esperar).
        """
        ctx = self.ctx
        assert ctx.ig is not None
        if job.ig_publish_attempts > 0:
            if self._recover_published(job):
                return True
            last = parse_iso(job.ig_publish_last_at)
            if last and ctx.now - last < self._verify_wait():
                log.info("%s: se intentó publicar hace poco y el post aún no aparece; se espera", job.dedupe_key)
                return True
            return False
        try:
            return self._recover_published(job)
        except MetaError as exc:
            if exc.kind in (ErrorKind.TOKEN, ErrorKind.PERMISSION):
                raise
            log.warning("%s: no se pudo revisar duplicados en IG (%s)", job.dedupe_key, exc)
            return False

    def _recover_published(self, job: Job) -> bool:
        ctx = self.ctx
        assert ctx.ig is not None
        media_id = ctx.ig.find_recent_by_ref(job.ref, job.caption_ig)
        if media_id:
            log.warning("%s ya estaba publicado (recuperado por ref %s)", job.dedupe_key, job.ref)
            job.ig_media_id = media_id
            job.ig_permalink = ctx.ig.permalink(media_id)
            job.ig_status = "DONE"
            self._count(job)
            self._set(job, JobState.PUBLISHED_IG)
            self._checkpoint(job, "recovered")
            return True
        return False

    def _orphan_published(self, job: Job) -> None:
        ctx = self.ctx
        job.last_error = "contenedor PUBLISHED pero no se encontró el post por ref"
        ctx.notifier.send("CRITICAL", f"{job.dedupe_key}: contenedor publicado sin media_id localizable. "
                          "Revisá IG a mano; no se republica.", state=ctx.state,
                          alert_key=f"orphan:{job.dedupe_key}", now=ctx.now)
        job.ig_status = "DONE"
        self._count(job)
        self._set(job, JobState.PUBLISHED_IG)

    def _ig_wait(self, job: Job) -> None:
        ctx = self.ctx
        assert ctx.ig is not None and job.ig_container
        status = ctx.ig.wait_ready(job.ig_container)
        if status == "FINISHED":
            self._set(job, JobState.READY)
        elif status == "PUBLISHED":
            if not self._recover_published(job):
                self._orphan_published(job)
        else:   # ERROR / EXPIRED → recrear (cuenta para el límite diario)
            if job.ig_publish_attempts > 0 and self._already_on_instagram(job):
                return
            log.warning("contenedor %s en %s: se recrea", job.ig_container, status)
            job.ig_container, job.ig_children = None, []
            self._set(job, JobState.UPLOADED)

    def _ig_publish(self, job: Job) -> None:
        ctx = self.ctx
        assert ctx.ig is not None and job.ig_container
        # recuperación: si un run anterior murió durante media_publish
        status = ctx.ig.status(job.ig_container)
        if status == "PUBLISHED":
            if not self._recover_published(job):
                self._orphan_published(job)   # nunca se vuelve a publicar un contenedor ya publicado
            return
        if job.ig_publish_attempts > 0 and self._recover_published(job):
            return   # un intento anterior dio error pero el post salió
        if status in ("ERROR", "EXPIRED"):
            if job.ig_publish_attempts > 0:
                last = parse_iso(job.ig_publish_last_at)
                if last and ctx.now - last < self._verify_wait():
                    return   # el feed puede tardar en reflejar el post: no se recrea todavía
            job.ig_container, job.ig_children = None, []
            self._set(job, JobState.UPLOADED)
            return
        if ctx.publish_blocked:
            raise PublishBlocked("publicaciones bloqueadas en este run")
        job.ig_publish_attempts += 1
        job.ig_publish_last_at = iso(ctx.now)
        self._checkpoint(job, "pre-publish")       # write-ahead
        media_id = ctx.ig.publish(job.ig_container)
        job.ig_media_id = media_id
        job.ig_status = "DONE"
        self._count(job)
        self._set(job, JobState.PUBLISHED_IG)
        self._checkpoint(job, "published-ig")      # crítico: si falla, bloquea el resto del run
        job.ig_permalink = ctx.ig.permalink(media_id)
        breakers.success(ctx, job.pillar)
        breakers.success(ctx, "ig")

    def _fb(self, job: Job) -> None:
        ctx = self.ctx
        if job.fb_status != "PENDING":
            self._set(job, JobState.DONE)
            return
        assert ctx.fb is not None
        now = ctx.now
        first = parse_iso(job.fb_first_attempt_at)
        window = timedelta(hours=float(self.cfg.get("fb_retry_window_hours", 6)))
        if job.fb_attempts >= int(self.cfg.get("fb_max_retries", 3)) or (first and now - first > window):
            job.fb_status = "FAILED"
            ctx.notifier.send("WARN", f"{job.dedupe_key}: Facebook falló tras {job.fb_attempts} intentos "
                              f"({job.last_error}). IG sí salió.", state=ctx.state,
                              alert_key=f"fb_fail:{job.dedupe_key}", now=now)
            self._set(job, JobState.DONE)
            return
        if job.fb_first_attempt_at is None:
            job.fb_first_attempt_at = iso(now)
        if job.fb_attempts > 0:
            # un intento anterior pudo salir aunque Meta respondiera error: no repetir el post
            try:
                found = ctx.fb.find_recent(job.caption_fb)
            except MetaError as exc:
                if exc.kind in (ErrorKind.TOKEN, ErrorKind.PERMISSION):
                    raise
                job.last_error = str(exc)[:500]
                return   # sin poder verificar, se espera al próximo run
            if found:
                log.warning("%s ya estaba en Facebook (%s)", job.dedupe_key, found)
                job.fb_post_id, job.fb_status = found, "DONE"
                self._count(job)
                self._set(job, JobState.DONE)
                return
        job.fb_attempts += 1
        try:
            job.fb_post_id = ctx.fb.publish(job.media_urls, job.caption_fb)
        except MetaError as exc:
            if exc.kind in (ErrorKind.TOKEN, ErrorKind.PERMISSION):
                raise
            job.last_error = str(exc)[:500]
            breakers.failure(ctx, "fb", str(exc))
            return   # se reintenta en el próximo run (IG nunca se reintenta por FB)
        job.fb_status = "DONE"
        self._count(job)   # si IG estaba desactivado, esta es la publicación que cuenta
        breakers.success(ctx, "fb")
        self._set(job, JobState.DONE)

    # ---- cierre ----------------------------------------------------------------------
    def _finalize(self, job: Job) -> None:
        ctx = self.ctx
        if job.state == JobState.DONE and not ctx.settings.dry_run:
            self._release_sources(job, failed=False)
            record = {
                "dedupe_key": job.dedupe_key, "pillar": job.pillar, "published_at": iso(ctx.now),
                "ig_media_id": job.ig_media_id, "ig_permalink": job.ig_permalink, "fb_post_id": job.fb_post_id,
                "collaborators": [] if job.collab_dropped else job.collaborators,
                "topic_key": job.topic_key, "title": job.title,
                "ig_status": job.ig_status, "fb_status": job.fb_status,
            }
            ctx.store.append_published(record)
            collab = ""
            if job.collaborators:
                collab = " · collab: " + ("descartada" if job.collab_dropped else "invitación enviada")
            ctx.notifier.send(
                "INFO",
                f"✅ {job.pillar}: {job.title}\nIG: {job.ig_permalink or job.ig_status}\n"
                f"FB: {job.fb_post_id or job.fb_status}{collab}",
            )
        elif job.state == JobState.DONE and ctx.settings.dry_run:
            self._release_sources(job, failed=False)
        with contextlib.suppress(PublishBlocked):
            self._checkpoint(job, job.state.value.lower())


def cleanup_jobs(ctx: Context, keep_hours: float) -> int:
    """Elimina de state.json los jobs terminales con más de `keep_hours`."""
    now: datetime = ctx.now
    removed = 0
    for key in list(ctx.state.jobs):
        job = ctx.state.jobs[key]
        upd = parse_iso(job.updated_at)
        if job.state in TERMINAL and upd is not None and now - upd > timedelta(hours=keep_hours):
            del ctx.state.jobs[key]
            removed += 1
    return removed
