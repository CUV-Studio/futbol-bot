"""Monitoreo del fútbol paraguayo: titulares públicos de medios y clubes, siempre con la fuente citada.

Solo LEE titulares, medio y fecha (RSS de Google Noticias filtrado con site:dominio, gratis y sin claves).
No copia notas, fotos ni publicaciones de terceros: cada dato sale como «Titular (Medio)» y el medio va en los
créditos. Nada de lo que devuelve este módulo se inventa: si no hay titulares, no hay datos.
"""

from __future__ import annotations

import calendar
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import quote_plus

import feedparser
import httpx

from ..ai.heuristics import find_similar
from ..context import Context

log = logging.getLogger(__name__)

GN_URL = "https://news.google.com/rss/search?q={q}&hl=es-419&gl=PY&ceid=PY:es-419"
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
MAX_TITLE_WORDS = 18


@dataclass
class Hit:
    club: str
    title: str
    source: str
    link: str
    published: datetime | None
    summary: str = ""
    topic: str = ""

    @property
    def fecha(self) -> str:
        return f"{self.published.day} {MESES[self.published.month - 1]}" if self.published else ""

    @property
    def fact(self) -> str:
        words = self.title.split()
        t = " ".join(words[:MAX_TITLE_WORDS]) + ("…" if len(words) > MAX_TITLE_WORDS else "")
        return f"{t} ({self.source})" if self.source else t


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t)


def has_word(text: str, word: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(fold(word))}(?![a-z0-9])", fold(text)))


def cfg(ctx: Context) -> dict[str, Any]:
    return dict((ctx.settings.paraguay or {}).get("monitor", {}) or {})


def clubs(ctx: Context) -> list[dict[str, Any]]:
    return list((ctx.settings.paraguay or {}).get("clubes", []) or [])


def temas(ctx: Context) -> dict[str, dict[str, Any]]:
    return dict((ctx.settings.paraguay or {}).get("temas", {}) or {})


def filtro(ctx: Context) -> dict[str, Any]:
    return dict((ctx.settings.paraguay or {}).get("filtro", {}) or {})


def es_ruido(ctx: Context, title: str) -> bool:
    """Titular que nunca es fútbol (policía, temporal, política...) aunque nombre un club."""
    return any(has_word(title, w) for w in filtro(ctx).get("excluir_global", []) or [])


def tiene_contexto_futbol(ctx: Context, text: str) -> bool:
    words = filtro(ctx).get("contexto_futbol", []) or []
    return not words or any(has_word(text, w) for w in words)


def find_club(ctx: Context, text: str) -> dict[str, Any] | None:
    """Club paraguayo nombrado en el texto (el alias más largo gana; respeta 'excluir')."""
    best: tuple[int, dict[str, Any]] | None = None
    for c in clubs(ctx):
        if any(has_word(text, x) for x in c.get("excluir", []) or []):
            continue
        for a in [c["nombre"], *c.get("alias", [])]:
            if has_word(text, a) and (best is None or len(a) > best[0]):
                best = (len(a), c)
    return best[1] if best else None


ANGLE_RE = {
    "no_funcionaron": re.compile(r"no\s+funcion|no\s+rindi|flop|fracas|decepci|no\s+convenc|mal\s+fichaj", re.I),
    "fichajes": re.compile(r"fichaj|refuerz|mercado|pases?\b|llegad|incorporaci", re.I),
    "polemica": re.compile(r"pol[eé]mic|esc[aá]ndal|crisis|sanci[oó]n", re.I),
}


def angle_for(ctx: Context, text: str) -> tuple[str, list[str]]:
    """(clave del ángulo, palabras que deben aparecer en el titular). ('', []) si el pedido no tiene ángulo."""
    t = temas(ctx)
    for key, rx in ANGLE_RE.items():
        if rx.search(text or "") and key in t:
            return key, [str(w) for w in (t[key].get("pedido") or t[key].get("palabras") or [])]
    return "", []


def _client(ctx: Context) -> httpx.Client:
    client = getattr(ctx.rss, "client", None) if ctx.rss is not None else None
    if client is not None:
        return cast(httpx.Client, client)
    return httpx.Client(timeout=10, follow_redirects=True,
                        headers={"User-Agent": "Mozilla/5.0 (compatible; football-news-bot/1.0)"})


