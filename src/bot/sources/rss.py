"""Lectura de feeds RSS con ETag/If-Modified-Since, tolerancia a fallos y URL canónica."""

from __future__ import annotations

import calendar
import hashlib
import html as html_lib
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import feedparser
import httpx

from ..clock import iso, parse_iso
from ..state.models import FeedState

log = logging.getLogger(__name__)
TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class NewsItem:
    feed: str
    title: str
    link: str
    canonical: str
    summary: str
    published: datetime | None
    trusted: bool
    weight: float

    @property
    def url_hash(self) -> str:
        return hashlib.sha1(self.canonical.encode()).hexdigest()

    @property
    def title_hash(self) -> str:
        return hashlib.sha1(normalize_title(self.title).encode()).hexdigest()


def canonical_url(url: str) -> str:
    u = urlparse(url.strip())
    q = [(k, v) for k, v in parse_qsl(u.query) if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref"))]
    return urlunparse((u.scheme.lower(), u.netloc.lower(), u.path.rstrip("/"), "", urlencode(q), ""))


def normalize_title(title: str) -> str:
    t = unicodedata.normalize("NFKD", title.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t).split())


def _published(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        st = entry.get(key)
        if st:
            return datetime.fromtimestamp(calendar.timegm(st), tz=UTC)
    return None


class RSSReader:
    def __init__(self, feeds: list[dict[str, Any]], cfg: dict[str, Any], client: httpx.Client | None = None) -> None:
        self.feeds = feeds
        self.last_image = ""
        self.cfg = cfg
        self.client = client or httpx.Client(
            timeout=float(cfg.get("feed_timeout_seconds", 10)),
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; football-news-bot/1.0)"},
        )

    def label(self, feed: str) -> str:
        """Nombre legible del medio para citar la fuente (feeds.yaml: label)."""
        for f in self.feeds:
            if f.get("name") == feed:
                return str(f.get("label") or feed)
        return feed

    def fetch_article(self, url: str, max_chars: int = 2500) -> str:
        """Texto del artículo original (descripción + primeros párrafos) para escribir solo con hechos de la fuente.
        Deja en `last_image` la imagen principal (og:image) de esa página, por si se usa con crédito."""
        self.last_image = ""
        try:
            r = self.client.get(url)
        except httpx.HTTPError as exc:
            log.info("no se pudo leer el artículo: %s", type(exc).__name__)
            return ""
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return ""
        self.last_image = extract_og_image(r.text, str(r.url))
        return extract_article_text(r.text, max_chars)

    def fetch_all(self, feed_states: dict[str, FeedState], now: datetime) -> tuple[list[NewsItem], list[str]]:
        """Devuelve (items, feeds_recién_degradados)."""
        items: list[NewsItem] = []
        newly_degraded: list[str] = []
        degraded_after = int(self.cfg.get("feed_degraded_after", 5))
        retry = timedelta(minutes=int(self.cfg.get("degraded_retry_minutes", 60)))
        for f in self.feeds:
            name = f["name"]
            st = feed_states.setdefault(name, FeedState())
            last = parse_iso(st.last_try_at)
            if st.status == "degraded" and last is not None and now - last < retry:
                continue
            st.last_try_at = iso(now)
            headers = {}
            if st.etag:
                headers["If-None-Match"] = st.etag
            if st.modified:
                headers["If-Modified-Since"] = st.modified
            try:
                r = self.client.get(f["url"], headers=headers)
                if r.status_code == 304:
                    st.fail_count, st.status = 0, "ok"
                    continue
                r.raise_for_status()
                parsed = feedparser.parse(r.content)
                if parsed.bozo and not parsed.entries:
                    raise ValueError("feed ilegible")
            except (httpx.HTTPError, ValueError) as exc:
                st.fail_count += 1
                log.warning("feed %s falló (%s): %s", name, st.fail_count, type(exc).__name__)
                if st.fail_count >= degraded_after and st.status != "degraded":
                    st.status = "degraded"
                    newly_degraded.append(name)
                continue
            st.fail_count = 0
            if st.status == "degraded":
                st.status, st.alerted = "ok", False
            st.etag = r.headers.get("etag")
            st.modified = r.headers.get("last-modified")
            # feeds generales: link_contains deja solo las notas de deportes (no gasta cupo de IA en el resto)
            must = [str(x).lower() for x in f.get("link_contains") or []]
            for e in parsed.entries[:30]:
                link = e.get("link") or ""
                title = (e.get("title") or "").strip()
                if not link or not title:
                    continue
                if must and not any(m in link.lower() for m in must):
                    continue
                summary = TAG_RE.sub(" ", e.get("summary") or e.get("description") or "")
                items.append(NewsItem(
                    feed=name, title=title, link=link, canonical=canonical_url(link),
                    summary=" ".join(summary.split())[:1500], published=_published(e),
                    trusted=bool(f.get("trusted", False)), weight=float(f.get("weight", 1.0)),
                ))
        return items, newly_degraded


_SCRIPT_RE = re.compile(r"<(script|style|noscript|aside|nav|footer|figure)\b.*?</\1>", re.S | re.I)
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
_META_RE = re.compile(
    r"<meta[^>]+(?:property|name)=[\"'](?:og:description|description)[\"'][^>]+content=[\"']([^\"']+)", re.I)


_OG_IMG_RES = [re.compile(rf"<meta[^>]+(?:property|name)=[\"']{k}[\"'][^>]*?content=[\"']([^\"']+)", re.I)
               for k in ("og:image:secure_url", "og:image", "twitter:image")]
_OG_IMG_REV = re.compile(r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+(?:property|name)=[\"'](?:og:image|twitter:image)[\"']",
                         re.I)


def extract_og_image(page: str, base_url: str = "") -> str:
    """Imagen principal del artículo (og:image / twitter:image) como URL absoluta http(s); "" si no hay o es un logo."""
    from urllib.parse import urljoin

    for rx in (*_OG_IMG_RES, _OG_IMG_REV):
        if m := rx.search(page):
            url = urljoin(base_url, html_lib.unescape(m.group(1)).strip())
            if urlparse(url).scheme in ("http", "https") and "logo" not in url.lower().rsplit("/", 1)[-1]:
                return url
    return ""


def extract_article_text(page: str, max_chars: int = 2500) -> str:
    page = _SCRIPT_RE.sub(" ", page)
    parts: list[str] = []
    if m := _META_RE.search(page):
        parts.append(html_lib.unescape(m.group(1)).strip())
    for raw in _P_RE.findall(page):
        txt = " ".join(html_lib.unescape(TAG_RE.sub(" ", raw)).split())
        # descarta pies de foto, firmas y textos de suscripción cortos
        if len(txt) < 60 or txt in parts:
            continue
        parts.append(txt)
        if sum(len(x) for x in parts) >= max_chars:
            break
    return "\n".join(parts)[:max_chars]
