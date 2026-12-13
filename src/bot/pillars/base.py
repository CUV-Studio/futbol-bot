"""Candidato editorial común a todos los pilares."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from ..state.models import Pillar


class Candidate(BaseModel):
    dedupe_key: str
    pillar: Pillar
    priority_score: int
    expires_at: datetime
    title: str
    high: bool = False
    topic_key: str | None = None
    entity: str | None = None
    template: str
    data: dict[str, Any] = Field(default_factory=dict)     # datos estructurados (fuente de verdad)
    n_slides: int = 1                                       # slides que debe escribir el redactor
    meta: dict[str, Any] = Field(default_factory=dict)     # p. ej. fixture_id, ids agrupados