def _split_title(title: str, source: str) -> tuple[str, str]:
    """Google Noticias manda «Titular - Medio»."""
    if " - " in title:
        head, _, tail = title.rpartition(" - ")
        if not source or fold(tail) == fold(source) or len(tail) < 40:
            return head.strip(), source or tail.strip()
    return title.strip(), source


def _published(e: Any) -> datetime | None:
    st = e.get("published_parsed")
    return datetime.fromtimestamp(calendar.timegm(st), tz=UTC) if st else None


def search(ctx: Context, query: str, hours: float | None = None, club: str = "", mundo: bool = False) -> list[Hit]:
    """Titulares recientes de los medios configurados (paraguayos; con mundo=True también los internacionales).
    Vacío si falla la red."""
    c = cfg(ctx)
    hours = float(hours or c.get("ventana_horas", 48))
    medios = [*(c.get("medios", []) or []), *((c.get("medios_mundo", []) or []) if mundo else [])]
    sites = " OR ".join(f"site:{m['site']}" for m in medios)
    q = f"{query} ({sites})" if sites else query
    q += f" when:{max(1, int(hours // 24) + (1 if hours % 24 else 0))}d"
    try:
        r = _client(ctx).get(GN_URL.format(q=quote_plus(q)))
        r.raise_for_status()
        feed = feedparser.parse(r.content)
    except (httpx.HTTPError, ValueError) as exc:
        log.info("monitoreo: la búsqueda falló (%s)", type(exc).__name__)
        return []
    now = ctx.now
    out: list[Hit] = []
    for e in feed.entries[:40]:
        src = ((e.get("source") or {}).get("title") or "").strip()
        title, src = _split_title(str(e.get("title") or ""), src)
        link = str(e.get("link") or "")
        pub = _published(e)
        if not title or not link or (pub and now - pub > timedelta(hours=hours)):
            continue
        if es_ruido(ctx, title):
            log.info("monitoreo: titular descartado por no ser fútbol: %s", title[:80])
            continue
        summary = " ".join(re.sub(r"<[^>]+>", " ", str(e.get("summary") or "")).split())[:300]
        out.append(Hit(club=club, title=title, source=src, link=link, published=pub, summary=summary))
    return dedupe(out)


def dedupe(hits: list[Hit], threshold: float = 0.6) -> list[Hit]:
    """Quita repetidos del MISMO medio (mismo link o titular casi igual). Medios distintos con la misma historia se
    conservan: que varios la cuenten es justo lo que vuelve «caliente» a un tema."""
    out: list[Hit] = []
    for h in sorted(hits, key=lambda x: x.published or datetime.min.replace(tzinfo=UTC), reverse=True):
        same = [o.title for o in out if o.source == h.source]
        if all(o.link != h.link for o in out) and find_similar(h.title, same, threshold) is None:
            out.append(h)
    return out


def club_hits(ctx: Context, club: dict[str, Any], hours: float | None = None, extra: str = "") -> list[Hit]:
    """Titulares donde el club aparece nombrado (en el titular o el resumen)."""
    aliases = [club["nombre"], *club.get("alias", [])]
    hits = search(ctx, f'"{club["nombre"]}" {extra}'.strip(), hours, club["nombre"])
    ex = club.get("excluir", []) or []
    keep = []
    for h in hits:
        blob = f"{h.title} {h.summary}"
        if not any(has_word(h.title, a) for a in aliases) or any(has_word(blob, x) for x in ex):
            continue
        nombre_completo = any(" " in a and has_word(h.title, a) for a in aliases)   # «Club Nacional», «Cerro Porteño»
        if club.get("ambiguo") and not nombre_completo and not tiene_contexto_futbol(ctx, blob):   # «Nacional», «Libertad»…: pide contexto de fútbol
            log.info("monitoreo: «%s» descartado (nombre ambiguo sin contexto de fútbol): %s", club["nombre"], h.title[:80])
            continue
        keep.append(h)
    return keep


def matches(hit: Hit, words: list[str]) -> bool:
    blob = fold(f"{hit.title} {hit.summary}")
    return any(fold(w) in blob for w in words)


def classify(ctx: Context, hit: Hit) -> str:
    """Tema del titular según config/paraguay.yaml (el que más palabras suma; '' si ninguno)."""
    best, score = "", 0
    text = f"{hit.title} {hit.summary}"
    for key, t in temas(ctx).items():
        words = t.get("palabras") or []
        if t.get("excluir_si") and any(has_word(text, w) for w in t["excluir_si"]):
            continue   # p. ej. un fichaje ya oficial no es «rumor»
        n = sum(1 for w in words if has_word(f"{hit.title} {hit.summary}", w))
        if n > score:
            best, score = key, n
    return best


