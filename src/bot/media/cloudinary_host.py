"""Subida firmada a Cloudinary vía REST (sin SDK). public_id idempotente: re-subir sobrescribe."""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..clock import parse_iso
from .base import MediaError

log = logging.getLogger(__name__)


def parse_cloudinary_url(url: str) -> tuple[str, str, str]:
    """cloudinary://API_KEY:API_SECRET@CLOUD_NAME -> (cloud, key, secret)."""
    u = urlparse(url)
    if u.scheme != "cloudinary" or not u.hostname or not u.username or not u.password:
        raise MediaError("CLOUDINARY_URL debe tener la forma cloudinary://API_KEY:API_SECRET@CLOUD_NAME")
    return u.hostname, u.username, u.password


def sign(params: dict[str, str], secret: str) -> str:
    to_sign = "&".join(f"{k}={v}" for k, v in sorted(params.items()) if v != "")
    return hashlib.sha1((to_sign + secret).encode()).hexdigest()


class CloudinaryHost:
    def __init__(self, cloudinary_url: str, folder: str = "football-bot", client: httpx.Client | None = None) -> None:
        self.cloud, self.key, self.secret = parse_cloudinary_url(cloudinary_url)
        self.folder = folder
        self.client = client or httpx.Client(timeout=60)

    def upload(self, path: Path, public_id: str) -> str:
        params = {
            "public_id": public_id,
            "overwrite": "true",
            "invalidate": "true",
            "format": "jpg",
            "timestamp": str(int(time.time())),
        }
        params["signature"] = sign(params, self.secret)
        params["api_key"] = self.key
        with path.open("rb") as fh:
            r = self.client.post(
                f"https://api.cloudinary.com/v1_1/{self.cloud}/image/upload",
                data=params,
                files={"file": (path.name, fh, "image/jpeg")},
            )
        if r.status_code != 200:
            raise MediaError(f"Cloudinary upload HTTP {r.status_code}: {r.text[:200]}")
        url = r.json().get("secure_url")
        if not url:
            raise MediaError("Cloudinary no devolvió secure_url")
        return str(url)

    def verify(self, url: str) -> None:
        r = self.client.head(url, follow_redirects=True)
        ctype = r.headers.get("content-type", "")
        if r.status_code != 200 or "image/jpeg" not in ctype:
            raise MediaError(f"URL de medio inválida ({r.status_code}, {ctype}): {url}")

    def cleanup(self, older_than: datetime) -> int:
        """Borra los assets de la carpeta del bot creados antes de `older_than`."""
        deleted = 0
        cursor: str | None = None
        auth = (self.key, self.secret)
        base = f"https://api.cloudinary.com/v1_1/{self.cloud}/resources/image/upload"
        while True:
            params = {"prefix": self.folder + "/", "max_results": "500"}
            if cursor:
                params["next_cursor"] = cursor
            r = self.client.get(base, params=params, auth=auth)
            if r.status_code != 200:
                raise MediaError(f"Cloudinary list HTTP {r.status_code}")
            body = r.json()
            old = [
                res["public_id"]
                for res in body.get("resources", [])
                if (ts := parse_iso(res.get("created_at"))) is not None and ts < older_than
            ]
            for i in range(0, len(old), 100):
                chunk = old[i : i + 100]
                d = self.client.request(
                    "DELETE", base, params=[("public_ids[]", pid) for pid in chunk], auth=auth
                )
                if d.status_code == 200:
                    deleted += len(chunk)
            cursor = body.get("next_cursor")
            if not cursor:
                break
        log.info("Cloudinary: %s assets borrados", deleted)
        return deleted


class LocalMediaHost:
    """Para DRY_RUN y tests: no sube nada, devuelve file:// URLs."""

    def upload(self, path: Path, public_id: str) -> str:
        return path.resolve().as_uri()

    def verify(self, url: str) -> None:
        return None

    def cleanup(self, older_than: datetime) -> int:
        return 0
