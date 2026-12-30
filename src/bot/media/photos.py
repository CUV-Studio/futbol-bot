"""Fotos con licencia libre (Wikidata + Wikimedia Commons) con tratamiento duotono propio y crédito.

Reglas (ver docs/DECISIONS.md, punto 12):
- Solo se aceptan licencias libres que permiten uso comercial: CC0, dominio público, CC BY y CC BY-SA.
- Siempre se muestra el crédito en el slide: "Foto: <autor> / <licencia> · Wikimedia Commons".
- La persona se busca por nombre en Wikidata y tiene que ser futbolista o entrenador, y el nombre
  buscado tiene que coincidir con su etiqueta (evita poner la cara de otra persona).
- Sin foto válida, la plantilla usa el fondo propio de siempre.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from html import unescape
from pathlib import Path
from typing import Any

import httpx

from . import own_photos

log = logging.getLogger(__name__)

WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
OPENVERSE = "https://api.openverse.org/v1/images/"
# Openverse: buscador abierto (sin clave) de imágenes con licencia Creative Commons. Wikimedia ya se consulta aparte.
OPENVERSE_SOURCES = "flickr,smithsonian,nasa,geographorg,rawpixel,stocksnap,openverse"
OPENVERSE_LICENSES = {"by": "CC BY", "by-sa": "CC BY-SA", "cc0": "CC0", "pdm": "Dominio público"}
FOOTBALL_TERMS = re.compile(r"\b(futbol|football|soccer|fussball|calcio|futebol|futsal|copa|liga|cup|league|"
                            r"conmebol|fifa|world cup|mundial|eliminatorias|stadium|estadio|hinchada|fans)\b", re.I)
# Nombres que no son una persona (ligas, selecciones, federaciones…): no se les pide foto al editor
ORG_WORDS = re.compile(r"\b(liga|copa|campeonato|torneo|federacion|asociacion|confederacion|conmebol|fifa|apf|uefa|"
                       r"seleccion|club|futbol|football|premier|serie|bundesliga|mundial|eliminatorias|clasico|"
                       r"libertadores|sudamericana|champions|division|real madrid|united|city|sporting|deportivo|fc|cf|sc|ac|"
                       r"athletic|atletico|juniors|rovers|wanderers|sundowns|boys|stars|rangers)\b")
UA = "football-news-bot/1.0 (https://github.com/CUV-Studio/futbol-bot; open-source) httpx"
FOOTBALL_OCCUPATIONS = {"Q937857", "Q628099"}   # futbolista, entrenador de fútbol
HUMAN = "Q5"
# club de fútbol, club deportivo, selección nacional de fútbol
CLUB_TYPES = {"Q476028", "Q847017", "Q6979593", "Q15944511", "Q103229495"}
LICENSE_OK = re.compile(r"^(cc0|public domain|pd\b|dominio público|cc[ -]by(-sa)?([ -]\d(\.\d)?)?)", re.I)
TAG_RE = re.compile(r"<[^>]+>")
# Otros deportes (y cosas que no son fútbol) que los buscadores mezclan con "football": nunca van de foto. Caso real:
# el "Mineirazo" salió con jugadores de fútbol americano con casco (Austria) y con un bus.
NON_SOCCER = re.compile(r"\b(american football|gridiron|nfl|ncaa|super ?bowl|touchdown|quarterback|linebacker|"
                        r"wide receiver|cheerleaders?|helmets?|football bowl|canadian football|flag football|"
                        r"rugby|rugbi|aussie rules|australian football|afl|gaelic|hurling|cricket|baseball|"
                        r"basketball|baloncesto|basquet|volleyball|voleibol|handball|balonmano|hockey|tennis|"
                        r"tenis|golf|boxing|boxeo|swimming|natacion|cycling|ciclismo|athletics|atletismo|"
                        r"wrestling|lucha libre|motorsport|formula 1|bus|autobus|omnibus|train|tren)\b", re.I)


OWN_DIR = Path(__file__).resolve().parents[3] / "assets" / "fotos"
CREST_DIR = Path(__file__).resolve().parents[3] / "assets" / "escudos"   # escudos cargados a mano: <club-slug>.png
BG_SKIP = re.compile(r"logo|escudo|crest|badge|map|mapa|flag|bandera|diagram|signature|firma|kit|camiseta|"
                     r"jersey|ticket|entrada|stamp|sello|coin|moneda|poster|cartel|\.svg|\.pdf|\.tif", re.I)


# Fotos de una persona (dirigentes, políticos, retratos) que aparecen en categorías de clubes en Commons: nunca van
# de fondo. Un rostro solo se usa en el slide de ESA persona (Visuals.slide_photos, con nombre exacto en Wikidata).
PERSON_TAGS = re.compile(r"\b(surname|given name|politicians?|people|portraits?|births|deaths|men|women|"
                         r"presidents?|presidentes?|dirigentes?|businesspeople|executives|chairm[ae]n|"
                         r"headshots?|selfies?)\b", re.I)


def looks_like_person(photo: Photo) -> bool:
    return bool(PERSON_TAGS.search(photo.tags or "") or PERSON_TAGS.search(photo.file or ""))


def clean_author(raw: str) -> str:
    author = " ".join(TAG_RE.sub(" ", raw).split())
    author = re.sub(r"\s*\(talk\)|\s*\(discusión\)", "", author)
    # firmas de wiki: "Bruno ( Bruno18 15:15, 31 August 2007 (UTC))" -> "Bruno"
    author = re.sub(r"\s*\(?\s*\S*\s*\d{1,2}:\d{2}, \d{1,2} \w+ \d{4} \(UTC\)\)?", "", author)
    author = re.sub(r"\s*\(\s*\)", "", author).strip(" (")
    half = len(author) // 2
    if author[:half].strip() and author[:half].strip() == author[half:].strip():
        author = author[:half].strip()   # Commons a veces repite el texto
    if not author or author.lower() in ("unknown author", "unknown", "anonymous", "anónimo"):
        author = "autor desconocido"
    return author[:60]


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text).split())


def _ids(claims: dict[str, Any], prop: str) -> set[str]:
    out: set[str] = set()
    for c in claims.get(prop, []) or []:
        value = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(value, dict) and value.get("id"):
            out.add(str(value["id"]))
    return out


@dataclass
class Photo:
    subject: str
    file: str          # nombre del archivo en Commons, sin "File:"
    url: str           # miniatura (~1200 px)
    author: str
    license: str
    tags: str = ""     # título + categorías de Commons, normalizados (para la prueba de pertinencia)
    source: str = "Wikimedia Commons"   # dónde está alojada (Flickr, Wikimedia Commons...), se muestra en el crédito
    link: str = ""     # página de origen (fotos de la web con crédito): va en el caption

    @property
    def credit(self) -> str:
        if not self.license:   # foto de la web sin licencia verificada: se acredita al medio/sitio
            return f"Foto: {self.author} ({self.source})"
        return f"Foto: {self.author} / {self.license} · {self.source}"


def natural_grade(img: Any, width: int = 1080) -> Any:
    """Foto a color con el "grade" de la cuenta (como un medio deportivo): más contraste, color apenas más vivo,
    sombras hacia el verde de la marca y grano fino. Se ve natural, no filtrada."""
    import random as _r

    from PIL import Image, ImageEnhance, ImageOps

    if img.width > width:
        img = img.resize((width, int(img.height * width / img.width)), Image.Resampling.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=0.5)
    img = ImageEnhance.Contrast(img).enhance(1.12)
    img = ImageEnhance.Color(img).enhance(1.08)
    shadows = ImageOps.colorize(img.convert("L"), black="#03160D", white="#FFFFFF")
    img = Image.blend(img, shadows, 0.18)            # sombras verdosas, luces casi intactas
    noise = Image.effect_noise(img.size, 22 + _r.Random(img.size[0]).random() * 6).convert("RGB")
    return Image.blend(img, noise, 0.05)


def sketch_effect(img: Any, style: str) -> Any:
    """Convierte una foto (escala de grises, PIL "L") en ilustración de marca:
    - lapiz: bosquejo a lápiz (trazos lima sobre verde oscuro), parece dibujado a mano.
    - comic: historieta (colores planos de la paleta + contorno de tinta).
    La foto sigue siendo de licencia libre: el crédito se mantiene y aclara que fue editada."""
    from PIL import Image, ImageChops, ImageFilter, ImageOps

    if style == "lapiz":
        blur = ImageOps.invert(img).filter(ImageFilter.GaussianBlur(max(4, img.width // 140)))
        # "color dodge": divide la foto por el negativo desenfocado -> papel blanco con trazos oscuros
        dodge = Image.eval(ImageChops.subtract(Image.new("L", img.size, 255), blur), lambda v: max(v, 1))
        sketch = Image.merge("L", [Image.frombytes("L", img.size, bytes(
            min(255, a * 255 // b) for a, b in zip(img.tobytes(), dodge.tobytes(), strict=True)))])
        lines = ImageOps.invert(sketch).filter(ImageFilter.SMOOTH)
        lines = lines.point(lambda v: 0 if v < 28 else min(255, (v - 28) * 3))   # papel limpio, trazo marcado
        return ImageOps.colorize(lines, black="#04140D", mid="#2E7A3A", white="#D4F76A")
    # comic: colores planos (4 tonos) + contorno grueso
    base = img.filter(ImageFilter.MedianFilter(9))
    flat = base.point(lambda v: (v // 64) * 85)
    tone = ImageOps.colorize(flat, black="#06200F", mid="#1F7A45", white="#C6F135")
    edges = base.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 30 else 0).filter(ImageFilter.MaxFilter(3))
    ink = Image.new("RGB", img.size, "#020805")
    return Image.composite(ink, tone, edges)


def _status(exc: Exception) -> str:
    resp = getattr(exc, "response", None)
    return str(resp.status_code) if resp is not None else ""


def _dominant(matches: list[dict[str, Any]], weights: dict[int, int]) -> list[dict[str, Any]]:
    """Entre homónimos (p. ej. Cristiano Ronaldo y su hijo) devuelve solo al claramente más conocido:
    al menos 20 artículos de Wikipedia y 4 veces más que el segundo. Si no, no resuelve nada."""
    ranked = sorted(matches, key=lambda c: weights.get(id(c), 0), reverse=True)
    top, second = weights.get(id(ranked[0]), 0), weights.get(id(ranked[1]), 0)
    return [ranked[0]] if top >= 20 and top >= 4 * max(second, 1) else []


class PhotoFinder:
    def __init__(self, index_path: Path, image_dir: Path, client: httpx.Client | None = None,
                 offline: bool = False, colors: tuple[str, str, str] = ("#03160D", "#1C6B43", "#C8F7A0")) -> None:
        self.index_path = index_path
        self.image_dir = image_dir
        self.client = client or httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA})
        self.offline = offline
        self.colors = colors
        self.index: dict[str, Any] = {}
        if index_path.exists():
            try:
                self.index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.index = {}

    def _save(self) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        r = self._get_retry(url, {**params, "format": "json"})
        data = r.json()
        return data if isinstance(data, dict) else {}

    def _get_retry(self, url: str, params: dict[str, Any]) -> httpx.Response:
        """GET con reintentos ante 429/5xx (Wikimedia limita los pedidos desde IPs de Actions): espera Retry-After o
        2, 5 y 10 s. Deja el código HTTP en el log para saber por qué falló."""
        waits = (2.0, 5.0, 10.0)
        for i in range(len(waits) + 1):
            r = self.client.get(url, params=params)
            if r.status_code not in (429, 500, 502, 503, 504) or i == len(waits):
                if r.status_code >= 400:
                    log.info("HTTP %s en %s", r.status_code, url.split("/")[2])
                r.raise_for_status()
                return r
            try:
                wait = min(20.0, float(r.headers.get("Retry-After", waits[i])))
            except ValueError:
                wait = waits[i]
            log.info("HTTP %s en %s: reintento %s en %.0fs", r.status_code, url.split("/")[2], i + 1, wait)
            time.sleep(wait)
        raise httpx.HTTPError("sin respuesta")   # inalcanzable

    # ---- búsqueda ---------------------------------------------------------------------
    def find(self, name: str, team_qid: str = "") -> Photo | None:
        """Foto libre de un futbolista o entrenador por nombre (con caché, también de los 'no encontrado').
        Solo si UNA persona de Wikidata coincide con el nombre completo (o una sola juega/jugó en `team_qid`)."""
        key = fold(name) + (f"@{team_qid}" if team_qid else "")
        if len(key) < 4 or len(key.split()) < 2 and len(key) < 6:
            return None
        if key in self.index and self.index[key]:
            return Photo(**self.index[key])
        if self.offline:
            return Photo(**self.index[key]) if self.index.get(key) else None
        photo: Photo | None = None
        if key not in self.index:   # un "no encontrado" viejo no repite Wikidata, pero sí prueba Openverse
            try:
                photo = self._lookup(name, team_qid)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                log.info("foto de %s: búsqueda falló (%s)", name, type(exc).__name__)
                return None   # no se cachea el error de red: se reintenta en otro run
        if photo is None:   # respaldo: CC de Flickr/Openverse solo con el nombre completo y contexto de fútbol
            photo = self.person_photo_openverse(name)
            if photo:
                log.info("foto de %s desde %s", name, photo.source)
        self.index[key] = asdict(photo) if photo else None
        self._save()
        return photo

    def _lookup(self, name: str, team_qid: str = "") -> Photo | None:
        found = self._get(WIKIDATA, {"action": "wbsearchentities", "search": name, "language": "es",
                                     "uselang": "es", "type": "item", "limit": 7}).get("search", [])
        ids = [str(e["id"]) for e in found if e.get("id")]
        if not ids:
            return None
        ents = self._get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(ids),
                                    "props": "claims|labels|aliases|sitelinks", "languages": "es|en"}).get("entities", {})
        want = set(fold(name).split())
        matches: list[dict[str, Any]] = []
        weights: dict[int, int] = {}
        for qid in ids:
            ent = ents.get(qid) or {}
            claims = ent.get("claims") or {}
            if HUMAN not in _ids(claims, "P31") or not (_ids(claims, "P106") & FOOTBALL_OCCUPATIONS):
                continue
            names = [v.get("value", "") for v in (ent.get("labels") or {}).values()]
            names += [a.get("value", "") for al in (ent.get("aliases") or {}).values() for a in al]
            if not any(want <= set(fold(n).split()) for n in names if n):
                continue
            matches.append(claims)
            weights[id(claims)] = len(ent.get("sitelinks") or {})
        if len(matches) > 1:
            matches = _dominant(matches, weights) or matches
        if team_qid:
            in_team = [c for c in matches if team_qid in _ids(c, "P54")]
            matches = in_team or matches
            if not in_team and len(matches) > 1:
                matches = []
        if len(matches) != 1:
            if matches:
                log.info("foto de %s: %s personas con ese nombre, ninguna segura", name, len(matches))
            return None   # dudoso: mejor sin foto que la cara de otra persona
        claims = matches[0]
        images = [((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") for c in claims.get("P18", [])]
        for file in [i for i in images if isinstance(i, str)]:
            photo = self._commons(name, file)
            if photo:
                return photo
        # sin P18 (o con licencia no libre): fotos de la categoría de Commons de ESA persona (P373)
        want_words = fold(name).split()
        for cat in [c for c in [((x.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                                for x in claims.get("P373", [])] if isinstance(c, str)][:1]:
            for ph in self.search_backgrounds(f"cat:{cat}", limit=6):
                if all(w in ph.tags for w in want_words[-1:]):
                    return Photo(**{**asdict(ph), "subject": name})
        return None

    def _commons(self, subject: str, file: str) -> Photo | None:
        pages = self._get(COMMONS, {"action": "query", "titles": f"File:{file}", "prop": "imageinfo",
                                    "iiprop": "url|extmetadata|mime", "iiurlwidth": 1200}).get("query", {}).get("pages", {})
        for page in pages.values():
            for info in page.get("imageinfo", []) or []:
                meta = info.get("extmetadata") or {}
                lic = str((meta.get("LicenseShortName") or {}).get("value", "")).strip()
                if not LICENSE_OK.match(lic) or "nc" in lic.lower() or "nd" in lic.lower().replace("and", ""):
                    log.info("foto de %s descartada por licencia: %s", subject, lic or "?")
                    return None
                author = clean_author(str((meta.get("Artist") or {}).get("value", "")))
                url = str(info.get("thumburl") or info.get("url") or "")
                if not url or not str(info.get("mime", "image/jpeg")).startswith("image/"):
                    return None
                return Photo(subject=subject, file=file, url=url, author=author, license=lic)
        return None

    def commons_file(self, subject: str, file: str) -> Photo | None:
        """Un archivo puntual de Commons elegido a mano (p. ej. la portada de un club), con licencia verificada."""
        key = "file:" + fold(file)
        if key in self.index:
            hit = self.index[key]
            return Photo(**hit) if hit else None
        if self.offline:
            return None
        try:
            photo = self._commons(subject, file)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.info("archivo %s: falló (%s)", file, type(exc).__name__)
            return None
        self.index[key] = asdict(photo) if photo else None
        self._save()
        return photo

    # ---- clubes y selecciones -----------------------------------------------------------
    def find_club(self, name: str, country: str = "Q733") -> dict[str, Any]:
        """Escudo (P154) y foto (P18 del club o de su estadio) libres de un club o selección en Wikidata/Commons."""
        key = "club:" + fold(name)
        if len(key) < 8:
            return {"logo": None, "image": None}
        if key in self.index and ("category" in (self.index[key] or {}) or self.offline):
            hit = self.index[key] or {}
            got: dict[str, Any] = {k: (Photo(**v) if v else None) for k, v in (("logo", hit.get("logo")),
                                                                              ("image", hit.get("image")))}
            got["category"] = hit.get("category")
            got["qid"] = hit.get("qid")
            return got
        if self.offline:
            return {"logo": None, "image": None}
        try:
            got = self._lookup_club(name, country)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.info("club %s: búsqueda falló (%s)", name, type(exc).__name__)
            return {"logo": None, "image": None}
        self.index[key] = {k: (asdict(v) if isinstance(v, Photo) else v) for k, v in got.items()}
        self._save()
        return got

    def _lookup_club(self, name: str, country: str) -> dict[str, Any]:
        ids: list[str] = []
        for q in (name, f"Club {name}", f"selección de fútbol de {name}"):
            for e in self._get(WIKIDATA, {"action": "wbsearchentities", "search": q, "language": "es", "uselang": "es",
                                          "type": "item", "limit": 8}).get("search", []):
                if e.get("id") and e["id"] not in ids:
                    ids.append(str(e["id"]))
        none: dict[str, Any] = {"logo": None, "image": None, "category": None, "qid": None}
        if not ids:
            return none
        ents = self._get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(ids[:50]),
                                    "props": "claims|labels|aliases|sitelinks", "languages": "es|en"}).get("entities", {})
        want = set(fold(name).split())
        matches = []
        for qid in ids:
            ent = ents.get(qid) or {}
            claims = ent.get("claims") or {}
            if not (_ids(claims, "P31") & CLUB_TYPES) or "Q2736" not in _ids(claims, "P641") and \
                    "Q6979593" not in _ids(claims, "P31"):
                continue   # solo fútbol (P641 = fútbol) o selecciones
            names = [v.get("value", "") for v in (ent.get("labels") or {}).values()]
            names += [a.get("value", "") for al in (ent.get("aliases") or {}).values() for a in al]
            if any(want <= set(fold(n).split()) for n in names if n):
                matches.append((qid, claims))
        local = [m for m in matches if country in _ids(m[1], "P17")]
        pick = local[0] if local else (matches[0] if len(matches) == 1 else None)
        if pick is None:
            log.info("club %s: %s coincidencias, ninguna segura", name, len(matches))
            return none

        def files(claims: dict[str, Any], prop: str) -> list[str]:
            vals = [((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") for c in claims.get(prop, [])]
            return [v for v in vals if isinstance(v, str)]

        claims = pick[1]
        logo = next((p for f in files(claims, "P154") if (p := self._commons(name, f))), None)
        image = next((p for f in files(claims, "P18") if (p := self._commons(name, f))), None)
        if image is None:
            venues = sorted(_ids(claims, "P115"))[:2]
            if venues:
                vents = self._get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(venues),
                                             "props": "claims"}).get("entities", {})
                for v in venues:
                    image = next((p for f in files((vents.get(v) or {}).get("claims") or {}, "P18")
                                  if (p := self._commons(name, f))), None)
                    if image:
                        break
        cats = [((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") for c in claims.get("P373", [])]
        category = next((c for c in cats if isinstance(c, str)), None)   # categoría de Commons del club/selección
        return {"logo": logo, "image": image, "category": category, "qid": pick[0]}

    def logo_uri(self, photo: Photo, width: int = 360) -> str | None:
        """Escudo tal cual (PNG con transparencia), como data URI. Sin duotono: no se modifica."""
        from PIL import Image

        self.image_dir.mkdir(parents=True, exist_ok=True)
        out = self.image_dir / f"logo-{hashlib.sha1(photo.url.encode()).hexdigest()[:16]}.png"
        if not out.exists():
            if self.offline:
                return None
            try:
                r = self.client.get(photo.url)
                img = Image.open(io.BytesIO(r.content)).convert("RGBA") if r.status_code == 200 else None
            except (httpx.HTTPError, OSError, ValueError):
                img = None
            if img is None:
                return None
            if img.width > width:
                img = img.resize((width, int(img.height * width / img.width)), Image.Resampling.LANCZOS)
            img.save(out, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(out.read_bytes()).decode()

    # ---- fondos variados (Commons) --------------------------------------------------------
    def search_backgrounds(self, query: str, limit: int = 12) -> list[Photo]:
        """Fotos libres de Commons para usar de fondo (partidos, estadios, hinchadas, época). Con caché."""
        key = "bg:" + fold(query)
        if key in self.index:
            return [p for p in (Photo(**p) for p in self.index[key] or []) if is_soccer(p, query)]
        if self.offline:
            return []
        gen: dict[str, Any] = {"generator": "search", "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6,
                               "gsrlimit": 30}
        if query.startswith("cat:"):   # archivos de una categoría de Commons (ya son del club o la selección)
            gen = {"generator": "categorymembers", "gcmtitle": "Category:" + query[4:], "gcmtype": "file",
                   "gcmlimit": 40, "gcmsort": "timestamp", "gcmdir": "desc"}
        try:
            data = self._get(COMMONS, {
                "action": "query", **gen, "prop": "imageinfo|categories",
                "clshow": "!hidden", "cllimit": "max",
                "iiprop": "url|extmetadata|mime|size", "iiurlwidth": 1200})
        except (httpx.HTTPError, ValueError) as exc:
            log.info("fondos '%s': Commons falló (%s), pruebo Openverse", query, type(exc).__name__)
            return [] if query.startswith("cat:") else self.openverse(query, limit)   # sin cachear: se reintenta
        pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: int(p.get("index", 99)))
        out: list[Photo] = []
        for page in pages:
            title = str(page.get("title", "")).removeprefix("File:")
            if BG_SKIP.search(title):
                continue
            for info in page.get("imageinfo", []) or []:
                w, h = int(info.get("width", 0) or 0), int(info.get("height", 0) or 0)
                if w < 900 or h < 500 or not str(info.get("mime", "")).startswith(("image/jpeg", "image/png")):
                    continue
                photo = self._from_info(query, title, info)
                if photo:
                    cats = " ".join(str(c.get("title", "")).removeprefix("Category:")
                                    for c in page.get("categories", []) or [])
                    photo.tags = fold(f"{title} {cats}")
                    if not is_soccer(photo, query):
                        log.info("fondo '%s' descartado (no es de fútbol): %s", query, title)
                        continue
                    out.append(photo)
            if len(out) >= limit:
                break
        if len(out) < limit and not query.startswith("cat:"):
            known = {p.file for p in out}
            out += [p for p in self.openverse(query, limit - len(out)) if p.file not in known]
        self.index[key] = [asdict(p) for p in out]
        self._save()
        return out

    # ---- fotos de la web con crédito (og:image de páginas elegidas) -----------------------------
    def web_photo(self, page_url: str) -> Photo | None:
        """Foto principal (og:image) de una página web elegida (nota de un medio, ficha de la fuente de la historia).
        Decisión del usuario (30-dic-2026): se usan con crédito visible al medio/sitio y enlace en el caption, aunque no
        tengan licencia libre. Solo si la página y la imagen son de fútbol. Sin claves; con caché."""
        from urllib.parse import urljoin, urlparse

        key = "web:" + page_url
        if key in self.index:
            hit = self.index[key]
            return Photo(**hit) if hit else None
        if self.offline or not page_url.startswith("https://"):
            return None
        try:
            r = self.client.get(page_url)
            r.raise_for_status()
            html = r.text[:400_000]
        except httpx.HTTPError as exc:
            log.info("página %s: falló (%s)", page_url, type(exc).__name__)
            return None

        def meta(*names: str) -> str:
            for n in names:
                for m in re.finditer(r"<meta\b[^>]*>", html, re.I):
                    tag = m.group(0)
                    if re.search(rf"""(?:property|name)\s*=\s*["']{re.escape(n)}["']""", tag, re.I):
                        c = re.search(r"""content\s*=\s*["']([^"']*)["']""", tag, re.I)
                        if c:
                            return unescape(c.group(1)).strip()
            return ""

        img = meta("og:image:secure_url", "og:image", "twitter:image")
        if not img:
            return None
        host = (urlparse(page_url).hostname or "").removeprefix("www.")
        title, desc = meta("og:title", "twitter:title"), meta("og:description", "description")
        img = urljoin(page_url, img)
        hay = f" {fold(title + ' ' + desc + ' ' + img.rsplit('/', 1)[-1])} "
        photo: Photo | None = None
        if not NON_SOCCER.search(hay) and FOOTBALL_TERMS.search(hay):
            site = meta("og:site_name") or host
            photo = Photo(subject=title or host, file="web:" + img, url=img, author=site, license="", tags=hay,
                          source=host, link=page_url)
        else:
            log.info("página %s descartada: no es claramente de fútbol", page_url)
        self.index[key] = asdict(photo) if photo else None
        self._save()
        return photo

    # ---- Openverse (CC de Flickr y otras fuentes, con autor y licencia) ------------------------
    def openverse(self, query: str, limit: int = 12, min_width: int = 900) -> list[Photo]:
        """Fotos con licencia CC (BY, BY-SA, CC0, dominio público; nunca NC ni ND) de Openverse. Con caché.
        Devuelve solo fotos con autor, enlace de origen y tamaño usable. La licencia se verifica en cada resultado."""
        key = "ov:" + fold(query)
        if key in self.index:
            return [p for p in (Photo(**p) for p in self.index[key] or []) if is_soccer(p, query)]
        if self.offline:
            return []
        try:
            data = self._get_plain(OPENVERSE, {
                "q": query, "license": ",".join(OPENVERSE_LICENSES), "source": OPENVERSE_SOURCES,
                "category": "photograph", "page_size": 30, "mature": "false", "extension": "jpg"})
        except (httpx.HTTPError, ValueError) as exc:
            log.info("openverse '%s': falló (%s %s)", query, type(exc).__name__, _status(exc))
            return []
        out: list[Photo] = []
        for r in data.get("results", []) or []:
            lic = str(r.get("license") or "").lower()
            if lic not in OPENVERSE_LICENSES:
                continue
            w, h = int(r.get("width") or 0), int(r.get("height") or 0)
            url = str(r.get("url") or "")
            if (w and w < min_width) or (h and h < 500) or not url.startswith("https://"):
                continue
            title = str(r.get("title") or "")
            if BG_SKIP.search(title):
                continue
            author = clean_author(str(r.get("creator") or ""))
            if author == "autor desconocido" and lic in ("by", "by-sa"):
                continue   # CC BY exige nombrar al autor
            name = OPENVERSE_LICENSES[lic] + (f" {r.get('license_version')}" if lic in ("by", "by-sa") else "")
            tags = " ".join(str(t.get("name", "")) for t in (r.get("tags") or []) if isinstance(t, dict))
            src = {"flickr": "Flickr"}.get(str(r.get("source") or ""), str(r.get("source") or "Openverse").title())
            ph = Photo(subject=query, file=f"ov:{r.get('id')}", url=url, author=author, license=name,
                       tags=fold(f"{title} {tags}"), source=src)
            if not is_soccer(ph, query):
                continue
            out.append(ph)
            if len(out) >= limit:
                break
        self.index[key] = [asdict(p) for p in out]
        self._save()
        return out

    def _get_plain(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        r = self.client.get(url, params=params)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def person_photo_openverse(self, name: str, team: str = "") -> Photo | None:
        """Foto de una persona SOLO si el título/etiquetas nombran su nombre completo Y hablan de fútbol (o de su club):
        evita la cara de un homónimo. Sin coincidencia exacta, None."""
        want = fold(name).split()
        if len(want) < 2:
            return None
        for ph in self.openverse(f"{name} futbol"):
            hay = f" {ph.tags} "
            if all(f" {w} " in hay for w in want) and (
                    FOOTBALL_TERMS.search(hay) or (team and is_relevant(ph, [team]))):
                return ph
        return None

    def _from_info(self, subject: str, file: str, info: dict[str, Any]) -> Photo | None:
        meta = info.get("extmetadata") or {}
        lic = str((meta.get("LicenseShortName") or {}).get("value", "")).strip()
        if not LICENSE_OK.match(lic) or "nc" in lic.lower() or "nd" in lic.lower().replace("and", ""):
            return None
        author = clean_author(str((meta.get("Artist") or {}).get("value", "")))
        url = str(info.get("thumburl") or info.get("url") or "")
        return Photo(subject=subject, file=file, url=url, author=author, license=lic) if url else None

    # ---- imagen procesada -------------------------------------------------------------
    STYLES = ("duo", "gold", "mono", "soft")

    def duotone_uri(self, photo: Photo, width: int = 1080, style: str = "duo") -> str | None:
        """Baja la foto (con caché) y devuelve un data URI JPEG con un tratamiento de marca.

        Estilos (se alternan entre slides para que no se vean repetidas):
        - duo: duotono verde de la marca.   - gold: duotono verde oscuro → dorado.
        - mono: blanco y negro con contraste y grano.   - soft: duotono + desenfoque suave y viñeta.
        Solo se aplica a fotos con licencia libre; el crédito indica que la imagen fue editada."""
        from PIL import Image, ImageEnhance, ImageFilter, ImageOps

        self.image_dir.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1((photo.url + "|".join(self.colors) + style).encode()).hexdigest()[:16]
        out = self.image_dir / f"{tag}.jpg"
        if not out.exists():
            if photo.url.startswith("file://"):
                from urllib.parse import unquote, urlparse

                content = Path(unquote(urlparse(photo.url).path)).read_bytes()
            else:
                if self.offline:
                    return None
                try:
                    r = self.client.get(photo.url)
                except httpx.HTTPError as exc:
                    log.info("no se pudo bajar la foto (%s)", type(exc).__name__)
                    return None
                if r.status_code != 200 or not r.content:
                    return None
                content = r.content
            try:
                color: Image.Image = ImageOps.exif_transpose(Image.open(io.BytesIO(content))).convert("RGB")
            except (OSError, ValueError):
                return None
            if style == "natural":
                natural_grade(color, width).save(out, "JPEG", quality=88, optimize=True)
                return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()
            img: Image.Image = color.convert("L")
            if img.width > width:
                img = img.resize((width, int(img.height * width / img.width)), Image.Resampling.LANCZOS)
            img = ImageOps.autocontrast(img, cutoff=1)
            img = ImageEnhance.Contrast(img).enhance(1.15)
            black, mid, white = self.colors
            if style in ("lapiz", "comic"):
                tone = sketch_effect(img, style)
            elif style == "gold":
                tone = ImageOps.colorize(img, black="#04140D", mid="#2E5E3A", white="#F5C542")
            elif style == "mono":
                img = ImageEnhance.Contrast(img).enhance(1.35)
                import random as _r

                rnd = _r.Random(tag)
                noise = Image.effect_noise(img.size, 28)
                img = Image.blend(img, noise.convert("L"), 0.08 + rnd.random() * 0.04)
                tone = ImageOps.colorize(img, black="#050A07", mid="#5A6B60", white="#EDEDE6")
            elif style == "soft":
                img = img.filter(ImageFilter.GaussianBlur(2.2))
                tone = ImageOps.colorize(img, black=black, mid=mid, white=white)
            else:
                tone = ImageOps.colorize(img, black=black, mid=mid, white=white)
            if style in ("soft", "mono"):   # viñeta
                mask = Image.new("L", tone.size, 0)
                from PIL import ImageDraw

                d = ImageDraw.Draw(mask)
                w, h = tone.size
                d.ellipse((-w * 0.15, -h * 0.1, w * 1.15, h * 1.1), fill=255)
                mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 6))
                dark = Image.new("RGB", tone.size, "#020805")
                tone = Image.composite(tone, dark, mask)
            tone.save(out, "JPEG", quality=86, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


class CrestFinder:
    """Escudo del club por nombre (TheSportsDB searchteams, gratis). Se usa tal cual, sin modificarlo."""

    def __init__(self, index_path: Path, key: str = "123", client: httpx.Client | None = None,
                 offline: bool = False, country: str = "Paraguay", league_ids: list[str] | None = None,
                 apifootball_key: str = "") -> None:
        self.index_path = index_path
        self.apifootball_key = apifootball_key   # respaldo: /teams?search= de API-Football (plan gratis)
        self.country = country
        self.league_ids = league_ids if league_ids is not None else ["4687"]   # Primera División de Paraguay
        self._teams: list[dict[str, Any]] | None = None
        self.known: dict[str, str] = {}
        self.key = key or "123"
        self.client = client or httpx.Client(timeout=15, follow_redirects=True)
        self.offline = offline
        self.index: dict[str, str | None] = {}
        if index_path.exists():
            try:
                self.index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.index = {}

    def _league_teams(self) -> list[dict[str, Any]]:
        """Equipos de las ligas configuradas (lookup_all_teams), una vez por run. Evita homónimos de otros países."""
        if self._teams is not None:
            return self._teams
        self._teams = []
        if self.key == "123":
            return self._teams   # la clave gratis devuelve siempre una liga de muestra: no sirve
        for lid in self.league_ids:
            try:
                r = self.client.get(f"https://www.thesportsdb.com/api/v1/json/{self.key}/lookup_all_teams.php",
                                    params={"id": lid})
                r.raise_for_status()
                got = (r.json() or {}).get("teams") or []
                self._teams += [{**t, "strSport": t.get("strSport") or "Soccer"} for t in got]
            except (httpx.HTTPError, ValueError) as exc:
                log.info("equipos de la liga %s: %s", lid, type(exc).__name__)
        log.info("escudos: %s equipos de las ligas configuradas", len(self._teams))
        return self._teams

    def learn(self, known: dict[str, str]) -> None:
        """Escudos ya conocidos por los partidos cargados (nombre -> URL del escudo de la API)."""
        for name, url in known.items():
            if name and url and not url.startswith("data:"):
                self.known[fold(name)] = url

    def find(self, name: str) -> str | None:
        key = fold(name)
        if len(key) < 3:
            return None
        for k, url in self.known.items():
            if k == key or (len(key) >= 5 and key in k.split()):
                return url
        if key in self.index and self.index[key]:
            return self.index[key]
        if self.offline:
            return None
        teams = list(self._league_teams())
        try:
            r = self.client.get(f"https://www.thesportsdb.com/api/v1/json/{self.key}/searchteams.php", params={"t": name})
            r.raise_for_status()
            teams += (r.json() or {}).get("teams") or []
        except (httpx.HTTPError, ValueError) as exc:
            log.info("escudo de %s: búsqueda falló (%s)", name, type(exc).__name__)
            if not teams:
                return None
        matches = []
        for t in teams:
            if str(t.get("strSport", "")).lower() != "soccer":
                continue
            names = [t.get("strTeam", ""), *str(t.get("strTeamAlternate", "") or "").split(",")]
            if any(fold(n) == key or (key in fold(n).split() and len(key) >= 5) for n in names if n):
                matches.append(t)
        # Homónimos (Olimpia de Paraguay y de Honduras): primero el del país preferido; si no, solo si es único.
        local = [t for t in matches if fold(str(t.get("strCountry", ""))) == fold(self.country)]
        pick = local[0] if local else (matches[0] if len(matches) == 1 else None)
        badge = (pick or {}).get("strBadge") or None
        if badge is None and self.apifootball_key:
            badge = self._apifootball(name)
            teams = teams or ([{"x": 1}] if badge else [])
        if badge is None:
            log.info("escudo de %s: %s coincidencias, ninguna segura", name, len(matches))
            if not teams:
                return None   # sin datos (p. ej. límite de la API): no se guarda el "no encontrado"
        self.index[key] = badge
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        return badge

    def _apifootball(self, name: str) -> str | None:
        """Escudo por nombre en API-Football (1 pedido, cacheado). Primero el club del país preferido."""
        q = re.sub(r"[^A-Za-z0-9 ]", "", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()).strip()
        if len(q) < 3:
            return None
        try:
            r = self.client.get("https://v3.football.api-sports.io/teams", params={"search": q},
                                headers={"x-apisports-key": self.apifootball_key})
            r.raise_for_status()
            found = [(t.get("team") or {}) for t in (r.json() or {}).get("response", []) or []]
        except (httpx.HTTPError, ValueError) as exc:
            log.info("escudo de %s en API-Football: %s", name, type(exc).__name__)
            return None
        key = fold(name)
        same = [t for t in found if fold(str(t.get("name", ""))) == key or key in fold(str(t.get("name", ""))).split()]
        local = [t for t in same if fold(str(t.get("country", ""))) == fold(self.country)]
        pick = local[0] if local else (same[0] if len(same) == 1 else None)
        return str(pick["logo"]) if pick and pick.get("logo") else None


# Palabras que no identifican a un club o jugador (no cuentan para la prueba de pertinencia)
NOT_SPECIFIC = {"club", "futbol", "football", "soccer", "sport", "sports", "sportivo", "deportivo", "atletico",
                "estadio", "stadium", "hinchada", "fans", "team", "united", "city", "real", "national", "seleccion",
                "de", "del", "la", "el", "los", "las", "fc", "cf", "sc", "ac"}

# Tema visual de cada pieza: decide la ilustración propia (templates/arte.html) cuando no hay foto pertinente
TEMA_POR_CATEGORIA = {"fichaje_oficial": "fichaje", "lesion": "lesion", "resultado": "gol",
                      "declaracion": "declaracion"}
TEMA_POR_PILAR = {"PREVIA": "pizarra", "POST_PARTIDO": "gol", "AGENDA": "pizarra", "JORNADA": "pizarra",
                  "LEGIONARIOS": "legionarios", "HISTORIA_DATO": "estadio"}


def is_soccer(photo: Photo, query: str = "") -> bool:
    """True si la foto es de fútbol: no nombra otro deporte (NON_SOCCER) y su título/categorías hablan de fútbol o
    nombran algo específico de la búsqueda (club, estadio, torneo). Ante la duda, no se usa: mejor el fondo neutro."""
    hay = f" {photo.tags or fold(photo.file)} "
    if NON_SOCCER.search(hay):
        return False
    if query.startswith("cat:"):
        return True   # categoría de Commons del club o la selección: ya es de fútbol
    return bool(FOOTBALL_TERMS.search(hay)) or is_relevant(photo, [query])


def is_relevant(photo: Photo, terms: list[str]) -> bool:
    """True si el título o las categorías de la foto nombran alguno de los términos (club, jugador, selección).
    Evita, por ejemplo, ilustrar una noticia de Olimpia con la hinchada de otro club."""
    words = {w for t in terms for w in fold(t).split() if len(w) >= 4 and w not in NOT_SPECIFIC}
    if not words:
        return False
    hay = f" {photo.tags or fold(photo.file)} "
    return any(f" {w} " in hay for w in words)


def visual_theme(pillar: str, data: dict[str, Any]) -> str:
    if data.get("tema_visual"):
        return str(data["tema_visual"])
    if pillar == "NOTICIA":
        tema = TEMA_POR_CATEGORIA.get(str(data.get("categoria") or ""))
        if tema:
            return tema
        ents = " ".join(fold(str(e)) for e in data.get("entidades", []) or [])
        return "hinchada" if ("paraguay" in ents or "albirroja" in ents) else "estadio"
    return TEMA_POR_PILAR.get(pillar, "estadio")


class Visuals:
    """Decide la foto y el escudo de cada pieza. Sin foto pertinente, la plantilla usa una ilustración propia
    según el tema de la pieza (templates/arte.html)."""

    def __init__(self, photos: PhotoFinder | None, crests: CrestFinder | None,
                 generic: list[str] | None = None, generic_pillars: list[str] | None = None,
                 styles: list[str] | None = None, cover_style: str = "natural",
                 aliases: dict[str, str] | None = None, own_roots: list[Path] | None = None,
                 covers: dict[str, str] | None = None, club_colors: dict[str, list[str]] | None = None) -> None:
        self.photos = photos
        self.club_colors = {fold(k): [str(c) for c in v][:2] for k, v in (club_colors or {}).items()
                            if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v[0])) and len(v) >= 2}
        # Portada elegida a mano por club (archivo de Commons): pisa la foto de Wikidata, que puede estar vieja
        # (p. ej. Cerro Porteño: la Wikidata muestra la Olla anterior a la remodelación de 2017).
        self.covers = {fold(k): str(v) for k, v in (covers or {}).items()}
        # Persona o apodo -> equipo (p. ej. "Gustavo Alfaro" -> "Paraguay", "Decano" -> "Olimpia"): así una noticia
        # del DT de la selección lleva el escudo de la selección aunque el texto no la nombre.
        self.aliases = {fold(k): str(v) for k, v in (aliases or {}).items()}
        self.cover_style = cover_style
        # Fuentes de portada que el usuario viene rechazando por la foto (ver media/feedback.py): se saltean.
        self.avoid: set[str] = set()
        # Tratamiento de las fotos libres (se alternan por slide). "lapiz" y "comic" las pasan a bosquejo o
        # historieta (sketch_effect); se activan con render.estilos_foto en settings.yaml.
        valid = set(PhotoFinder.STYLES) | {"lapiz", "comic", "natural"}
        self.styles = [st for st in (styles or []) if st in valid] or list(PhotoFinder.STYLES)
        self.crests = crests
        self.generic = generic or []
        # El banco genérico (estadios, hinchadas sin contexto) solo se usa en estos pilares. En las noticias
        # una foto que no tiene que ver confunde: mejor la ilustración propia.
        self.generic_pillars = set(generic_pillars if generic_pillars is not None else ["HISTORIA_DATO"])
        # assets/fotos/ del repo + las fotos que el editor manda por Telegram (rama bot-state, fotos/)
        self.own_roots = own_roots or [OWN_DIR]

    def own_dirs(self, name: str) -> list[Path]:
        return [r / name for r in self.own_roots if name and (r / name).is_dir()]

    def backgrounds(self, pillar: str, data: dict[str, Any], n: int, used: dict[str, str],
                    today: str, block_days: int = 21) -> list[dict[str, Any]]:
        """Fondos distintos para cada slide: primero los de la época/tema (data.fondos), después los del club
        y al final el banco genérico. Salta los usados en los últimos `block_days` días (rotación)."""
        if self.photos is None or n <= 0:
            return []
        from datetime import date as _date

        def recent(file: str) -> bool:
            try:
                return (_date.fromisoformat(today) - _date.fromisoformat(used.get(file, "1900-01-01"))).days < block_days
            except ValueError:
                return False

        _, teams = self.subjects(pillar, data)
        queries = [str(q) for q in data.get("fondos", []) or [] if q]
        cat_q: list[str] = []
        for t in teams[:2]:   # primero las fotos de la categoría de Commons del club o la selección (P373)
            cat = self.photos.find_club(self.aliases.get(fold(t), t)).get("category")
            if cat and f"cat:{cat}" not in cat_q:
                cat_q.append(f"cat:{cat}")
        queries += cat_q
        team_q = {f"{t} {w}": t for t in teams[:2] for w in ("estadio", "hinchada")}
        queries += list(team_q)
        if pillar in self.generic_pillars:
            queries += self.generic
        picked: list[dict[str, Any]] = []
        files: set[str] = set()
        # 1) fotos propias o con permiso (assets/fotos/ y las que manda el editor por Telegram), por pertinencia
        # (carpeta del tema > protagonista > equipo) y rotando: primero la que hace más que no se usa
        excluded = {str((data.get("photo") or {}).get("file") or "")}
        for mine in own_photos.choose(self.own_roots, self._own_tiers(pillar, data), used, n, excluded):
            ph = Photo(subject=mine.path.stem, file=mine.key, url=mine.path.as_uri(),
                       author=mine.credit or own_photos.NO_CREDIT, license="")
            uri = self.photos.duotone_uri(ph, style=PhotoFinder.STYLES[len(picked) % len(PhotoFinder.STYLES)])
            if uri:
                picked.append({"uri": uri, "credit": f"Foto: {ph.author}", "subject": mine.path.stem, "file": ph.file})
                files.add(ph.file)
        # 1b) fotos fijas elegidas a mano en config/historias.yaml (fotos_commons: ["File:Archivo.jpg"]): mandan sobre
        # cualquier búsqueda. Se verifica licencia y que no sean de otro deporte.
        for ref in data.get("fotos_commons", []) or []:
            if len(picked) >= n:
                break
            fname = str(ref).removeprefix("File:").removeprefix("Archivo:").strip()
            fija = self.photos.commons_file(str(data.get("tema") or fname), fname) if fname else None
            if fija is None or fija.file in files or recent(fija.file) or NON_SOCCER.search(f" {fold(fija.file)} "):
                continue
            style = self.styles[(len(picked) + len(used)) % len(self.styles)]
            uri = self.photos.duotone_uri(fija, style=style)
            if uri:
                picked.append({"uri": uri, "credit": fija.credit + " · editada", "subject": fname, "file": fija.file})
                files.add(fija.file)
        # 1c) fotos de la web con crédito: og:image de páginas elegidas (config `paginas_web` de la historia)
        for page in data.get("paginas_web", []) or []:
            if len(picked) >= n:
                break
            web = self.photos.web_photo(str(page))
            if web is None or web.file in files or recent(web.file):
                continue
            style = self.styles[(len(picked) + len(used)) % len(self.styles)]
            uri = self.photos.duotone_uri(web, style=style)
            if uri:
                picked.append({"uri": uri, "credit": web.credit + " · editada", "subject": web.subject,
                               "file": web.file, "link": web.link})
                files.add(web.file)
        curated = {str(q) for q in data.get("fondos", []) or []} | set(cat_q)
        for q in queries:
            taken = 0
            for ph in self.photos.search_backgrounds(q):
                if ph.file in files or recent(ph.file) or looks_like_person(ph):
                    continue
                if q in team_q and not is_relevant(ph, [team_q[q]]):
                    continue   # la búsqueda trajo una foto que no nombra al club: no se usa
                style = self.styles[(len(picked) + len(used)) % len(self.styles)]
                uri = self.photos.duotone_uri(ph, style=style)
                if not uri:
                    continue
                picked.append({"uri": uri, "credit": ph.credit + " · editada", "subject": q, "file": ph.file})
                files.add(ph.file)
                taken += 1
                # las búsquedas de la época/tema aportan hasta 2 fotos; las genéricas, 1 (más variedad)
                if taken >= (2 if q in curated else 1) or len(picked) >= n:
                    break
            if len(picked) >= n:
                break
        if len(picked) < n:   # faltan: segunda pasada tomando más de cada búsqueda
            for q in queries:
                for ph in self.photos.search_backgrounds(q):
                    if len(picked) >= n:
                        break
                    if ph.file in files or recent(ph.file) or looks_like_person(ph):
                        continue
                    if q in team_q and not is_relevant(ph, [team_q[q]]):
                        continue
                    style = self.styles[(len(picked) + len(used)) % len(self.styles)]
                    uri = self.photos.duotone_uri(ph, style=style)
                    if uri:
                        picked.append({"uri": uri, "credit": ph.credit + " · editada", "subject": q,
                                       "file": ph.file})
                        files.add(ph.file)
        for p in picked:
            used[p["file"]] = today
        log.info("fondos para %s: %s", pillar, ", ".join(p["subject"] for p in picked) or "ninguno")
        return picked

    def _own_tiers(self, pillar: str, data: dict[str, Any]) -> list[list[str]]:
        """Carpetas de fotos propias de más a menos pertinentes: tema/pedido > protagonistas (nombre exacto) > equipos."""
        people, teams = self.subjects(pillar, data)
        topic = [str(data.get("carpeta_fotos") or ""), str(data.get("topic_key") or "")]
        who = [own_photos.slug(str(x)) for x in [*(data.get("protagonistas") or []), *people] if x]
        return [[t for t in topic if t], who, [own_photos.slug(t) for t in teams]]

    def own_person(self, name: str, used: dict[str, str]) -> own_photos.OwnPhoto | None:
        got = own_photos.choose(self.own_roots, [[own_photos.slug(name)]], used, 1)
        return got[0] if got else None

    def _own_dict(self, p: own_photos.OwnPhoto, subject: str, style: str) -> dict[str, Any] | None:
        if self.photos is None:
            return None
        ph = Photo(subject=subject, file=p.key, url=p.path.as_uri(), author=p.credit or own_photos.NO_CREDIT,
                   license="")
        uri = self.photos.duotone_uri(ph, style=style)
        return {"uri": uri, "credit": f"Foto: {ph.author}", "subject": subject, "file": p.key} if uri else None

    def missing_people(self, names: list[str], clubs: dict[str, dict[str, Any]], limit: int = 2) -> list[str]:
        """Protagonistas (personas) de la pieza sin foto libre ni guardada: se le pide la foto al editor."""
        out: list[str] = []
        if self.photos is None:
            return out
        known_clubs = set(self.club_colors) | set(self.aliases.values()) | {fold(v) for v in self.aliases.values()}
        for name in dict.fromkeys(str(x).strip() for x in names if x):
            f = fold(name)
            if len(f.split()) < 2 or ORG_WORDS.search(f) or f in self.club_colors or name in known_clubs \
                    or (clubs.get(name) or {}).get("qid") or f in {fold(c) for c in self.aliases.values()}:
                continue
            if own_photos.has_folder(self.own_roots, own_photos.slug(name)):
                continue
            if self.photos.find(name) is None:
                out.append(name)
            if len(out) >= limit:
                break
        return out

    def slide_photos(self, data: dict[str, Any], teams: list[str], clubs: dict[str, dict[str, Any]],
                     used: dict[str, str] | None = None, today: str = "") -> dict[str, dict[str, Any]]:
        """Foto de cada protagonista en SU slide (slide 2 = primer dato). Sin una foto segura de esa persona, el
        slide queda sin foto de persona (escudo + ilustración): nunca la cara de otro."""
        out: dict[str, dict[str, Any]] = {}
        team_qid = ""
        for club in clubs.values():
            team_qid = str(club.get("qid") or "")
            if team_qid:
                break
        for i, name in enumerate(data.get("protagonistas") or [], start=2):
            if not name:
                continue
            mine = self.own_person(str(name), used or {})
            own = self._own_dict(mine, str(name), self.cover_style) if mine else None
            if own:
                out[str(i)] = own
                if used is not None:
                    used[own["file"]] = today
                log.info("foto propia de %s para el slide %s", name, i)
                continue
            photo = self.photos.find(str(name), team_qid) if self.photos is not None else None
            uri = self.photos.duotone_uri(photo, style=self.cover_style) if (photo and self.photos) else None
            if photo and uri:
                out[str(i)] = {"uri": uri, "credit": photo.credit + " · editada", "subject": str(name)}
                log.info("foto de %s para el slide %s: %s", name, i, photo.credit)
            else:
                out[str(i)] = {"uri": "", "credit": "", "subject": str(name)}
                log.info("sin foto segura de %s: slide %s con escudo e ilustración", name, i)
        return out

    def subjects(self, pillar: str, data: dict[str, Any]) -> tuple[list[str], list[str]]:
        people: list[str] = []
        teams: list[str] = []
        if pillar == "NOTICIA":
            ents = [str(e) for e in data.get("entidades", []) or []]
            people, teams = ents, ents
        elif pillar == "HISTORIA_DATO":
            people = [str(data["foto"])] if data.get("foto") else []
            teams = [str(t) for t in (data.get("equipos") or []) if t]   # historias con dos clubes: «equipos: [A, B]»
            if data.get("equipo") and fold(str(data["equipo"])) not in {fold(t) for t in teams}:
                teams.insert(0, str(data["equipo"]))
            ent = str(data.get("entity") or "")
            if not teams and ent.startswith(("club-", "seleccion-")):
                teams = [re.sub(r"\s+\d{4}$", "", ent.split("-", 1)[1].replace("-", " ")).title()]
        elif pillar in ("POST_PARTIDO", "PREVIA"):
            teams = [str((data.get(side) or {}).get("name") or "") for side in ("home", "away")]
            teams = [t for t in teams if t]
        elif pillar == "LEGIONARIOS":
            pl = sorted(data.get("players", []) or [], key=lambda r: -int(r.get("goals") or 0))
            people = [str(r.get("player", "")) for r in pl if r.get("player")]
        mapped = [self.aliases[fold(t)] for t in [*people, *teams] if fold(t) in self.aliases]
        teams = list(dict.fromkeys(mapped + [t for t in teams if fold(t) not in self.aliases]))
        return people[:4], teams[:4]

    @staticmethod
    def own_crest(name: str) -> str | None:
        """Escudo cargado a mano en assets/escudos/<club-slug>.png (o .svg / .webp): tiene prioridad."""
        slug = fold(name).replace(" ", "-")
        for ext in ("png", "svg", "webp"):
            f = CREST_DIR / f"{slug}.{ext}"
            if f.is_file():
                mime = {"png": "image/png", "svg": "image/svg+xml", "webp": "image/webp"}[ext]
                return f"data:{mime};base64," + base64.b64encode(f.read_bytes()).decode()
        return None

    def team_crest(self, name: str) -> str | None:
        """Escudo de un club por nombre: cargado a mano > TheSportsDB > Wikimedia (P154)."""
        if not name:
            return None
        team = self.aliases.get(fold(name), name)
        own = self.own_crest(team)
        if own:
            return own
        if self.crests is not None:
            badge = self.crests.find(team)
            if badge:
                return badge
        if self.photos is not None:
            logo = self.photos.find_club(team).get("logo")
            if logo:
                return self.photos.logo_uri(logo)
        return None

    def fill_logos(self, value: Any) -> Any:
        """Completa el escudo de cada equipo ({"name", "logo"}) en partidos, agenda y resultados. El escudo cargado a
        mano en assets/escudos/ siempre gana; si la API no trajo logo, se busca en las otras fuentes."""
        if isinstance(value, list):
            return [self.fill_logos(v) for v in value]
        if not isinstance(value, dict):
            return value
        out = {k: self.fill_logos(v) for k, v in value.items()}
        if "name" in out and "logo" in out and isinstance(out.get("name"), str):
            own = self.own_crest(self.aliases.get(fold(out["name"]), out["name"]))
            if own:
                out["logo"] = own
            elif not out.get("logo"):
                out["logo"] = self.team_crest(out["name"])
        return out

    def match_photo(self, teams: list[str], used: dict[str, str] | None = None,
                    today: str = "") -> dict[str, Any] | None:
        """Foto del partido para la portada de previa/resultado: 1) cargada a mano o por Telegram en <equipo>/ (rota entre
        las que hay, con su crédito); 2) foto libre de Commons que nombre a los dos equipos (el partido en sí)."""
        if self.photos is not None:
            tiers = [[own_photos.slug(self.aliases.get(fold(t), t))] for t in teams]
            for p in own_photos.choose(self.own_roots, tiers, used or {}, 1):
                got = self._own_dict(p, teams[0] if teams else p.folder, self.cover_style)
                if got:
                    if used is not None:
                        used[p.key] = today
                    return {**got, "source": "propia"}
        if self.photos is not None and len(teams) == 2:
            for ph in self.photos.search_backgrounds(f"{teams[0]} {teams[1]}"):
                if is_relevant(ph, [teams[0]]) and is_relevant(ph, [teams[1]]):
                    uri = self.photos.duotone_uri(ph, style=self.cover_style)
                    if uri:
                        return {"uri": uri, "credit": ph.credit + " · editada", "subject": f"{teams[0]} {teams[1]}",
                                "source": "partido"}
        return None

    def alerta_hero(self, name: str, used: dict[str, str], today: str) -> dict[str, Any]:
        """Protagonista de la «Alerta de mercado»: foto que mandó el editor (recortada del fondo si se puede), si no
        la foto libre exacta de esa persona; sin ninguna, {} y la plantilla dibuja la silueta conceptual."""
        if not name:
            return {}
        mine = self.own_person(name, used)
        if mine is not None:
            from .cutout import cutout
            credit = f"Foto: {mine.credit or own_photos.NO_CREDIT}"
            try:
                png = cutout(mine.path.read_bytes())
            except OSError:
                png = None
            used[mine.key] = today
            if png:
                import base64
                return {"kind": "recorte", "uri": "data:image/png;base64," + base64.b64encode(png).decode(),
                        "credit": credit + " · recortada", "name": name}
            framed = self._own_dict(mine, name, self.cover_style)
            if framed:
                return {"kind": "marco", "uri": framed["uri"], "credit": framed["credit"], "name": name}
        if self.photos is not None:
            photo = self.photos.find(name)
            uri = self.photos.duotone_uri(photo, style=self.cover_style) if photo else None
            if photo and uri:
                return {"kind": "marco", "uri": uri, "credit": photo.credit + " · editada", "name": name}
        return {}

    def captura_assets(self, data: dict[str, Any]) -> dict[str, Any]:
        """Fotos recortadas de la captura del editor: la general de la nota y las de cada persona identificada
        (recortes en <carpeta>/personas/<nombre>.jpg, con el medio como crédito). Claves de personas = slug."""
        out: dict[str, Any] = {"general": None, "personas": {}}
        folder = str(data.get("carpeta_fotos") or "")
        for d in self.own_dirs(folder):
            cover = d / "captura.jpg"
            if cover.exists() and out["general"] is None:
                out["general"] = self._own_dict(own_photos.OwnPhoto(cover, d.name), "foto de la nota", self.cover_style)
            for img in sorted((d / "personas").glob("*.jpg")) if (d / "personas").is_dir() else []:
                got = self._own_dict(own_photos.OwnPhoto(img, f"{d.name}/personas"), img.stem, self.cover_style)
                if got:
                    out["personas"][img.stem] = got
        return out

    def resolve(self, pillar: str, data: dict[str, Any], used: dict[str, str] | None = None,
                today: str = "") -> dict[str, Any]:
        extra: dict[str, Any] = {"tema_visual": visual_theme(pillar, data)}
        people, teams = self.subjects(pillar, data)
        used = used if used is not None else {}
        has_photo = bool((data.get("photo") or {}).get("uri"))   # ya viene cargada: no se pisa
        own_folder = bool(self.own_dirs(str(data.get("carpeta_fotos") or "")))
        if own_folder:
            people = []   # el editor eligió sus fotos (assets/fotos/<carpeta>/): van en todos los slides
        if pillar in ("POST_PARTIDO", "PREVIA") and not has_photo and not own_folder:
            got = self.match_photo(teams, used, today)
            src = got.pop("source", "partido") if got else ""
            if got and src not in self.avoid:
                extra["photo"] = got
                extra["visual_source"] = src
                log.info("foto del partido para la portada: %s", got["subject"])
        if self.photos is not None and not has_photo and "photo" not in extra and not own_folder:
            # foto propia/guardada del protagonista (carpeta con su nombre exacto): gana sobre cualquier foto libre
            for name in [*(data.get("protagonistas") or [])[:1], *people]:
                mine = self.own_person(str(name), used) if name else None
                own_cover = self._own_dict(mine, str(name), self.cover_style) if mine else None
                if mine and own_cover:
                    extra["photo"] = own_cover
                    extra["portrait"] = own_cover
                    extra["visual_source"] = "propia"
                    used[mine.key] = today
                    log.info("foto propia de %s para la portada", name)
                    break
        if self.photos is not None and not has_photo and "photo" not in extra and "persona" not in self.avoid:
            for name in people:
                photo = self.photos.find(name)
                if photo is None:
                    continue
                uri = self.photos.duotone_uri(photo, style=self.cover_style)
                if uri:
                    extra["photo"] = {"uri": uri, "credit": photo.credit + " · editada", "subject": photo.subject}
                    extra["portrait"] = extra["photo"]   # retrato en círculo en los slides interiores
                    extra["visual_source"] = "persona"
                    log.info("foto libre para %s: %s", name, photo.credit)
                    break
        clubs: dict[str, dict[str, Any]] = {}
        if self.photos is not None:
            for name in teams:
                if "photo" in extra and fold(name) == fold(extra["photo"]["subject"]):
                    continue
                clubs[name] = self.photos.find_club(name)
        if not data.get("crest_logo"):
            # hasta dos escudos (historias con dos clubes): propio > fuente de escudos > Wikimedia; el que falte se
            # omite y la plantilla usa el que haya (o la ilustración), nunca un hueco vacío.
            crest_list: list[dict[str, str]] = []
            for name in teams:
                if len(crest_list) >= 2:
                    break
                uri = self.own_crest(name)
                if not uri and self.crests is not None:
                    uri = self.crests.find(name)
                if not uri and self.photos is not None:
                    club = clubs.get(name) or self.photos.find_club(name)
                    logo = club.get("logo")
                    uri = self.photos.logo_uri(logo) if logo else None
                if uri:
                    crest_list.append({"uri": uri, "name": name})
                    log.info("escudo para %s", name)
            if crest_list:
                extra["crest_logo"] = crest_list[0]["uri"]
                extra["crest_team"] = crest_list[0]["name"]
                extra["crest_logos"] = crest_list
        if self.photos is not None and "photo" not in extra and not has_photo and not own_folder:
            tiers = [[own_photos.slug(self.aliases.get(fold(t), t))] for t in teams]
            for club_ph in own_photos.choose(self.own_roots, tiers, used, 1):
                club_own = self._own_dict(club_ph, club_ph.folder, self.cover_style)
                if club_own:
                    extra["photo"] = club_own
                    extra["visual_source"] = "propia"
                    used[club_ph.key] = today
                    log.info("foto propia del club para la portada: %s", club_ph.key)
        if (self.photos is not None and "photo" not in extra and not has_photo and not own_folder
                and "club" not in self.avoid):
            for name, club in clubs.items():
                image = club.get("image")
                chosen = self.covers.get(fold(self.aliases.get(fold(name), name)))
                if chosen:
                    image = self.photos.commons_file(name, chosen) or image
                if image and NON_SOCCER.search(f" {fold(image.file)} {image.tags} "):
                    log.info("foto del club %s descartada (no es de fútbol): %s", name, image.file)
                    image = None
                uri = self.photos.duotone_uri(image, style=self.cover_style) if image else None
                if image and uri:
                    extra["photo"] = {"uri": uri, "credit": image.credit + " · editada", "subject": name}
                    extra["visual_source"] = "club"
                    log.info("foto libre del club/estadio de %s: %s", name, image.credit)
                    break
        if data.get("protagonistas"):
            extra["slide_photos"] = self.slide_photos(data, teams, clubs, used, today)
        if has_photo:
            extra["visual_source"] = str(data.get("visual_source") or "propia")
        if data.get("alerta"):
            extra["alerta_hero"] = self.alerta_hero(str((data["alerta"] or {}).get("protagonista") or ""), used, today)
        captura = data.get("origen") == "captura"
        if captura:
            extra["captura"] = self.captura_assets(data)
        if pillar in ("NOTICIA", "HISTORIA_DATO", "LEGIONARIOS") and (not own_folder or captura):
            shown = {fold(str((extra.get("photo") or {}).get("subject") or ""))}
            shown |= {k for k in (extra.get("captura") or {}).get("personas", {})}
            shown |= {fold(str(sp.get("subject") or "")) for sp in (extra.get("slide_photos") or {}).values()
                      if sp.get("uri")}
            cands = [str(x) for x in [*(data.get("protagonistas") or []), *people]
                     if x and fold(str(x)) not in shown and own_photos.slug(str(x)) not in shown]
            faltan = self.missing_people(cands, clubs)
            if faltan:
                extra["sin_foto"] = faltan
        extra.setdefault("visual_source", "bosquejo")
        if extra["visual_source"] == "bosquejo" and not data.get("colores_club"):
            for name in teams:   # colores del club para la silueta "Ilustración conceptual"
                cols = self.club_colors.get(fold(self.aliases.get(fold(name), name)))
                if cols:
                    extra["colores_club"] = cols
                    break
        if set(extra) == {"tema_visual", "visual_source"}:
            log.info("sin foto ni escudo libres para %s: ilustración propia '%s'", pillar, extra["tema_visual"])
        return extra
