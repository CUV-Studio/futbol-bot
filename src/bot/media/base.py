"""Interfaz MediaHost: cualquier proveedor que devuelva una URL pública HTTPS de un JPEG."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol


class MediaError(RuntimeError):
    pass


class MediaHost(Protocol):
    def upload(self, path: Path, public_id: str) -> str: ...
    def verify(self, url: str) -> None: ...
    def cleanup(self, older_than: datetime) -> int: ...


def safe_public_id(dedupe_key: str, index: int, folder: str) -> str:
    clean = "".join(c if c.isalnum() or c in "-_" else "-" for c in dedupe_key)
    return f"{folder}/{clean}/{index}"
