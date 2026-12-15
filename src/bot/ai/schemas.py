"""Esquemas de salida estructurada para la API de Claude."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class Slide(BaseModel):
    titulo: str
    cuerpo: str
    dato_destacado: str | None = None


class Pieza(BaseModel):
    pilar: Literal["NOTICIA", "PREVIA", "POST_PARTIDO", "HISTORIA_DATO", "AGENDA", "JORNADA", "LEGIONARIOS"]
    slides: list[Slide]
    caption: str
    hashtags: list[str]
    datos_usados: list[str]


class Clasificacion(BaseModel):
    relevante: bool
    score: int
    categoria: Literal["fichaje_oficial", "lesion", "resultado", "declaracion", "rumor", "otro"]
    entidades: list[str]
    es_oficial: bool
    es_duplicado: bool
    duplicado_de: int | None  # número del titular reciente que coincide (1 = el primero), o null
    motivo: str


class PedidoVoz(BaseModel):
    """Lo que entendió la IA de una nota de voz con un pedido (solo lo que se dijo)."""
    transcripcion: str
    tema: str
    datos: list[str]
    formato: Literal["post", "carrusel", "dato", "alerta"]
    equipo: str
    fuente: str
    jugador: str   # solo para formato "alerta": el jugador del fichaje o rumor, si lo nombró
    estado: str    # solo para "alerta": "confirmado" si dijo que es oficial; si no, ""
    cifra: str     # solo para "alerta": el monto que dijo (ej. "7.500.000$"), si no ""


class PersonaCaja(BaseModel):
    nombre: str
    caja: list[int]   # [ymin, xmin, ymax, xmax] (0-1000) de esa persona en la captura


class CapturaNoticia(BaseModel):
    """Lo que se lee en la captura de una noticia que manda el editor (solo datos, sin copiar la redacción)."""
    legible: bool
    medio: str
    fecha: str
    titular: str
    datos: list[str]
    equipo: str
    foto: list[int]   # caja [ymin, xmin, ymax, xmax] (0-1000) de la foto principal, o []
    logo: list[int]   # caja del logo o marca de agua del medio sobre la foto, o []
    titulos: list[str]   # un título corto por dato (mismo orden que datos)
    protagonistas: list[str]   # persona principal de cada dato (mismo orden que datos), "" si no hay
    personas: list[PersonaCaja]   # personas que el pie de foto o el texto identifican con su posición en la foto


class PartidoLeido(BaseModel):
    fecha_n: int          # número de fecha/jornada si se ve (0 si no)
    izquierda: str        # club de la izquierda, tal cual figura (texto o escudo reconocido con certeza); "" si no se sabe
    derecha: str          # club de la derecha; "" si no se sabe
    dia: str              # día y fecha como figuran (ej. "dom 25/01"), "" si no se ven
    hora: str             # hora como figura (ej. "16:00"), "" si no se ve
    seguro: bool          # True solo si ambos clubes y su orden se leen con certeza


class FixtureImagen(BaseModel):
    """Fixture leído de una imagen o captura (solo lo que se ve; nada inventado)."""
    legible: bool
    club: str             # club al que pertenece el fixture, si se ve
    torneo: str           # ej. "Apertura 2027", si se ve
    partidos: list[PartidoLeido]
