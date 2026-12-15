"""Series fijas de la semana: piezas con nombre propio que vuelven siempre el mismo día.

Cada serie ocupa un slot que ya existe (no suma publicaciones): el tope diario y el cupo reservado para
resultados grandes los sigue controlando el planificador. Si un día no hay material verificado para la serie,
el slot sale como siempre (historia o dato curioso).

- verdad_o_mentira: una afirmación tomada de config/curiosidades.yaml. Si la entrada trae el bloque
  `verdad_o_mentira` se usa esa afirmación (puede ser falsa, y la corrección sale de sus `facts`); si no, la
  afirmación es el primer hecho verificado (respuesta: verdad).
- tal_dia_como_hoy: solo entradas con `on_this_day` igual a la fecha de hoy (historias o curiosidades).
- numeros_de_la_fecha: cifras calculadas con los resultados oficiales que el bot ya cargó (fin de semana).
- legionarios_del_finde: es el pilar LEGIONARIOS de los lunes (schedule.legionarios_*).
Todas piden aprobación por Telegram (nunca entran en la aprobación mixta automática).
"""

from __future__ import annotations

from typing import Any

from ..context import Context

ETIQUETAS = {
    "verdad_o_mentira": "¿Verdad o mentira?",
    "tal_dia_como_hoy": "Tal día como hoy",
    "numeros_de_la_fecha": "Números de la fecha",
    "legionarios_del_finde": "Legionarios del finde",
}

HASHTAGS = {
    "verdad_o_mentira": "verdadomentira",
    "tal_dia_como_hoy": "taldiacomohoy",
    "numeros_de_la_fecha": "numerosdelafecha",
    "legionarios_del_finde": "legionarios",
}

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]


def es_serie_fija(pillar: str, data: dict[str, Any] | None) -> bool:
    """Pieza de una serie fija (no confundir con data.serie de los relatos: crisis, liga, leyenda...)."""
    d = data or {}
    return pillar == "HISTORIA_DATO" and d.get("formato") != "relato" and d.get("serie") in ETIQUETAS


def _cfg(ctx: Context) -> dict[str, Any]:
    return dict(ctx.settings.section("series") or {})


def serie_cfg(ctx: Context, nombre: str) -> dict[str, Any]:
    return dict((_cfg(ctx).get("calendario") or {}).get(nombre) or {})


def serie_en_dia(ctx: Context, slot_task: str, weekday: int) -> str | None:
    """Qué serie ocupa este slot (historia_11, dato_14...) en un día de la semana (0 = lunes), o None."""
    c = _cfg(ctx)
    if not c.get("activa", True):
        return None
    for nombre, sc in (c.get("calendario") or {}).items():
        sc = sc or {}
        if nombre in ETIQUETAS and sc.get("slot") == slot_task and weekday in [int(x) for x in sc.get("dias") or []]:
            return str(nombre)
    return None


def serie_del_slot(ctx: Context, slot_task: str) -> str | None:
    """Qué serie ocupa hoy este slot (historia_11, dato_14...), o None si va el contenido de siempre."""
    return serie_en_dia(ctx, slot_task, ctx.clock.to_local(ctx.now).weekday())


def afirmacion(topic: dict[str, Any]) -> tuple[str, bool]:
    """(afirmación, es_verdad). Sin bloque propio, la afirmación es el primer hecho verificado."""
    vom = topic.get("verdad_o_mentira") or {}
    if vom.get("afirmacion"):
        return str(vom["afirmacion"]), bool(vom.get("es_verdad", True))
    return str(topic["facts"][0]), True


def fecha_larga(mmdd: str) -> str:
    m, d = mmdd.split("-")
    return f"{int(d)} de {MESES[int(m) - 1]}"