@dataclass
class Research:
    facts: list[str]
    fuentes: list[str]
    links: list[str]
    club: str = ""
    angulo: str = ""


def research(ctx: Context, tema: str, nota: str = "", exclude: list[str] | None = None,
             want: int | None = None) -> Research:
    """Investiga un pedido vago sobre un club con titulares públicos de medios paraguayos.

    Devuelve solo titulares reales (con medio). Sin club reconocido, busca el tema tal cual en esos medios.
    """
    want = int(want or cfg(ctx).get("pedido_max_datos", 5))
    text = f"{tema} {nota}".strip()
    club = find_club(ctx, text)
    angulo, words = angle_for(ctx, text)
    skip = set(exclude or [])
    if club is not None:
        hits = club_hits(ctx, club, hours=24 * 120, extra=_angle_query(angulo))
    else:
        hits = search(ctx, re.sub(r"[\"“”]", "", tema)[:80], hours=24 * 120, mundo=True)
    if words:
        hits = [h for h in hits if matches(h, words)]
    hits = [h for h in hits if h.link not in skip]
    chosen: list[Hit] = []
    for h in hits:   # un titular por medio primero: la lista no se llena con un solo diario
        if all(h.source != o.source for o in chosen):
            chosen.append(h)
    chosen += [h for h in hits if h not in chosen]
    chosen = chosen[:want]
    return Research(facts=[h.fact for h in chosen], fuentes=sorted({h.source for h in chosen if h.source}),
                    links=[h.link for h in chosen], club=club["nombre"] if club else "", angulo=angulo)


def _angle_query(angulo: str) -> str:
    return {"no_funcionaron": "(salida OR rescinde OR críticas OR decepción OR \"no rindió\")",
            "fichajes": "(fichaje OR refuerzo OR llega OR contrata)",
            "polemica": "(polémica OR denuncia OR sanción OR crisis)"}.get(angulo, "")


NAME_ONLY_RE = re.compile(r"^[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’.-]+(?:\s+(?:de|da|del|dos|di)?\s*[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’.-]+){0,3}$")


def is_bare_name(fact: str) -> bool:
    f = fact.strip()
    return bool(NAME_ONLY_RE.match(f)) and len(f.split()) <= 4 and not re.search(r"\d", f)


def enrich_name(ctx: Context, name: str, club: str = "") -> Hit | None:
    """Un titular real que nombre al jugador (junto al club si se conoce), para sostener un nombre suelto."""
    last = name.split()[-1]
    c = find_club(ctx, club) if club else None
    q = f'"{name}"' + (f' "{c["nombre"]}"' if c else "")
    for h in search(ctx, q, hours=24 * 365):
        if has_word(h.title, last) and (c is None or any(has_word(f"{h.title} {h.summary}", a) for a in
                                                         [c["nombre"], *c.get("alias", [])])):
            return h
    return None


def names_in(text: str) -> list[str]:
    """Nombres propios de dos o más palabras en una indicación del editor ('agregá a Fulano Pérez')."""
    return [m.strip() for m in re.findall(r"[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’-]+(?:\s+[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’-]+)+", text or "")]


_BLOCK_RE = re.compile(r"</?(?:p|li|ul|ol|br|div|h[1-6]|tr|td|section|article|blockquote)\b[^>]*>", re.I)
_DROP_RE = re.compile(r"<(script|style|noscript|nav|footer|aside)\b.*?</\1>", re.S | re.I)


def page_lines(ctx: Context, url: str, max_lines: int = 400) -> list[str]:
    """Texto público de una nota, una línea por bloque (párrafo, ítem de lista, título). [] si no se puede leer.

    Sirve para leer listas cortas como «Cerro Porteño vs. Libertad» que el extractor de párrafos descartaría."""
    import html as html_lib
    try:
        r = _client(ctx).get(url)
    except httpx.HTTPError as exc:
        log.info("monitoreo: no se pudo leer la nota (%s)", type(exc).__name__)
        return []
    if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
        return []
    body = _BLOCK_RE.sub("\n", _DROP_RE.sub(" ", r.text))
    body = re.sub(r"<[^>]+>", " ", body)
    lines = [" ".join(html_lib.unescape(x).split()) for x in body.split("\n")]
    return [x for x in lines if x][:max_lines]
