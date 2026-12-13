"""Cupo gratis de Gemini: reparto por tarea, cadena de modelos, 429, lotes, cache y respaldo sin IA."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from bot.ai.gemini import GeminiAI
from bot.ai.heuristics import HeuristicClassifier, find_similar, similarity
from bot.ai.quota import GeminiQuota, parse_429
from bot.context import Context
from bot.pillars.base import Candidate
from bot.sources.rss import NewsItem

FLASH, LITE = "gemini-3.8-flash", "gemini-3.5-flash-lite"
DAILY_429 = json.dumps({"error": {"code": 429, "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}]}})
MINUTE_429 = json.dumps({"error": {"code": 429, "details": [
    {"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
    {"retryDelay": "7s"}]}})
PIEZA = {"pilar": "PREVIA", "slides": [{"titulo": "Olimpia vs Cerro", "cuerpo": "A las 20:00",
                                        "dato_destacado": None}],
         "caption": "Clásico", "hashtags": ["a", "b", "c", "d", "e"], "datos_usados": []}


def ok(payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                                                     "content": {"parts": [{"text": json.dumps(payload)}]}}]})


def make(handler: Any, store: dict[str, Any] | None = None, alerts: list[tuple[str, str, str]] | None = None,
         cache: dict[str, Any] | None = None) -> GeminiAI:
    quota = GeminiQuota({}, store if store is not None else {}, today=lambda: "2026-12-13")
    return GeminiAI({}, "k", client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None,
                    quota=quota, alert=(lambda *a: alerts.append(a)) if alerts is not None else None, cache=cache)


def cand(key: str = "PREVIA:1", pillar: str = "PREVIA", data: dict[str, Any] | None = None, n: int = 1) -> Candidate:
    return Candidate(dedupe_key=key, pillar=pillar, priority_score=70, title="Olimpia vs Cerro", template="previa",
                     expires_at=datetime.now(UTC) + timedelta(hours=1), data=data or {"hora_py": "20:00"},
                     n_slides=n)


def test_parse_429_distingue_dia_y_minuto() -> None:
    assert parse_429(DAILY_429)[0] is True
    daily, wait = parse_429(MINUTE_429)
    assert daily is False and wait == 7.0


def test_reparto_por_tarea() -> None:
    q = GeminiQuota({}, {}, today=lambda: "d1")
    assert q.chain("redaccion") == [FLASH, LITE]
    assert q.chain("clasificacion") == [LITE]          # la clasificación no gasta el cupo chico del flash
    assert q.cap(FLASH, "redaccion") == 14 and q.cap(LITE, "clasificacion") == 250
    for _ in range(14):
        q.count(FLASH, "redaccion")
    assert q.chain("redaccion") == [LITE] and q.chain("audio") == [FLASH, LITE]   # al audio le queda su parte


def test_cambio_de_dia_guarda_historial() -> None:
    day = {"v": "d1"}
    store: dict[str, Any] = {}
    hist: list[dict[str, Any]] = []
    q = GeminiQuota({}, store, today=lambda: day["v"], history=hist)
    q.count(LITE, "clasificacion")
    q.event("plantilla")
    day["v"] = "d2"
    assert q.used(LITE) == 0
    assert hist == [{"dia": "d1", "usado": {LITE: {"clasificacion": 1}}, "agotado": {}, "eventos": {"plantilla": 1}}]


def test_429_diario_pasa_al_siguiente_modelo() -> None:
    urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        urls.append(req.url.path)
        if FLASH in req.url.path:
            return httpx.Response(429, text=DAILY_429)
        return ok(PIEZA)

    store: dict[str, Any] = {}
    ai = make(handler, store)
    assert ai.write(cand()).slides[0].titulo == "Olimpia vs Cerro"
    assert len(urls) == 2 and FLASH in urls[0] and LITE in urls[1]   # sin reintentos inútiles sobre el flash
    assert store["agotado"] == {FLASH: "cupo diario"} and store["usado"] == {LITE: {"redaccion": 1}}
    ai.write(cand("PREVIA:2", data={"hora_py": "20:00", "estadio": "Defensores"}))
    assert FLASH not in urls[2]                                       # el resto del día ni lo intenta


def test_429_por_minuto_espera_y_reintenta() -> None:
    calls = {"n": 0}
    waits: list[float] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, text=MINUTE_429) if calls["n"] == 1 else ok(PIEZA)

    ai = make(handler)
    ai.sleep = waits.append
    ai.write(cand())
    assert calls["n"] == 2 and any(w >= 7 for w in waits)


def test_sin_cupo_usa_plantilla_y_avisa_una_vez() -> None:
    alerts: list[tuple[str, str, str]] = []
    ai = make(lambda req: httpx.Response(429, text=DAILY_429), alerts=alerts)
    news = cand("NEWS:1", "NOTICIA", {"title": "Olimpia confirmó a su nuevo DT", "summary": "El club lo anunció hoy.",
                                       "texto_fuente": "El club anunció la llegada del entrenador por dos temporadas. "
                                                       "La presentación será el lunes en el estadio del club."}, n=2)
    piece = ai.write(news)
    assert piece.datos_usados == ["plantilla sin IA"] and len(piece.slides) == 2
    assert ai.quota.store["eventos"]["plantilla"] == 1
    c = ai.classify("Paraguay convocó a Almirón", "", [])
    assert c.relevante and c.motivo.startswith("sin IA")
    assert [a[2] for a in alerts] == ["gemini_sin_cupo:2026-12-13"] * len(alerts) and alerts


def test_clave_invalida_avisa_critico() -> None:
    alerts: list[tuple[str, str, str]] = []
    ai = make(lambda req: httpx.Response(400, text='{"error": {"message": "API key not valid"}}'), alerts=alerts)
    piece = ai.write(cand())
    assert piece.datos_usados == ["plantilla sin IA"]
    assert alerts[0][0] == "CRITICAL" and alerts[0][2] == "gemini_clave"


def test_cache_no_repite_el_pedido() -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return ok(PIEZA)

    cache: dict[str, Any] = {}
    ai = make(handler, cache=cache)
    ai.write(cand())
    ai.write(cand())
    assert calls["n"] == 1 and len(cache) == 1 and ai.quota.store["eventos"]["cache"] == 1


def test_clasificacion_en_lote_un_solo_pedido() -> None:
    calls: list[str] = []
    base = {"relevante": True, "score": 80, "categoria": "otro", "entidades": [], "es_oficial": False,
            "es_duplicado": False, "duplicado_de": None, "motivo": "ok"}

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return ok({"items": [{**base, "n": 1}, {**base, "n": 3, "relevante": False}]})   # se saltea el 2

    ai = make(handler)
    out = ai.classify_batch([("Olimpia campeón", "a"), ("Messi renovó con Inter Miami", "b"),
                             ("Partido de vóley", "c")], ["otro titular"])
    assert len(calls) == 1 and LITE in calls[0]          # 3 noticias, 1 pedido, en el modelo de clasificación
    assert [c.relevante for c in out] == [True, True, False]
    assert out[1].motivo.startswith("sin IA")             # el salteado se resolvió sin otro pedido


def test_heuristica_conservadora() -> None:
    h = HeuristicClassifier(extra_paraguay=["Miguel Almirón"])
    assert h.classify("Miguel Almirón marcó un golazo", "", []).relevante
    assert not h.classify("Real Madrid podría fichar a un juvenil", "", []).relevante   # rumor
    assert not h.classify("Torneo de pádel en Madrid", "", []).relevante
    assert similarity("Olimpia venció a Cerro en el clásico", "Clásico: Olimpia venció a Cerro Porteño") >= 0.6
    assert find_similar("Olimpia venció a Cerro en el clásico", ["Otro tema", "Olimpia venció a Cerro"]) == 2


class FakeRSS:
    def __init__(self, items: list[NewsItem]) -> None:
        self.items = items

    def fetch_all(self, feeds: Any, now: datetime) -> tuple[list[NewsItem], list[str]]:
        return self.items, []

    def fetch_article(self, url: str, max_chars: int = 2500) -> str:
        return ""

    def label(self, feed: str) -> str:
        return feed


class BatchClassifier:
    def __init__(self) -> None:
        self.batches: list[int] = []

    def classify(self, title: str, summary: str, recent: list[str]) -> Any:
        raise AssertionError("debe usar lotes")

    def classify_batch(self, items: list[tuple[str, str]], recent: list[str]) -> list[Any]:
        self.batches.append(len(items))
        return [HeuristicClassifier().classify(t, s, recent) for t, s in items]


def test_noticias_en_lote_y_parecidas_sin_ia(ctx: Context) -> None:
    from bot.pillars import news

    def item(i: int, title: str, feed: str = "abc") -> NewsItem:
        return NewsItem(feed=feed, title=title, link=f"https://x/{i}", canonical=f"https://x/{i}", summary="",
                        published=ctx.now, trusted=True, weight=1.0)

    ctx.state.recent_titles = [{"title": "Olimpia venció a Cerro en el clásico", "at": ctx.now.isoformat(),
                                "status": "encolada"}]
    items = [item(0, "Clásico: Olimpia venció a Cerro Porteño")]   # ya cubierta: no gasta IA
    titles = ["Paraguay convoca a Almirón", "Libertad presenta refuerzo", "Guaraní cambia de entrenador",
              "Messi renueva contrato", "Haaland lesionado tres semanas", "Liverpool gana la Premier",
              "Boca Juniors elige presidente", "Flamengo campeón brasileño", "Chelsea despide técnico",
              "Mbappé supera récord goleador"]
    items += [item(i, t) for i, t in enumerate(titles, 1)]
    ctx.rss = FakeRSS(items)  # type: ignore[assignment]
    clf = BatchClassifier()
    ctx.classifier = clf  # type: ignore[assignment]
    news.news_candidates(ctx)
    assert clf.batches == [8, 2]           # 10 noticias = 2 pedidos (antes eran 10, y solo 5 por vuelta)
    assert ctx.state.recent_titles[1]["status"] == "descartada"
