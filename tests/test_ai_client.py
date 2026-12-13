"""El cliente de IA arma bien las peticiones del SDK y aplica validaciones (API simulada, sin red)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import anthropic
import httpx2

from bot.ai.client import ClaudeAI
from bot.config import load_settings
from bot.pillars.base import Candidate


class Fake:
    """Transporte HTTP falso para el SDK: devuelve respuestas en orden y guarda las peticiones."""

    def __init__(self, *payloads: dict[str, Any]) -> None:
        self.payloads = list(payloads)
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=self.payloads.pop(0))

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(api_key="sk-test", max_retries=0,
                                   http_client=httpx2.Client(transport=httpx2.MockTransport(self)))


def message(payload: dict[str, Any], stop: str = "end_turn") -> dict[str, Any]:
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0}}


GOOD = {"pilar": "PREVIA", "slides": [{"titulo": "Olimpia vs Cerro", "cuerpo": "Hoy a las 20:00",
                                       "dato_destacado": None}],
        "caption": "Se viene el clásico", "hashtags": ["a", "b", "c", "d", "e"], "datos_usados": ["hora"]}


def cand() -> Candidate:
    return Candidate(dedupe_key="PREVIA:1", pillar="PREVIA", priority_score=70,
                     expires_at=datetime.now(UTC) + timedelta(hours=1), title="Olimpia vs Cerro",
                     template="previa", data={"hora_py": "20:00"})


def test_redactor_reintenta_con_el_error_y_registra_costo() -> None:
    bad = dict(GOOD, slides=[{"titulo": "x", "cuerpo": "Hoy a las 21:00", "dato_destacado": None}])
    fake = Fake(message(bad), message(GOOD))
    costs: list[float] = []
    s = load_settings({})
    ai = ClaudeAI(s.section("ai"), "sk-test", on_usage=lambda m, i, o, cr, cw: costs.append(i + o),
                  client=fake.client())
    piece = ai.write(cand())
    assert piece.slides[0].cuerpo == "Hoy a las 20:00"
    assert len(fake.bodies) == 2 and len(costs) == 2
    body = fake.bodies[0]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["output_config"]["effort"] == "medium" and "format" in body["output_config"]
    assert body["fallbacks"] == "default"
    assert "temperature" not in body
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    second = fake.bodies[1]
    assert "21" in second["messages"][0]["content"]   # el reintento lleva el error concreto


def test_clasificador_haiku_effort_low() -> None:
    out = {"relevante": True, "score": 80, "categoria": "resultado", "entidades": ["Olimpia"],
           "es_oficial": False, "es_duplicado": False, "duplicado_de": None, "motivo": "ok"}
    fake = Fake(message(out))
    ai = ClaudeAI(load_settings({}).section("ai"), "sk-test", client=fake.client())
    c = ai.classify("Olimpia ganó", "resumen", ["otro titular"])
    assert c.score == 80
    body = fake.bodies[0]
    assert body["model"] == "claude-haiku-5-5" and body["output_config"]["effort"] == "low"
