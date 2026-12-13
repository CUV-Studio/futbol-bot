"""Respaldo sin IA para noticias: parecido entre titulares y un clasificador conservador por palabras clave.

Se usa (1) antes de llamar a la IA, para no gastar cupo en titulares que ya se cubrieron, y (2) cuando no queda
cupo de IA en el día, para que las noticias importantes sigan saliendo. Es conservador a propósito: solo deja
pasar noticias que nombran a Paraguay, sus clubes y legionarios, o a los grandes clubes y torneos, y descarta
rumores. En modo aprobación igual pasan por tu ✅ en Telegram.
"""

from __future__ import annotations

import re

from ..sources.rss import normalize_title
from .schemas import Clasificacion

STOP = {"para", "pero", "como", "cuando", "donde", "desde", "hasta", "sobre", "entre", "contra", "tras", "ante",
        "este", "esta", "estos", "estas", "todo", "todos", "porque", "with", "from", "that", "this", "will",
        "after", "their", "have", "about", "the", "and", "una", "unos", "unas", "del", "los", "las", "que", "con",
        "por", "sus", "mas", "fue", "son", "ser", "hay", "sin", "muy", "ya"}

PARAGUAY = ["paraguay", "paraguayo", "paraguaya", "albirroja", "olimpia", "cerro porteno", "libertad", "guarani",
            "nacional asuncion", "sportivo luqueno", "sportivo trinidense", "2 de mayo", "sportivo ameliano",
            "general caballero", "tacuary", "apf", "defensores del chaco"]
GRANDES = ["mundial", "libertadores", "sudamericana", "champions", "copa america", "eliminatorias", "conmebol",
           "real madrid", "barcelona", "boca juniors", "river plate", "manchester", "liverpool", "arsenal",
           "chelsea", "bayern", "psg", "inter de miami", "inter miami", "juventus", "milan", "atletico de madrid",
           "flamengo", "palmeiras", "messi", "cristiano", "mbappe", "haaland", "vinicius", "yamal"]
RUMOR = ["rumor", "podria", "interesa", "interes", "negocia", "negociacion", "suena", "seria", "estaria",
         "apunta a", "en la mira", "sondeo", "tantea", "could", "linked", "considering", "target"]
OFICIAL = ["oficial", "confirmo", "confirmado", "anuncio", "firmo", "nuevo jugador", "presento", "officially",
           "confirmed", "signs", "completes"]
LESION = ["lesion", "lesionado", "baja por", "se pierde", "rotura", "desgarro", "injury", "injured"]
RESULTADO = ["gano", "empato", "perdio", "vencio", "goleo", "golea", "campeon", "clasifico", "eliminado", "wins",
             "beat", "draw"]


def _tokens(title: str) -> set[str]:
    return {w for w in normalize_title(title).split() if len(w) >= 4 and w not in STOP}


def similarity(a: str, b: str) -> float:
    """Parecido entre dos titulares (0-1): proporción de palabras importantes en común."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def find_similar(title: str, others: list[str], threshold: float = 0.6) -> int | None:
    """Índice (desde 1) del titular más parecido si supera el umbral; si no, None."""
    best, idx = 0.0, None
    for i, other in enumerate(others, 1):
        s = similarity(title, other)
        if s > best:
            best, idx = s, i
    return idx if best >= threshold else None


def _has(text: str, words: list[str]) -> list[str]:
    found = []
    for w in words:
        if re.search(rf"\b{re.escape(w)}\b", text):
            found.append(w)
    return found


class HeuristicClassifier:
    """Clasificador sin IA (gratis, sin cupo). Misma interfaz que el de IA."""

    def __init__(self, extra_paraguay: list[str] | None = None, extra_grandes: list[str] | None = None,
                 dup_threshold: float = 0.6) -> None:
        self.paraguay = PARAGUAY + [normalize_title(w) for w in (extra_paraguay or []) if w]
        self.grandes = GRANDES + [normalize_title(w) for w in (extra_grandes or []) if w]
        self.dup_threshold = dup_threshold

    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion:
        text = normalize_title(f"{title} {summary[:400]}")
        dup = find_similar(title, recent_titles, self.dup_threshold)
        py = _has(text, self.paraguay)
        big = _has(text, self.grandes)
        if _has(text, RUMOR):
            cat = "rumor"
        elif _has(text, LESION):
            cat = "lesion"
        elif _has(text, OFICIAL):
            cat = "fichaje_oficial"
        elif _has(text, RESULTADO):
            cat = "resultado"
        else:
            cat = "otro"
        oficial = bool(_has(text, OFICIAL))
        score = 65 + (20 if py else 0) + (12 if big else 0) + (3 if oficial else 0)
        return Clasificacion(
            relevante=bool(py or big) and cat != "rumor", score=min(score, 92), categoria=cat,
            entidades=[w.title() for w in (py + big)][:6], es_oficial=oficial and cat == "fichaje_oficial",
            es_duplicado=dup is not None, duplicado_de=dup,
            motivo="sin IA (palabras clave)" + (f": {', '.join((py + big)[:3])}" if py or big else ""),
        )
