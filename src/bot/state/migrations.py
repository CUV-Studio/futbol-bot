"""Migraciones del esquema de state.json. Añadí una función por versión nueva."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .models import SCHEMA_VERSION

Migration = Callable[[dict[str, Any]], dict[str, Any]]

# MIGRATIONS[n] convierte un documento de la versión n a la n+1.
MIGRATIONS: dict[int, Migration] = {}


def migrate(doc: dict[str, Any]) -> dict[str, Any]:
    version = int(doc.get("schema_version", 1))
    while version < SCHEMA_VERSION:
        doc = MIGRATIONS[version](doc)
        version += 1
        doc["schema_version"] = version
    if version > SCHEMA_VERSION:
        raise ValueError(f"state.json tiene schema_version {version}, más nueva que el código ({SCHEMA_VERSION})")
    return doc
