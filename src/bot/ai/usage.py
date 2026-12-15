"""Registro del gasto de IA por llamada y presentación por tipo de pieza.

Cada llamada a la IA (Gemini o Claude) deja una línea en `ia_gasto.jsonl` (rama bot-state) con: fecha, tipo de
pieza, modelo, tokens de entrada y salida, costo de lista en USD (lo que costaría en el plan pago) y costo real
(0 si el proveedor está en el plan gratis). Nunca guarda claves ni textos: solo números y etiquetas.

El tope diario `ai.daily_budget_usd` se compara con el costo REAL (lo que de verdad se cobra), no con el de lista.
"""

from __future__ import annotations

import contextlib
import contextvars
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any

FILE = "ia_gasto.jsonl"
KEEP_DAYS = 120

# Etiqueta de la pieza que se está generando (la pone el redactor/clasificador antes de llamar a la API).
_PIEZA: contextvars.ContextVar[str] = contextvars.ContextVar("ia_pieza", default="otra")

NOMBRES = {
    "noticia": "noticia (redacción)",
    "filtro_noticias": "noticias (filtro/clasificación)",
    "historia": "historia",
    "dato_curioso": "dato curioso",
    "relato": "relato",
    "pedido": "pedido del editor",
    "pedido_audio": "pedido por audio",
    "pedido_captura": "pedido por captura",
    "pedido_fixture": "fixture por captura",
    "resultado": "resultado",
    "jornada": "resumen de jornada",
    "previa": "previa",
    "agenda": "agenda",
    "legionarios": "legionarios",
    "otra": "otra",
}


def pieza_de(candidate: Any) -> str:
    """Tipo de pieza legible a partir de un Candidate."""
    data = getattr(candidate, "data", None) or {}
    pillar = str(getattr(candidate, "pillar", "") or "")
    if data.get("pedido") or str(getattr(candidate, "dedupe_key", "")).startswith("PEDIDO:"):
        return "pedido"
    from ..pillars.series import es_serie_fija
    if es_serie_fija(pillar, data):
        return str(data["serie"])
    if pillar == "HISTORIA_DATO":
        return {"dato": "dato_curioso", "relato": "relato"}.get(str(data.get("formato")), "historia")
    return {"NOTICIA": "noticia", "POST_PARTIDO": "resultado", "JORNADA": "jornada", "PREVIA": "previa",
            "AGENDA": "agenda", "LEGIONARIOS": "legionarios"}.get(pillar, pillar.lower() or "otra")


@contextlib.contextmanager
def pieza(label: str) -> Iterator[None]:
    token = _PIEZA.set(label)
    try:
        yield
    finally:
        _PIEZA.reset(token)


def pieza_actual() -> str:
    return _PIEZA.get()


def proveedor(model: str) -> str:
    return "claude" if model.startswith("claude") else "gemini" if model.startswith("gemini") else "otro"


def precio(prices: dict[str, Any], model: str) -> tuple[float, float]:
    """USD por millón de tokens (entrada, salida). Sin precio cargado se usa el del modelo más parecido."""
    if model in prices:
        pin, pout = prices[model]
        return float(pin), float(pout)
    for known, (pin, pout) in prices.items():   # ej. gemini-3.8-flash-001 → gemini-3.8-flash
        if model.startswith(str(known)):
            return float(pin), float(pout)
    return (0.30, 2.50) if model.startswith("gemini") else (3.0, 15.0)


def es_pago(cfg: dict[str, Any], model: str) -> bool:
    """Claude siempre se cobra. Gemini solo si el proyecto de Google tiene facturación (ai.gemini_pago: true)."""
    prov = proveedor(model)
    if prov == "gemini":
        return bool(cfg.get("gemini_pago", False))
    return True


