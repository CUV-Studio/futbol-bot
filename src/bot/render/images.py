"""Escudos/logos: descarga única con cache en disco y escudo genérico si falla. Todo como data URI."""

from __future__ import annotations

import base64
import hashlib
import logging
import mimetypes
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)


class LogoCache:
    def __init__(self, cache_dir: Path, generic: Path, client: httpx.Client | None = None, offline: bool = False) -> None:
        self.dir = cache_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.generic_uri = self._file_uri(generic)
        self.client = client or httpx.Client(timeout=10, follow_redirects=True)
        self.offline = offline
        self._mem: dict[str, str] = {}

    @staticmethod
    def _file_uri(path: Path) -> str:
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        if path.suffix == ".svg":
            mime = "image/svg+xml"
        return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"

    def get(self, url: str | None) -> str:
        if not url:
            return self.generic_uri
        if url.startswith("data:"):
            return url
        if url in self._mem:
            return self._mem[url]
        ext = Path(url.split("?")[0]).suffix or ".png"
        path = self.dir / (hashlib.sha1(url.encode()).hexdigest()[:16] + ext)
        if not path.exists() and not self.offline:
            try:
                r = self.client.get(url)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and r.content:
                    path.write_bytes(r.content)
            except httpx.HTTPError as exc:
                log.warning("no se pudo bajar el logo (%s)", type(exc).__name__)
        uri = self._file_uri(path) if path.exists() else self.generic_uri
        self._mem[url] = uri
        return uri

    def embed(self, value: Any) -> Any:
        """Reemplaza recursivamente todo campo `logo`/`*_logo` por un data URI."""
        if isinstance(value, dict):
            return {
                k: (self.get(v) if (k == "logo" or k.endswith("_logo")) and (v is None or isinstance(v, str))
                    else self.embed(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.embed(v) for v in value]
        return value
