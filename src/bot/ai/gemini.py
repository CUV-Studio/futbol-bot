"""Proveedor de IA gratuito: Gemini API (plan gratuito de Google AI Studio) vía REST.

[VERIFICADO — ai.google.dev, Structured outputs: POST .../v1beta/models/{model}:generateContent,
header x-goog-api-key, generationConfig.responseFormat.text {mimeType, schema}]
Nota: en el plan gratuito Google puede usar los datos para mejorar sus productos (no mandamos nada privado).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from ..pillars.base import Candidate
from . import usage as usage_log
from .client import AIRefusal, CostCallback, TemplateWriter, brief_for, expected_slides
from .heuristics import HeuristicClassifier
from .hooks import writer_prompt
from .quota import GeminiQuota, parse_429
from .schemas import CapturaNoticia, Clasificacion, FixtureImagen, PedidoVoz, Pieza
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


class IASinCupo(PiezaInvalida):
    """Ningún modelo de Gemini con cupo (o la API no responde): corresponde usar el respaldo sin IA."""


class _NextModel(Exception):
    """Este modelo no sirve ahora (sin cupo, caído o inexistente): probar el siguiente de la cadena."""


class ClasificacionN(Clasificacion):
    n: int   # número del <nuevo> al que corresponde


class ClasificacionLote(BaseModel):
    items: list[ClasificacionN]


Alert = Callable[[str, str, str], None]   # (nivel, texto, clave anti-spam)


class GeminiAI:
    def __init__(self, cfg: dict[str, Any], api_key: str, on_usage: CostCallback | None = None,
                 client: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic, *, quota: GeminiQuota | None = None,
                 alert: Alert | None = None, cache: dict[str, Any] | None = None,
                 fallback_classifier: HeuristicClassifier | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.cfg = cfg
        self.sleep = sleep
        self.monotonic = monotonic
        self.now = now
        self.min_interval = float(cfg.get("gemini_min_interval_seconds", 5))
        self.max_wait = float(cfg.get("gemini_max_wait_seconds", 60))
        self._last_call: dict[str, float] = {}
        self._no_thinking: set[str] = set()
        self.key = api_key
        self.model = str(cfg.get("model_gemini", "gemini-3.8-flash"))
        self.client = client or httpx.Client(timeout=httpx.Timeout(90.0, connect=10.0))
        self.on_usage = on_usage
        self.quota = quota or GeminiQuota(cfg)
        self.alert = alert
        self.cache: dict[str, Any] = cache if cache is not None else {}
        self.fallback_classifier = fallback_classifier or HeuristicClassifier()
        self.template_fallback = bool(cfg.get("plantilla_si_no_hay_cupo", True))
        self.system_writer = writer_prompt((PROMPTS / "system.md").read_text(encoding="utf-8"))
        self.system_classifier = (PROMPTS / "classifier.md").read_text(encoding="utf-8")

    # ---- llamadas a la API ----------------------------------------------------------------
    def _pace(self, model: str) -> None:
        """El plan gratis limita pedidos por minuto y por modelo: se espacian para no recibir 429."""
        interval = max(self.min_interval, 60.0 / self.quota.rpm(model) + 0.5)
        wait = interval - (self.monotonic() - self._last_call.get(model, -1e9))
        if wait > 0:
            self.sleep(wait)
        self._last_call[model] = self.monotonic()

    def _notify(self, level: str, text: str, key: str) -> None:
        if self.alert is not None:
            try:
                self.alert(level, text, key)
            except Exception:  # noqa: BLE001 - un aviso fallido no puede frenar la redacción
                log.exception("no se pudo avisar por Telegram")

    def _call(self, system: str, user: str, model_cls: type[BaseModel],
              extra_parts: list[dict[str, Any]] | None = None, purpose: str = "redaccion") -> BaseModel:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [*(extra_parts or []), {"text": user}]}],
            "generationConfig": {"responseFormat": {"text": {"mimeType": "APPLICATION_JSON",
                                                             "schema": inline_schema(model_cls)}}},
        }
        chain = self.quota.chain(purpose)
        if not chain:
            raise IASinCupo(f"Gemini sin cupo hoy para {purpose}")
        last = ""
        for model in chain:
            try:
                return self._call_model(model, body, model_cls, purpose)
            except _NextModel as exc:
                last = f"{model}: {exc}"
                log.warning("Gemini %s no disponible (%s): se prueba el siguiente modelo", model, exc)
        raise IASinCupo(last or "Gemini no respondió")

    def _call_model(self, model: str, body: dict[str, Any], model_cls: type[BaseModel], purpose: str) -> BaseModel:
        gen = dict(body["generationConfig"])
        # Gemini 3 piensa en nivel "high" por defecto: lento (timeouts de 90 s). Para esto alcanza "low".
        level = str(self.cfg.get("gemini_thinking_level", "low") or "")
        if level and model not in self._no_thinking:
            gen["thinkingConfig"] = {"thinkingLevel": level}
        req = {**body, "generationConfig": gen}
        last = ""
        for attempt in range(3):
            self._pace(model)
            try:
                r = self.client.post(f"{BASE}/{model}:generateContent", json=req,
                                     headers={"x-goog-api-key": self.key})
            except httpx.TransportError as exc:   # timeout o corte de red: reintentar con espera
                last = f"sin respuesta ({type(exc).__name__})"
                if attempt < 2:
                    self.sleep(5.0 * (attempt + 1))
                continue
            if r.status_code == 429:
                daily, wait = parse_429(r.text)
                if daily:   # no se arregla esperando: este modelo queda fuera hasta las 05:00 PY
                    self.quota.exhaust(model, "cupo diario")
                    self.quota.event("429_dia")
                    raise _NextModel("cupo diario agotado (HTTP 429)")
                self.quota.event("429_minuto")
                pause = max(wait, 60.0 / self.quota.rpm(model)) + 1.0
                if attempt < 2 and pause <= self.max_wait:
                    self.sleep(pause)
                    continue
                raise _NextModel("límite por minuto (HTTP 429)")
            if r.status_code in (500, 502, 503, 504):
                self.quota.count(model, purpose)
                last = f"HTTP {r.status_code}"
                if attempt < 2:
                    self.sleep(10.0 * (attempt + 1))
                continue
            if r.status_code == 404:
                self.quota.exhaust(model, "modelo no disponible")
                self._notify("WARN", f"Gemini: el modelo {model} ya no está disponible (HTTP 404). El bot sigue con "
                             "los demás; conviene actualizar ai.gemini_modelos en config/settings.yaml.",
                             f"gemini_modelo:{model}")
                raise _NextModel("modelo no disponible (HTTP 404)")
            if r.status_code == 400 and "thinking" in r.text.lower() and "thinkingConfig" in gen:
                log.warning("Gemini %s no acepta thinkingLevel: se reintenta sin él", model)
                self._no_thinking.add(model)
                gen.pop("thinkingConfig", None)
                continue
            low = r.text.lower()
            if r.status_code in (401, 403) or (r.status_code == 400 and ("api_key" in low or "api key" in low)):
                self._notify("CRITICAL", f"Gemini rechazó la clave GEMINI_API_KEY (HTTP {r.status_code}). Mientras "
                             "tanto las piezas salen con plantilla. Revisá la clave en aistudio.google.com y "
                             "actualizá el secreto en GitHub.", "gemini_clave")
                raise IASinCupo(f"Gemini rechazó la clave (HTTP {r.status_code})")
            if r.status_code != 200:
                raise PiezaInvalida(f"Gemini HTTP {r.status_code}: {r.text[:200]}")
            self.quota.count(model, purpose)
            data = r.json()
            usage = data.get("usageMetadata", {})
            if self.on_usage:   # el "pensamiento" de Gemini se cobra como salida
                self.on_usage(model, int(usage.get("promptTokenCount", 0)),
                              int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0)),
                              0, 0)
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
        raise _NextModel(last or "no respondió")

    def _check_all_down(self) -> None:
        """Aviso real (1 por día): no queda cupo ni para redactar ni para clasificar en ningún modelo."""
        if self.quota.chain("redaccion") or self.quota.chain("clasificacion"):
            return
        self._notify("WARN", "Se terminó el cupo gratis de Gemini de hoy en todos los modelos. Hasta las 05:00 "
                     "(hora PY) las piezas salen con plantilla y las noticias se filtran por palabras clave. "
                     "Si se repite varios días, conviene sumar otro proveedor gratis o pasar a pago.",
                     f"gemini_sin_cupo:{self.quota.store.get('dia')}")

    # ---- cache de redacción -----------------------------------------------------------------
    @staticmethod
    def _cache_key(candidate: Candidate) -> str:
        raw = json.dumps({"p": candidate.pillar, "n": candidate.n_slides, "d": candidate.data},
                         ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha1(raw.encode()).hexdigest()

    def _cache_get(self, key: str) -> Pieza | None:
        hit = self.cache.get(key)
        if not hit:
            return None
        try:
            at = datetime.fromisoformat(str(hit.get("at")))
        except ValueError:
            return None
        hours = float(self.cfg.get("cache_redaccion_horas", 24))
        if self.now() - at > timedelta(hours=hours):
            self.cache.pop(key, None)
            return None
        return Pieza.model_validate(hit["pieza"])

    def _cache_put(self, key: str, piece: Pieza) -> None:
        self.cache[key] = {"at": self.now().isoformat(), "pieza": piece.model_dump()}
        for old in list(self.cache)[:-int(self.cfg.get("cache_redaccion_max", 40))]:
            self.cache.pop(old, None)

    # ---- clasificación ----------------------------------------------------------------------

    def transcribe_pedido(self, audio: bytes, mime: str = "audio/ogg") -> PedidoVoz:
        """Nota de voz de Telegram (OGG/Opus) → transcripción + pedido estructurado, sin agregar nada."""
        import base64

        part = {"inlineData": {"mimeType": mime, "data": base64.b64encode(audio).decode()}}
        with usage_log.pieza("pedido_audio"):
            out = self._call((PROMPTS / "pedido_voz.md").read_text(encoding="utf-8"),
                             "Transcribí este audio y armá el pedido.", PedidoVoz, extra_parts=[part],
                             purpose="audio")
        assert isinstance(out, PedidoVoz)
        return out

    def leer_captura(self, image: bytes, mime: str = "image/jpeg") -> CapturaNoticia:
        """Captura de una noticia (imagen) → medio, fecha y datos reescritos. Gemini visión, mismo cupo gratis."""
        import base64

        part = {"inlineData": {"mimeType": mime, "data": base64.b64encode(image).decode()}}
        with usage_log.pieza("pedido_captura"):
            out = self._call((PROMPTS / "pedido_captura.md").read_text(encoding="utf-8"),
                             "Leé esta captura y devolvé los datos de la noticia.", CapturaNoticia,
                             extra_parts=[part], purpose="audio")
        assert isinstance(out, CapturaNoticia)
        return out

    def leer_fixture(self, image: bytes, mime: str = "image/jpeg") -> FixtureImagen:
        """Imagen de un fixture → partidos que se leen (Gemini visión, mismo cupo gratis). Solo lo cierto."""
        import base64

        part = {"inlineData": {"mimeType": mime, "data": base64.b64encode(image).decode()}}
        with usage_log.pieza("pedido_fixture"):
            out = self._call((PROMPTS / "pedido_fixture.md").read_text(encoding="utf-8"),
                             "Leé este fixture y devolvé los partidos que se ven.", FixtureImagen,
                             extra_parts=[part], purpose="audio")
        assert isinstance(out, FixtureImagen)
        return out

    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion:
        recent = "\n".join(f"{i}. {t}" for i, t in enumerate(recent_titles[-60:], 1)) or "(ninguno)"
        user = (f"<titulares_recientes>\n{recent}\n</titulares_recientes>\n\n"
                f"<nuevo>\nTítulo: {title}\nResumen: {summary[:800]}\n</nuevo>")
        try:
            with usage_log.pieza("filtro_noticias"):
                out = self._call(self.system_classifier, user, Clasificacion, purpose="clasificacion")
        except IASinCupo as exc:
            log.warning("clasificación sin IA (%s): %s", exc, title[:80])
            self.quota.event("heuristica")
            self._check_all_down()
            return self.fallback_classifier.classify(title, summary, recent_titles[-60:])
        assert isinstance(out, Clasificacion)
        return out

    def classify_batch(self, items: list[tuple[str, str]], recent_titles: list[str]) -> list[Clasificacion]:
        """Varias noticias en un solo pedido (ahorra cupo). Devuelve una clasificación por ítem, en orden."""
        if len(items) == 1:
            return [self.classify(items[0][0], items[0][1], recent_titles)]
        recent_list = recent_titles[-60:]
        recent = "\n".join(f"{i}. {t}" for i, t in enumerate(recent_list, 1)) or "(ninguno)"
        nuevos = "\n\n".join(f'<nuevo n="{i}">\nTítulo: {t}\nResumen: {s[:500]}\n</nuevo>'
                             for i, (t, s) in enumerate(items, 1))
        user = (f"<titulares_recientes>\n{recent}\n</titulares_recientes>\n\n{nuevos}\n\n"
                f"Hay {len(items)} titulares nuevos. Devolvé en items una clasificación por cada <nuevo>, con su "
                "número en n. es_duplicado y duplicado_de se refieren SOLO a titulares_recientes.")
        try:
            with usage_log.pieza("filtro_noticias"):
                out = self._call(self.system_classifier, user, ClasificacionLote, purpose="clasificacion")
        except IASinCupo as exc:
            log.warning("clasificación en lote sin IA: %s", exc)
            self.quota.event("heuristica", len(items))
            self._check_all_down()
            return [self.fallback_classifier.classify(t, s, recent_list) for t, s in items]
        assert isinstance(out, ClasificacionLote)
        by_n = {it.n: it for it in out.items}
        result: list[Clasificacion] = []
        for i, (t, s) in enumerate(items, 1):
            c = by_n.get(i)
            if c is None:   # la IA salteó uno: se clasifica sin IA en vez de gastar otro pedido
                self.quota.event("heuristica")
                result.append(self.fallback_classifier.classify(t, s, recent_list))
            else:
                result.append(Clasificacion.model_validate(c.model_dump(exclude={"n"})))
        return result

    # ---- redacción --------------------------------------------------------------------------
    def write(self, candidate: Candidate, feedback: str | None = None) -> Pieza:
        key = self._cache_key(candidate) if feedback is None else ""
        if key and (hit := self._cache_get(key)) is not None:
            self.quota.event("cache")
            return hit
        try:
            piece = self._write_ai(candidate, feedback)
        except IASinCupo as exc:
            if not self.template_fallback:
                raise
            log.warning("redacción sin IA (%s): %s sale con plantilla", exc, candidate.dedupe_key)
            self.quota.event("plantilla")
            self._check_all_down()
            return TemplateWriter().write(candidate)
        if key:
            self._cache_put(key, piece)
        return piece

    def _write_ai(self, candidate: Candidate, feedback: str | None = None) -> Pieza:
        expected = expected_slides(candidate)
        for attempt in range(2):
            brief = brief_for(candidate)
            user = (f"Pilar: {candidate.pillar}\nInstrucciones: {brief}\nCantidad de slides: {candidate.n_slides}\n\n"
                    f"<datos>\n{json.dumps(candidate.data, ensure_ascii=False, default=str, indent=1)}\n</datos>")
            if feedback:
                user += f"\n\nTu intento anterior no pasó la validación. Corregí esto: {feedback}"
            with usage_log.pieza(usage_log.pieza_de(candidate)):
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
