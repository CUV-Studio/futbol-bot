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
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
UA = "football-news-bot/1.0 (open-source; contacto en el repositorio)"
FOOTBALL_OCCUPATIONS = {"Q937857", "Q628099"}   # futbolista, entrenador de fútbol
HUMAN = "Q5"
LICENSE_OK = re.compile(r"^(cc0|public domain|pd\b|dominio público|cc[ -]by(-sa)?([ -]\d(\.\d)?)?)", re.I)
TAG_RE = re.compile(r"<[^>]+>")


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

    @property
    def credit(self) -> str:
        return f"Foto: {self.author} / {self.license} · Wikimedia Commons"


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
        r = self.client.get(url, params={**params, "format": "json"})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    # ---- búsqueda ---------------------------------------------------------------------
    def find(self, name: str) -> Photo | None:
        """Foto libre de un futbolista o entrenador por nombre (con caché, también de los 'no encontrado')."""
        key = fold(name)
        if len(key) < 4 or len(key.split()) < 2 and len(key) < 6:
            return None
        if key in self.index:
            hit = self.index[key]
            return Photo(**hit) if hit else None
        if self.offline:
            return None
        photo: Photo | None = None
        try:
            photo = self._lookup(name)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.info("foto de %s: búsqueda falló (%s)", name, type(exc).__name__)
            return None   # no se cachea el error de red: se reintenta en otro run
        self.index[key] = asdict(photo) if photo else None
        self._save()
        return photo

    def _lookup(self, name: str) -> Photo | None:
        found = self._get(WIKIDATA, {"action": "wbsearchentities", "search": name, "language": "es",
                                     "uselang": "es", "type": "item", "limit": 7}).get("search", [])
        ids = [str(e["id"]) for e in found if e.get("id")]
        if not ids:
            return None
        ents = self._get(WIKIDATA, {"action": "wbgetentities", "ids": "|".join(ids),
                                    "props": "claims|labels|aliases", "languages": "es|en"}).get("entities", {})
        want = set(fold(name).split())
        for qid in ids:
            ent = ents.get(qid) or {}
            claims = ent.get("claims") or {}
            if HUMAN not in _ids(claims, "P31") or not (_ids(claims, "P106") & FOOTBALL_OCCUPATIONS):
                continue
            names = [v.get("value", "") for v in (ent.get("labels") or {}).values()]
            names += [a.get("value", "") for al in (ent.get("aliases") or {}).values() for a in al]
            if not any(want <= set(fold(n).split()) for n in names if n):
                continue
            images = [((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") for c in claims.get("P18", [])]
            for file in [i for i in images if isinstance(i, str)]:
                photo = self._commons(name, file)
                if photo:
                    return photo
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
                author = " ".join(TAG_RE.sub(" ", str((meta.get("Artist") or {}).get("value", ""))).split())
                author = re.sub(r"\s*\(talk\)|\s*\(discusión\)", "", author)
                half = len(author) // 2
                if author[:half].strip() and author[:half].strip() == author[half:].strip():
                    author = author[:half].strip()   # Commons a veces repite el texto
                if not author or author.lower() in ("unknown author", "unknown", "anonymous", "anónimo"):
                    author = "autor desconocido"
                author = author[:60]
                url = str(info.get("thumburl") or info.get("url") or "")
                if not url or not str(info.get("mime", "image/jpeg")).startswith("image/"):
                    return None
                return Photo(subject=subject, file=file, url=url, author=author, license=lic)
        return None

    # ---- imagen procesada -------------------------------------------------------------
    def duotone_uri(self, photo: Photo, width: int = 1080) -> str | None:
        """Baja la foto (con caché en disco) y devuelve un data URI JPEG con el duotono de la marca."""
        from PIL import Image, ImageEnhance, ImageOps

        self.image_dir.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1((photo.url + "|".join(self.colors)).encode()).hexdigest()[:16]
        out = self.image_dir / f"{tag}.jpg"
        if not out.exists():
            if self.offline:
                return None
            try:
                r = self.client.get(photo.url)
            except httpx.HTTPError as exc:
                log.info("no se pudo bajar la foto (%s)", type(exc).__name__)
                return None
            if r.status_code != 200 or not r.content:
                return None
            try:
                img: Image.Image = ImageOps.exif_transpose(Image.open(io.BytesIO(r.content))).convert("L")
            except (OSError, ValueError):
                return None
            img = ImageOps.autocontrast(img, cutoff=1)
            img = ImageEnhance.Contrast(img).enhance(1.15)
            black, mid, white = self.colors
            tone = ImageOps.colorize(img, black=black, mid=mid, white=white)
            if tone.width > width:
                tone = tone.resize((width, int(tone.height * width / tone.width)), Image.Resampling.LANCZOS)
            tone.save(out, "JPEG", quality=86, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


class CrestFinder:
    """Escudo del club por nombre (TheSportsDB searchteams, gratis). Se usa tal cual, sin modificarlo."""

    def __init__(self, index_path: Path, key: str = "123", client: httpx.Client | None = None,
                 offline: bool = False, country: str = "Paraguay", league_ids: list[str] | None = None) -> None:
        self.index_path = index_path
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
        if badge is None:
            log.info("escudo de %s: %s coincidencias, ninguna segura", name, len(matches))
            if not teams:
                return None   # sin datos (p. ej. límite de la API): no se guarda el "no encontrado"
        self.index[key] = badge
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        return badge


class Visuals:
    """Decide la foto y el escudo de cada pieza. Sin resultado, la plantilla usa el fondo propio."""

    def __init__(self, photos: PhotoFinder | None, crests: CrestFinder | None) -> None:
        self.photos = photos
        self.crests = crests

    def subjects(self, pillar: str, data: dict[str, Any]) -> tuple[list[str], list[str]]:
        people: list[str] = []
        teams: list[str] = []
        if pillar == "NOTICIA":
            ents = [str(e) for e in data.get("entidades", []) or []]
            people, teams = ents, ents
        elif pillar == "HISTORIA_DATO":
            people = [str(data["foto"])] if data.get("foto") else []
            teams = [str(data["equipo"])] if data.get("equipo") else []
        elif pillar == "LEGIONARIOS":
            pl = sorted(data.get("players", []) or [], key=lambda r: -int(r.get("goals") or 0))
            people = [str(r.get("player", "")) for r in pl if r.get("player")]
        return people[:4], teams[:4]

    def resolve(self, pillar: str, data: dict[str, Any]) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        people, teams = self.subjects(pillar, data)
        if self.photos is not None:
            for name in people:
                photo = self.photos.find(name)
                if photo is None:
                    continue
                uri = self.photos.duotone_uri(photo)
                if uri:
                    extra["photo"] = {"uri": uri, "credit": photo.credit, "subject": photo.subject}
                    log.info("foto libre para %s: %s", name, photo.credit)
                    break
        if self.crests is not None and not data.get("crest_logo"):
            for name in teams:
                if "photo" in extra and fold(name) == fold(extra["photo"]["subject"]):
                    continue
                badge = self.crests.find(name)
                if badge:
                    extra["crest_logo"] = badge
                    log.info("escudo para %s", name)
                    break
        return extra
