"""Publicación en la Página de Facebook (Page/photos + feed con attached_media)."""

from __future__ import annotations

import json
import logging

from .graph import GraphClient

log = logging.getLogger(__name__)


class FacebookPublisher:
    def __init__(self, graph: GraphClient, page_id: str) -> None:
        self.g = graph
        self.page_id = page_id
        self._page_token: str | None = None

    def page_token(self) -> str:
        if self._page_token is None:
            data = self.g.get(self.page_id, {"fields": "access_token"}, context="fb.page_token")
            self._page_token = str(data["access_token"])
        return self._page_token

    def publish_story(self, image_url: str) -> str:
        """Historia de la Página: foto sin publicar + /photo_stories (Page Stories API)."""
        tok = self.page_token()
        d = self.g.post(f"{self.page_id}/photos", {"url": image_url, "published": "false"}, token=tok,
                        context="fb.story_photo")
        data = self.g.post(f"{self.page_id}/photo_stories", {"photo_id": str(d["id"])}, token=tok,
                           context="fb.photo_story")
        return str(data.get("post_id") or data.get("id") or "")

    def publish(self, media_urls: list[str], message: str) -> str:
        tok = self.page_token()
        if len(media_urls) == 1:
            data = self.g.post(
                f"{self.page_id}/photos", {"url": media_urls[0], "message": message}, token=tok, context="fb.photo"
            )
            return str(data.get("post_id") or data["id"])
        ids = []
        for url in media_urls:
            d = self.g.post(
                f"{self.page_id}/photos", {"url": url, "published": "false"}, token=tok, context="fb.photo_unpublished"
            )
            ids.append(str(d["id"]))
        attached = json.dumps([{"media_fbid": i} for i in ids])
        data = self.g.post(
            f"{self.page_id}/feed", {"message": message, "attached_media": attached}, token=tok, context="fb.feed"
        )
        return str(data["id"])

    def find_recent(self, message: str, limit: int = 30) -> str | None:
        """Post reciente de la Página con el mismo texto (para no repetir uno que salió aunque Meta respondió error)."""
        head = " ".join(message.split())[:300]
        if len(head) < 40:
            return None
        data = self.g.get(f"{self.page_id}/posts", {"fields": "id,message", "limit": str(limit)},
                          token=self.page_token(), context="fb.recent")
        for item in data.get("data", []):
            if " ".join((item.get("message") or "").split())[:300] == head:
                return str(item["id"])
        return None

    def update_message(self, post_id: str, message: str) -> None:
        """Corrige el texto de un post ya publicado en la Página (Instagram no permite editar el caption por API)."""
        self.g.post(post_id, {"message": message}, token=self.page_token(), context="fb.edit")
