"""Registro del gasto de IA por pieza: Gemini gratis no consume el tope, reporte por tipo de pieza."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from bot.ai import usage
from bot.ai.gemini import GeminiAI
from bot.ai.quota import GeminiQuota
from bot.app import fix_old_ai_counter, make_usage_cb
from bot.context import Context
from bot.pillars.base import Candidate

PIEZA = {"pilar": "PREVIA", "slides": [{"titulo": "Olimpia vs Cerro", "cuerpo": "A las 20:00",
                                        "dato_destacado": None}],
         "caption": "Clásico", "hashtags": ["a", "b", "c", "d", "e"], "datos_usados": []}


def _gemini(ctx: Context) -> GeminiAI:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(PIEZA)}]}}],
            "usageMetadata": {"promptTokenCount": 2000, "candidatesTokenCount": 300, "thoughtsTokenCount": 200}})
    quota = GeminiQuota({}, {}, today=lambda: "2026-12-13")
    return GeminiAI(ctx.settings.section("ai"), "k", on_usage=make_usage_cb(ctx), quota=quota,
                    client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)


def test_gemini_gratis_registra_pieza_y_no_gasta_tope(ctx: Context) -> None:
    ai = _gemini(ctx)
    cand = Candidate(dedupe_key="PREVIA:1", pillar="PREVIA", priority_score=70, title="x", template="previa",
                     expires_at=datetime.now(UTC) + timedelta(hours=1), data={"hora_py": "20:00"}, n_slides=1)
    ai.write(cand)
    recs = ctx.store.read_ai_usage()
    assert len(recs) == 1
    r = recs[0]
    assert r["pieza"] == "previa" and r["proveedor"] == "gemini" and r["modelo"] == "gemini-3.8-flash"
    assert r["tokens_in"] == 2000 and r["tokens_out"] == 500          # el "pensamiento" cuenta como salida
    assert r["usd_real"] == 0 and r["usd_lista"] == round((2000 * 0.75 + 500 * 3.75) / 1e6, 6)
    assert ctx.state.daily.anthropic_cost_usd == 0 and ctx.ai_budget_ok()
    assert "key" not in json.dumps(r).lower()


def test_claude_cuenta_como_costo_real(ctx: Context) -> None:
    cb = make_usage_cb(ctx)
    with usage.pieza("noticia"):
        cb("claude-sonnet-5-5", 100_000, 10_000, 0, 0)
    r = ctx.store.read_ai_usage()[0]
    assert r["pieza"] == "noticia" and r["usd_real"] == r["usd_lista"] == 0.3
    assert ctx.state.daily.anthropic_cost_usd == 0.3


def test_pieza_de_distingue_tipos() -> None:
    def c(pillar: str, data: dict[str, Any], key: str = "K") -> Candidate:
        return Candidate(dedupe_key=key, pillar=pillar, priority_score=1, title="t", template="x",
                         expires_at=datetime.now(UTC), data=data, n_slides=1)
    assert usage.pieza_de(c("HISTORIA_DATO", {"formato": "dato"})) == "dato_curioso"
    assert usage.pieza_de(c("HISTORIA_DATO", {"formato": "historia"})) == "historia"
    assert usage.pieza_de(c("HISTORIA_DATO", {}, key="PEDIDO:abc")) == "pedido"
    assert usage.pieza_de(c("POST_PARTIDO", {})) == "resultado"
    assert usage.pieza_de(c("NOTICIA", {})) == "noticia"


def test_reporte_por_pieza(ctx: Context) -> None:
    hoy = ctx.clock.today_local()
    cfg = ctx.settings.section("ai")
    recs = [usage.make_record(cfg, ctx.now, hoy, "gemini-3.5-flash-lite", 3000, 200, label="filtro_noticias")
            for _ in range(5)]
    recs.append(usage.make_record(cfg, ctx.now, hoy, "gemini-3.8-flash", 1500, 600, label="historia"))
    recs.append(usage.make_record(cfg, ctx.now, hoy - timedelta(days=3), "gemini-3.8-flash", 1500, 600,
                                  label="noticia"))
    txt = usage.reporte(recs, hoy)
    assert "Hoy" in txt and "Últimos 7 días" in txt
    assert txt.index("noticias (filtro") < txt.index("historia")       # ordenado por tokens
    assert "Costo real: 0.000 USD" in txt
    assert "más tokens usa: noticias (filtro/clasificación)" in txt
    assert usage.reporte([], hoy).count("sin llamadas") == 2


def test_corrige_contador_viejo(ctx: Context) -> None:
    ctx.settings.llm_provider = "gemini"
    ctx.state.daily.anthropic_cost_usd = 1.00323
    fix_old_ai_counter(ctx)
    assert ctx.state.daily.anthropic_cost_usd == 0 and ctx.state.daily.ia_costo_lista_usd == 1.00323
    assert ctx.ai_budget_ok()


def test_poda_del_registro(ctx: Context) -> None:
    cfg = ctx.settings.section("ai")
    viejo = usage.make_record(cfg, ctx.now - timedelta(days=200), ctx.clock.today_local(), "gemini-x", 1, 1)
    ctx.store.append_ai_usage(viejo)
    ctx.store.append_ai_usage(usage.make_record(cfg, ctx.now, ctx.clock.today_local(), "gemini-x", 1, 1))
    assert ctx.store.prune_ai_usage(ctx.now, 120) == 1
    assert len(ctx.store.read_ai_usage()) == 1
