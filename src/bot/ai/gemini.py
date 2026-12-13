"""Proveedor de IA gratuito: Gemini API (plan gratuito de Google AI Studio) vía REST.

[VERIFICADO — ai.google.dev, Structured outputs: POST .../v1beta/models/{model}:generateContent,
header x-goog-api-key, generationConfig.responseFormat.text {mimeType, schema}]
Nota: en el plan gratuito Google puede usar los datos para mejorar sus productos (no mandamos nada privado).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from ..pillars.base import Candidate
from .client import AIRefusal, CostCallback, brief_for, expected_slides
from .schemas import Clasificacion, PedidoVoz, Pieza
from .validators import PiezaInvalida, validate_piece

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).parent / "prompts"
BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def inline_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema de Pydantic sin $defs/$ref (más compatible)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [resolve(v) for v in node]
        return node

    return dict(resolve(schema))


class GeminiAI:
    def __init__(self, cfg: dict[str, Any], api_key: str, on_usage: CostCallback | None = None,
                 client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.cfg = cfg
        self.sleep = sleep
        self.monotonic = monotonic
        self.min_interval = float(cfg.get("gemini_min_interval_seconds", 5))
        self._last_call = -1e9
        self._no_thinking_cfg = False
        self.key = api_key
        self.model = str(cfg.get("model_gemini", "gemini-3.8-flash"))
        self.client = client or httpx.Client(timeout=httpx.Timeout(90.0, connect=10.0))
        self.on_usage = on_usage
        self.system_writer = (PROMPTS / "system.md").read_text(encoding="utf-8")
        self.system_classifier = (PROMPTS / "classifier.md").read_text(encoding="utf-8")

    def _call(self, system: str, user: str, model_cls: type[BaseModel],
              extra_parts: list[dict[str, Any]] | None = None) -> BaseModel:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [*(extra_parts or []), {"text": user}]}],
            "generationConfig": {"responseFormat": {"text": {"mimeType": "APPLICATION_JSON",
                                                             "schema": inline_schema(model_cls)}}},
        }
        # Gemini 3 piensa en nivel "high" por defecto: lento (timeouts de 90 s). Para esto alcanza "low".
        level = str(self.cfg.get("gemini_thinking_level", "low") or "")
        if level and not self._no_thinking_cfg:
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": level}  # type: ignore[index]
        last = ""
        for attempt in range(3):
            wait = self.min_interval - (self.monotonic() - self._last_call)
            if wait > 0:
                self.sleep(wait)   # el plan gratis limita pedidos por minuto
            self._last_call = self.monotonic()
            try:
                r = self.client.post(f"{BASE}/{self.model}:generateContent", json=body,
                                     headers={"x-goog-api-key": self.key})
            except httpx.TransportError as exc:   # timeout o corte de red: reintentar, no tumbar el pilar
                last = f"Gemini sin respuesta ({type(exc).__name__})"
                if attempt < 2:
                    self.sleep(5.0 * (attempt + 1))
                continue
            if r.status_code in (429, 500, 503):
                last = f"Gemini HTTP {r.status_code}"
                try:
                    retry_after = float(r.headers.get("retry-after", "") or 0)
                except ValueError:
                    retry_after = 0
                if attempt < 2:
                    self.sleep(min(30.0, retry_after or (10.0 * (attempt + 1))))
                continue
            if r.status_code == 400 and "thinking" in r.text.lower() and "thinkingConfig" in body["generationConfig"]:
                log.warning("Gemini no acepta thinkingLevel: se reintenta sin él")
                self._no_thinking_cfg = True
                body["generationConfig"].pop("thinkingConfig", None)  # type: ignore[attr-defined]
                continue
            if r.status_code != 200:
                raise PiezaInvalida(f"Gemini HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            usage = data.get("usageMetadata", {})
            if self.on_usage:
                self.on_usage(self.model, int(usage.get("promptTokenCount", 0)),
                              int(usage.get("candidatesTokenCount", 0)), 0, 0)
            cands = data.get("candidates") or []
            if not cands:
                raise AIRefusal(f"Gemini bloqueó la respuesta: {data.get('promptFeedback')}")
            finish = cands[0].get("finishReason", "")
            if finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "RECITATION"):
                raise AIRefusal(f"Gemini: {finish}")
            text = "".join(p.get("text", "") for p in (cands[0].get("content") or {}).get("parts", []))
            try:
                return model_cls.model_validate(json.loads(text))
            except (json.JSONDecodeError, ValidationError) as exc:
                last = f"salida inválida ({finish}): {exc}"[:300]
                continue
        raise PiezaInvalida(last or "Gemini no respondió")

    def transcribe_pedido(self, audio: bytes, mime: str = "audio/ogg") -> PedidoVoz:
        """Nota de voz de Telegram (OGG/Opus) → transcripción + pedido estructurado, sin agregar nada."""
        import base64

        part = {"inlineData": {"mimeType": mime, "data": base64.b64encode(audio).decode()}}
        out = self._call((PROMPTS / "pedido_voz.md").read_text(encoding="utf-8"),
                         "Transcribí este audio y armá el pedido.", PedidoVoz, extra_parts=[part])
        assert isinstance(out, PedidoVoz)
        return out

    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion:
        recent = "\n".join(f"{i}. {t}" for i, t in enumerate(recent_titles[-60:], 1)) or "(ninguno)"
        user = (f"<titulares_recientes>\n{recent}\n</titulares_recientes>\n\n"
                f"<nuevo>\nTítulo: {title}\nResumen: {summary[:800]}\n</nuevo>")
        out = self._call(self.system_classifier, user, Clasificacion)
        assert isinstance(out, Clasificacion)
        return out

    def write(self, candidate: Candidate, feedback: str | None = None) -> Pieza:
        expected = expected_slides(candidate)
        for attempt in range(2):
            brief = brief_for(candidate)
            user = (f"Pilar: {candidate.pillar}\nInstrucciones: {brief}\nCantidad de slides: {candidate.n_slides}\n\n"
                    f"<datos>\n{json.dumps(candidate.data, ensure_ascii=False, default=str, indent=1)}\n</datos>")
            if feedback:
                user += f"\n\nTu intento anterior no pasó la validación. Corregí esto: {feedback}"
            piece = self._call(self.system_writer, user, Pieza)
            assert isinstance(piece, Pieza)
            piece.pilar = candidate.pillar
            piece.hashtags = [h.lstrip("#").replace(" ", "") for h in piece.hashtags]
            try:
                validate_piece(piece, expected_slides=expected, data=candidate.data, cfg=self.cfg)
                return piece
            except PiezaInvalida as exc:
                log.warning("pieza inválida (intento %s): %s", attempt + 1, exc)
                feedback = str(exc)
        raise PiezaInvalida(f"{candidate.dedupe_key}: {feedback}")
