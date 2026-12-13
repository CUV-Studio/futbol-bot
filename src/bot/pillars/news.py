"""Pilar A: noticias de última hora desde RSS, con dedupe en 2 niveles y filtro de relevancia."""

from __future__ import annotations

import logging
from datetime import timedelta

from ..ai.client import AIRefusal
from ..ai.validators import PiezaInvalida
from ..clock import iso, parse_iso
from ..context import Context
from ..sources.rss import NewsItem
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)


def _prune(ctx: Context) -> dict[str, str]:
    cfg = ctx.settings.section("news")
    now = ctx.now
    ttl = timedelta(days=int(ctx.settings.get("state", "seen_news_ttl_days", 7)))
    seen = {k: v for k, v in ctx.store.load_seen().items() if (t := parse_iso(v)) and now - t < ttl}
    horizon = timedelta(hours=int(cfg.get("semantic_dedupe_hours", 48)))
    ctx.state.recent_titles = [
        r for r in ctx.state.recent_titles if (t := parse_iso(r.get("at"))) and now - t < horizon
    ]
    pend_h = timedelta(hours=int(cfg.get("cross_source_hours", 6)))
    ctx.state.news_pending = [
        p for p in ctx.state.news_pending if (t := parse_iso(p.get("at"))) and now - t < pend_h
    ]
    return seen


def news_candidates(ctx: Context) -> int:
    if ctx.rss is None or ctx.classifier is None:
        return 0
    cfg = ctx.settings.section("news")
    now = ctx.now
    seen = _prune(ctx)
    items, degraded = ctx.rss.fetch_all(ctx.state.feeds, now)
    for name in degraded:
        ctx.notifier.send("WARN", f"El feed {name} falló 5 veces seguidas: queda en modo degradado (reintento cada hora).",
                          state=ctx.state, alert_key=f"feed_degraded:{name}", now=now)

    max_age = timedelta(hours=float(cfg.get("max_age_hours", 3)))
    fresh: list[NewsItem] = []
    for it in items:
        keys = (f"u:{it.url_hash}", f"t:{it.title_hash}")
        is_new = not any(k in seen for k in keys)
        for k in keys:
            seen.setdefault(k, iso(now) or "")
        if not is_new:
            continue
        if it.published is not None and now - it.published > max_age:
            continue
        fresh.append(it)
    ctx.store.save_seen(seen)

    if not ctx.ai_budget_ok():
        log.info("presupuesto de IA agotado: se omite la clasificación de noticias")
        return 0
    fresh.sort(key=lambda i: (-(i.weight), -(i.published.timestamp() if i.published else now.timestamp())))
    limit = int(cfg.get("max_items_to_classify", 5))
    retry_later: list[NewsItem] = list(fresh[limit:])   # no entran en esta vuelta: quedan para la próxima
    fresh = fresh[:limit]
    n = 0
    fails = 0
    pending = ctx.state.news_pending
    for i, it in enumerate(fresh):
        if fails >= 2:
            log.warning("la IA no responde: se deja la clasificación para la próxima vuelta")
            retry_later += fresh[i:]
            break
        recent = [str(r["title"]) for r in ctx.state.recent_titles]
        pending_titles = [str(p["title"]) for p in pending]
        try:
            c = ctx.classifier.classify(it.title, it.summary, recent + pending_titles)
        except (AIRefusal, PiezaInvalida) as exc:
            log.info("clasificación descartada: %s", exc)
            if "sin respuesta" in str(exc) or "HTTP 5" in str(exc) or "HTTP 429" in str(exc):
                fails += 1
                retry_later.append(it)
            continue
        status = "descartada"
        reason = c.motivo
        # ¿coincide con una noticia pendiente de confirmación por segunda fuente?
        match_pending = None
        if c.es_duplicado and c.duplicado_de and c.duplicado_de > len(recent):
            idx = c.duplicado_de - len(recent) - 1
            if 0 <= idx < len(pending):
                match_pending = pending[idx]
        if match_pending is not None:
            feeds = set(match_pending.get("feeds", []))
            if it.feed not in feeds:
                feeds.add(it.feed)
                match_pending["feeds"] = sorted(feeds)
                if len(feeds) >= 2:
                    orig = NewsItem(**match_pending["item"])
                    if _enqueue_item(ctx, orig, int(match_pending["score"]), str(match_pending["categoria"]),
                                     list(match_pending["entidades"]), sources=sorted(feeds)):
                        n += 1
                    pending.remove(match_pending)
            continue
        if c.es_duplicado:
            reason = "duplicada (semántica)"
        elif not c.relevante or c.score < int(cfg.get("min_score", 75)) or c.categoria == "rumor":
            reason = f"irrelevante o rumor (score {c.score}, {c.categoria})"
        elif c.categoria == "fichaje_oficial" and not c.es_oficial:
            reason = "fichaje no oficial"
        elif c.categoria in ("fichaje_oficial", "lesion") and not it.trusted:
            pending.append({
                "title": it.title, "at": iso(now), "feeds": [it.feed], "score": c.score,
                "categoria": c.categoria, "entidades": c.entidades,
                "item": {**it.__dict__, "published": it.published},
            })
            reason = "esperando segunda fuente"
            status = "pendiente"
        else:
            if _enqueue_item(ctx, it, c.score, c.categoria, c.entidades, sources=[it.feed]):
                n += 1
                status = "encolada"
        ctx.state.recent_titles.append({"title": it.title, "at": iso(now) or "", "status": status})
        if status == "descartada":
            log.info("noticia descartada: %s (%s)", it.title[:80], reason)
    if retry_later:   # no quedan como vistas: se reintentan en la próxima vuelta
        for it in retry_later:
            seen.pop(f"u:{it.url_hash}", None)
            seen.pop(f"t:{it.title_hash}", None)
        ctx.store.save_seen(seen)
    return n


def _enqueue_item(ctx: Context, it: NewsItem, score: int, categoria: str, entidades: list[str],
                  sources: list[str]) -> bool:
    now = ctx.now
    max_age = timedelta(hours=float(ctx.settings.get("news", "max_age_hours", 3)))
    base = it.published if it.published else now
    if isinstance(base, str):
        base = parse_iso(base) or now
    expires = max(base + max_age, now + timedelta(minutes=30))
    # Texto del artículo original: la pieza solo puede usar hechos de acá (título + resumen + texto_fuente).
    texto = ""
    if ctx.rss is not None and it.link and ctx.settings.get("news", "fetch_article", True):
        texto = ctx.rss.fetch_article(it.link, int(ctx.settings.get("news", "article_max_chars", 2500)))
    body_len = len(texto) + len(it.summary)
    n_slides = 3 if body_len >= 900 else 2 if body_len >= 300 else 1
    label = ctx.rss.label(sources[0]) if ctx.rss is not None and sources else ""
    cand = Candidate(
        dedupe_key=f"NEWS:{it.url_hash}",
        pillar="NOTICIA",
        priority_score=max(75, min(99, score)),
        expires_at=expires,
        title=it.title,
        template="noticia",
        data={
            "title": it.title, "summary": it.summary, "source_label": "Último momento",
            "fuentes": sources, "categoria": categoria, "entidades": entidades,
            "published": iso(it.published) if it.published and not isinstance(it.published, str) else it.published,
            "texto_fuente": texto, "fuente": label, "link": it.link,
        },
        n_slides=n_slides,
        meta={"link": it.link},
    )
    ok = enqueue(ctx, cand)
    if ok:
        ctx.state.recent_titles.append({"title": it.title, "at": iso(now) or "", "status": "encolada"})
    return ok
