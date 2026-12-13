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
    formato: Literal["post", "carrusel", "dato"]
    equipo: str
    fuente: str