def make_record(cfg: dict[str, Any], now: datetime, local_day: date, model: str, inp: int, out: int,
                cache_read: int = 0, cache_write: int = 0, label: str | None = None) -> dict[str, Any]:
    pin, pout = precio(cfg.get("prices") or {}, model)
    lista = (inp * pin + cache_write * pin * 1.25 + cache_read * pin * 0.1 + out * pout) / 1_000_000
    return {
        "at": now.isoformat().replace("+00:00", "Z"),
        "dia_py": local_day.isoformat(),
        "pieza": label or pieza_actual(),
        "proveedor": proveedor(model),
        "modelo": model,
        "tokens_in": int(inp + cache_read + cache_write),
        "tokens_out": int(out),
        "usd_lista": round(lista, 6),
        "usd_real": round(lista if es_pago(cfg, model) else 0.0, 6),
    }


# ---- presentación ---------------------------------------------------------------------------
def _fmt_tok(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.0f}k"
    return str(n)


def agrupar(records: list[dict[str, Any]]) -> list[tuple[str, dict[str, float]]]:
    """Totales por pieza, de la que más tokens usó a la que menos."""
    acc: dict[str, dict[str, float]] = defaultdict(lambda: {"llamadas": 0, "tin": 0, "tout": 0, "lista": 0.0,
                                                            "real": 0.0})
    for r in records:
        a = acc[str(r.get("pieza", "otra"))]
        a["llamadas"] += 1
        a["tin"] += int(r.get("tokens_in", 0))
        a["tout"] += int(r.get("tokens_out", 0))
        a["lista"] += float(r.get("usd_lista", 0))
        a["real"] += float(r.get("usd_real", 0))
    return sorted(acc.items(), key=lambda kv: (kv[1]["tin"] + kv[1]["tout"]), reverse=True)


def bloque(titulo: str, records: list[dict[str, Any]], top: int | None = None) -> list[str]:
    if not records:
        return [f"{titulo}: sin llamadas a la IA registradas."]
    grupos = agrupar(records)
    tot_tok = sum(g["tin"] + g["tout"] for _, g in grupos) or 1
    real = sum(g["real"] for _, g in grupos)
    lista = sum(g["lista"] for _, g in grupos)
    provs = sorted({str(r.get("proveedor", "")) for r in records})
    tin = int(sum(g["tin"] for _, g in grupos))
    tout = int(sum(g["tout"] for _, g in grupos))
    lines = [f"{titulo}: {len(records)} llamadas · {_fmt_tok(tin)} tokens de entrada · {_fmt_tok(tout)} de salida",
             f"  💵 Costo real: {real:.3f} USD · si fuera pago: {lista:.3f} USD ({', '.join(provs)})"]
    for name, g in grupos[:top] if top else grupos:
        share = (g["tin"] + g["tout"]) / tot_tok
        lines.append(f"  · {NOMBRES.get(name, name)}: {int(g['llamadas'])} llamadas · "
                     f"{_fmt_tok(int(g['tin'] + g['tout']))} tokens ({share:.0%}) · {g['lista']:.3f} USD lista")
    return lines


def por_dia(records: list[dict[str, Any]], desde: date, hasta: date) -> list[dict[str, Any]]:
    out = []
    for r in records:
        try:
            d = date.fromisoformat(str(r.get("dia_py", "")))
        except ValueError:
            continue
        if desde <= d <= hasta:
            out.append(r)
    return out


def reporte(records: list[dict[str, Any]], hoy: date, *, dias: int = 7, compacto: bool = False) -> str:
    """Texto para Telegram: gasto de hoy y de los últimos `dias` por tipo de pieza."""
    de_hoy = por_dia(records, hoy, hoy)
    semana = por_dia(records, hoy - timedelta(days=dias - 1), hoy)
    if compacto:
        return "\n".join(bloque("🤖 IA hoy", de_hoy, top=3))
    lines = [f"🤖 Gasto de IA (hora PY) · registro desde {min((r.get('dia_py', '') for r in records), default='—')}"]
    lines += bloque(f"\nHoy {hoy:%d/%m}", de_hoy)
    lines += bloque(f"\nÚltimos {dias} días", semana)
    if semana:
        top = agrupar(semana)[0]
        lines.append(f"\n🔎 La pieza que más tokens usa: {NOMBRES.get(top[0], top[0])}.")
    lines.append("ℹ️ 'Costo real' es lo que se cobra: 0 con Gemini en plan gratis. 'Si fuera pago' usa los precios "
                 "de lista de config/settings.yaml (ai.prices).")
    return "\n".join(lines)
