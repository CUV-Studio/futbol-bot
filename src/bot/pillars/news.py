"""Pilar A: noticias de última hora desde RSS, con dedupe en 2 niveles y filtro de relevancia."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from .. import learning
from ..ai.client import AIRefusal
from ..ai.heuristics import HeuristicClassifier, find_similar
from ..ai.schemas import Clasificacion
from ..ai.validators import PiezaInvalida
from ..clock import iso, parse_iso
from ..context import Context
from ..sources.rss import NewsItem
from ..women import TAG, is_women_news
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
    limit = int(cfg.get("max_items_to_classify", 16))
    retry_later: list[NewsItem] = list(fresh[limit:])   # no entran en esta vuelta: quedan para la próxima
    fresh = fresh[:limit]
    n = 0
    pending = ctx.state.news_pending
    threshold = float(cfg.get("similar_titles_threshold", 0.6))

    # 1) Sin gastar IA: los titulares casi iguales a uno ya visto (o entre sí) no se mandan a clasificar.
    to_classify: list[NewsItem] = []
    for it in fresh:
        pend = find_similar(it.title, [str(p["title"]) for p in pending], threshold)
        if pend is not None:   # misma noticia que una que espera segunda fuente: se confirma sin IA
            n += _match_pending(ctx, it, pending[pend - 1])
            continue
        seen_titles = [str(r["title"]) for r in ctx.state.recent_titles] + [t.title for t in to_classify]
        dup = find_similar(it.title, seen_titles, threshold)
        if dup is not None:
            log.info("noticia descartada sin IA (parecida a «%s»): %s", seen_titles[dup - 1][:60], it.title[:80])
            ctx.state.recent_titles.append({"title": it.title, "at": iso(now) or "", "status": "descartada"})
            continue
        to_classify.append(it)

    # 1b) Filtro liviano sin IA: solo gastan cupo las noticias que nombran algo nuestro (Paraguay, grandes, legionarios)
    #     o que son hechos concretos (fichaje oficial, lesión, resultado). Entran primero las de más puntaje.
    to_classify = _prefilter(ctx, to_classify, cfg)

    # 2) Clasificación en lotes (un pedido para varias noticias) con respaldo sin IA dentro del clasificador.
    recent = [str(r["title"]) for r in ctx.state.recent_titles]
    pending_titles = [str(p["title"]) for p in pending]
    results = _classify_all(ctx, to_classify, recent + pending_titles, int(cfg.get("classify_batch_size", 8)))
    ctx.state.daily.news_classified += len(to_classify)
    for it, c in zip(to_classify, results, strict=True):
        if c is None:   # la IA no respondió: se reintenta en la próxima vuelta
            retry_later.append(it)
            continue
        # dentro de la misma vuelta: si otra noticia del lote ya se encoló con un titular parecido, es duplicada
        added = [str(r["title"]) for r in ctx.state.recent_titles[len(recent):] if r.get("status") != "descartada"]
        if find_similar(it.title, added, threshold) is not None:
            ctx.state.recent_titles.append({"title": it.title, "at": iso(now) or "", "status": "descartada"})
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
            n += _match_pending(ctx, it, match_pending)
            continue
        if c.es_duplicado:
            reason = "duplicada (semántica)"
        elif not c.relevante or c.score < int(cfg.get("min_score", 75)) or c.categoria == "rumor" \
                or (c.categoria == "otro" and not c.motivo.startswith("sin IA")):
            # "otro" = no es un hecho deportivo (derechos de TV, plataformas, política, farándula): no se publica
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


def allowed_today(ctx: Context, cap: int, night_share: float = 0.2) -> int:
    """Noticias a la IA permitidas HASTA ahora: de 00:00 a 08:00 solo `night_share` del tope diario, el resto se
    reparte de 08:00 a 24:00. Antes el tope de 30 se agotaba con los feeds europeos de madrugada y el día quedaba ciego."""
    local = ctx.clock.to_local(ctx.now)
    h = local.hour + local.minute / 60
    night = cap * night_share
    if h < 8:
        return int(night * (h + 1) / 9) + 1   # un poco desde la hora 0, nunca más que `night` al llegar a las 8
    return int(night + (cap - night) * (h - 8) / 16) + 1


def _prefilter(ctx: Context, items: list[NewsItem], cfg: dict[str, Any]) -> list[NewsItem]:
    """Descarta sin IA lo que no nombra nada nuestro y respeta el tope diario de noticias que van a la IA."""
    if not items or not cfg.get("prefilter", True):
        return items
    heur = getattr(ctx.classifier, "fallback_classifier", None) or HeuristicClassifier()
    scored: list[tuple[int, NewsItem]] = []
    for it in items:
        h = heur.classify(it.title, it.summary, [])
        if h.relevante or h.categoria in ("fichaje_oficial", "lesion", "resultado"):
            scored.append((h.score, it))
        else:
            log.info("noticia descartada sin IA (sin palabras clave): %s", it.title[:80])
            ctx.state.recent_titles.append({"title": it.title, "at": iso(ctx.now) or "", "status": "descartada"})
    scored.sort(key=lambda x: -x[0])
    cap = int(cfg.get("max_classify_per_day", 120))
    room = max(0, min(cap, allowed_today(ctx, cap, float(cfg.get("night_share", 0.2)))) - ctx.state.daily.news_classified)
    if len(scored) > room:
        log.info("tope diario de noticias a la IA (%s): quedan %s sin clasificar", cap, len(scored) - room)
    return [it for _, it in scored[:room]]


def _match_pending(ctx: Context, it: NewsItem, match_pending: dict[str, Any]) -> int:
    """Otra fuente cuenta una noticia que esperaba confirmación: con 2 fuentes distintas se encola."""
    feeds = set(match_pending.get("feeds", []) or [])
    if it.feed in feeds:
        return 0
    feeds.add(it.feed)
    match_pending["feeds"] = sorted(feeds)
    if len(feeds) < 2:
        return 0
    n = 0
    orig = NewsItem(**match_pending["item"])
    if _enqueue_item(ctx, orig, int(match_pending["score"]), str(match_pending["categoria"]),
                     list(match_pending["entidades"]), sources=sorted(feeds)):
        n = 1
    ctx.state.news_pending.remove(match_pending)
    return n


def _classify_all(ctx: Context, items: list[NewsItem], recent: list[str],
                  batch_size: int) -> list[Clasificacion | None]:
    """Clasifica en lotes si el clasificador lo permite (Gemini); si no, de a una. None = reintentar después."""
    out: list[Clasificacion | None] = []
    batch_fn = getattr(ctx.classifier, "classify_batch", None)
    fails = 0
    step = max(1, batch_size) if batch_fn else 1
    for start in range(0, len(items), step):
        chunk = items[start:start + step]
        if fails >= 2:
            log.warning("la IA no responde: se deja la clasificación para la próxima vuelta")
            out += [None] * len(chunk)
            continue
        try:
            if batch_fn is not None:
                out += list(batch_fn([(it.title, it.summary) for it in chunk], recent))
            else:
                assert ctx.classifier is not None
                out.append(ctx.classifier.classify(chunk[0].title, chunk[0].summary, recent))
        except (AIRefusal, PiezaInvalida) as exc:
            log.info("clasificación descartada: %s", exc)
            transient = any(k in str(exc) for k in ("sin respuesta", "HTTP 5", "HTTP 429", "no respondió"))
            fails += int(transient)
            # una noticia rechazada por la IA se descarta; un corte de la API se reintenta en la próxima vuelta
            out += [None if transient else _DESCARTE] * len(chunk)
    return out


_DESCARTE = Clasificacion(relevante=False, score=0, categoria="otro", entidades=[], es_oficial=False,
                          es_duplicado=False, duplicado_de=None, motivo="la IA no la clasificó")


def _enqueue_item(ctx: Context, it: NewsItem, score: int, categoria: str, entidades: list[str],
                  sources: list[str]) -> bool:
    now = ctx.now
    # Lo aprendido de tus ❌ por el tema: entidades que no te interesan y medios que rechazás seguido.
    ok, score, why = learning.news_verdict(ctx, entidades, sources, score)
    if not ok:
        log.info("noticia descartada por lo aprendido: %s (%s)", it.title[:80], why)
        ctx.discard(f"NEWS:{it.url_hash}", f"aprendido: {why}")
        return False
    max_age = timedelta(hours=float(ctx.settings.get("news", "max_age_hours", 3)))
    base = it.published if it.published else now
    if isinstance(base, str):
        base = parse_iso(base) or now
    expires = max(base + max_age, now + timedelta(minutes=30))
    # Texto del artículo original: la pieza solo puede usar hechos de acá (título + resumen + texto_fuente).
    texto = ""
    if ctx.rss is not None and it.link and ctx.settings.get("news", "fetch_article", True):
        texto = ctx.rss.fetch_article(it.link, int(ctx.settings.get("news", "article_max_chars", 2500)))
    web_foto: dict[str, str] = {}
    if texto and ctx.rss is not None and ctx.settings.get("fotos", "web_con_credito", False) \
            and getattr(ctx.rss, "last_image", ""):
        web_foto = {"url": ctx.rss.last_image, "medio": ctx.rss.label(sources[0]) if sources else "", "link": it.link}
    body_len = len(texto) + len(it.summary)
    n_slides = 3 if body_len >= 900 else 2 if body_len >= 300 else 1
    label = ctx.rss.label(sources[0]) if ctx.rss is not None and sources else ""
    women = is_women_news(it.title, it.summary, texto)
    cand = Candidate(
        dedupe_key=f"NEWS:{it.url_hash}",
        pillar="NOTICIA",
        priority_score=max(75, min(99, score)),
        expires_at=expires,
        title=f"{TAG}: {it.title}" if women else it.title,
        template="noticia",
        data={
            "title": it.title, "summary": it.summary, "source_label": "Último momento",
            "fuentes": sources, "categoria": categoria, "entidades": entidades,
            "published": iso(it.published) if it.published and not isinstance(it.published, str) else it.published,
            "texto_fuente": texto, "fuente": label, "link": it.link, "women": women,
            **({"web_foto": web_foto} if web_foto else {}),
        },
        n_slides=n_slides,
        meta={"link": it.link},
    )
    ok = enqueue(ctx, cand)
    if ok:
        ctx.state.recent_titles.append({"title": it.title, "at": iso(now) or "", "status": "encolada"})
    return ok
