"""Publicación en Instagram (Content Publishing API, Facebook Login for Business)."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

from .errors import ErrorKind, MetaError
from .graph import GraphClient

log = logging.getLogger(__name__)


class ContainerTimeout(RuntimeError):
    pass


class InstagramPublisher:
    def __init__(
        self,
        graph: GraphClient,
        ig_user_id: str,
        sleep: Callable[[float], None] = time.sleep,
        first_wait: float = 3,
        poll: float = 10,
        max_wait: float = 120,
    ) -> None:
        self.g = graph
        self.uid = ig_user_id
        self.sleep = sleep
        self.first_wait = first_wait
        self.poll = poll
        self.max_wait = max_wait

    # ---- contenedores ------------------------------------------------------------
    def create_image(self, image_url: str, caption: str, collaborators: list[str] | None = None) -> str:
        data: dict[str, Any] = {"image_url": image_url, "caption": caption}
        if collaborators:
            data["collaborators"] = json.dumps(collaborators)
        return str(self.g.post(f"{self.uid}/media", data, context="ig.create_image")["id"])

    def create_story(self, image_url: str) -> str:
        """Contenedor de historia (media_type=STORIES). Las historias no llevan caption ni collaborators."""
        data = {"image_url": image_url, "media_type": "STORIES"}
        return str(self.g.post(f"{self.uid}/media", data, context="ig.create_story")["id"])

    def create_carousel_item(self, image_url: str) -> str:
        data = {"image_url": image_url, "is_carousel_item": "true"}
        return str(self.g.post(f"{self.uid}/media", data, context="ig.create_child")["id"])

    def create_carousel(self, children: list[str], caption: str, collaborators: list[str] | None = None) -> str:
        data: dict[str, Any] = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption}
        if collaborators:
            data["collaborators"] = json.dumps(collaborators)
        return str(self.g.post(f"{self.uid}/media", data, context="ig.create_carousel")["id"])

    def create_parent(
        self, media_urls: list[str], children: list[str], caption: str, collaborators: list[str]
    ) -> tuple[str, bool]:
        """Crea el contenedor publicable. Si falla por `collaborators`, reintenta una vez sin él.

        Devuelve (container_id, collab_dropped).
        """
        def _create(collabs: list[str] | None) -> str:
            if len(media_urls) == 1:
                return self.create_image(media_urls[0], caption, collabs)
            return self.create_carousel(children, caption, collabs)

        if not collaborators:
            return _create(None), False
        try:
            return _create(collaborators), False
        except MetaError as exc:
            if exc.kind in (ErrorKind.COLLABORATOR, ErrorKind.UNKNOWN):
                log.warning("creación con collaborators falló (%s); reintento sin collaborators", exc)
                return _create(None), True
            raise

    def status(self, container_id: str) -> str:
        return str(self.g.get(container_id, {"fields": "status_code"}, context="ig.status").get("status_code", ""))

    def wait_ready(self, container_id: str) -> str:
        waited = 0.0
        self.sleep(self.first_wait)
        waited += self.first_wait
        while True:
            st = self.status(container_id)
            if st in ("FINISHED", "PUBLISHED", "ERROR", "EXPIRED"):
                return st
            if waited >= self.max_wait:
                raise ContainerTimeout(f"contenedor {container_id} sigue {st} tras {waited:.0f}s")
            self.sleep(self.poll)
            waited += self.poll

    def publish(self, container_id: str) -> str:
        return str(self.g.post(f"{self.uid}/media_publish", {"creation_id": container_id}, context="ig.publish")["id"])

    def permalink(self, media_id: str) -> str | None:
        try:
            return self.g.get(media_id, {"fields": "permalink"}, context="ig.permalink").get("permalink")
        except MetaError:
            return None

    # ---- consultas -------------------------------------------------------------------
    def publishing_limit(self) -> tuple[int, int]:
        data = self.g.get(
            f"{self.uid}/content_publishing_limit", {"fields": "quota_usage,config"}, context="ig.limit"
        )
        items = data.get("data") or [{}]
        first = items[0]
        usage = int(first.get("quota_usage", 0))
        total = int((first.get("config") or {}).get("quota_total", 50))
        return usage, total

    def find_recent_by_ref(self, ref: str, caption: str = "", limit: int = 10) -> str | None:
        """Post ya publicado de esta pieza: por su caption (los nuevos) o por 'ref XXXX' (los viejos)."""
        data = self.g.get(
            f"{self.uid}/media", {"fields": "id,caption,timestamp", "limit": str(limit)}, context="ig.recent"
        )
        head = " ".join(caption.split())[:300]
        for item in data.get("data", []):
            text = item.get("caption") or ""
            if ref and f"ref {ref}" in text or len(head) >= 40 and " ".join(text.split())[:300] == head:
                return str(item["id"])
        return None

    def collaborator_status(self, media_id: str) -> list[dict[str, Any]]:
        data = self.g.get(f"{media_id}/collaborators", context="ig.collaborators")
        return list(data.get("data", []))
