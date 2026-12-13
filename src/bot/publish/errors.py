"""Taxonomía de errores de la Graph API de Meta (§7.6). Los códigos son orientativos."""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorKind(StrEnum):
    TOKEN = "token"              # detener publicaciones, alerta CRITICAL
    PERMISSION = "permission"    # pausar destino, alerta CRITICAL
    RATE_LIMIT = "rate_limit"    # no reintentar en este run
    NOT_READY = "not_ready"      # seguir consultando estado
    BAD_MEDIA = "bad_media"      # error de render, descartar
    TRANSIENT = "transient"      # reintento con backoff
    COLLABORATOR = "collaborator"  # reintentar sin collaborators
    UNKNOWN = "unknown"


TOKEN_CODES = {190, 102}
RATE_CODES = {4, 17, 32, 613} | set(range(80001, 80015))
NOT_READY_CODES = {9007}
NOT_READY_SUBCODES = {2207027}
BAD_MEDIA_CODES = {36003}
BAD_MEDIA_SUBCODES = {2207004, 2207009, 2207005, 2207026}
TRANSIENT_CODES = {1, 2}


class MetaError(RuntimeError):
    def __init__(self, status: int, body: dict[str, Any] | None, context: str = "") -> None:
        self.status = status
        self.body = body or {}
        err = self.body.get("error", {}) if isinstance(self.body.get("error"), dict) else {}
        self.code: int | None = err.get("code")
        self.subcode: int | None = err.get("error_subcode")
        self.message: str = str(err.get("message", ""))
        self.user_msg: str = str(err.get("error_user_msg", "") or err.get("error_user_title", ""))
        self.is_transient: bool = bool(err.get("is_transient", False))
        self.context = context
        self.kind = classify(status, self.code, self.subcode, self.message + " " + self.user_msg, self.is_transient)
        super().__init__(
            f"[{context}] HTTP {status} code={self.code} subcode={self.subcode} kind={self.kind}: {self.message[:300]}"
        )


def classify(status: int, code: int | None, subcode: int | None, message: str, is_transient: bool) -> ErrorKind:
    text = message.lower()
    if "collaborat" in text or "colaborador" in text:
        return ErrorKind.COLLABORATOR
    if code in TOKEN_CODES:
        return ErrorKind.TOKEN
    if code == 10 or (code is not None and 200 <= code <= 299):
        return ErrorKind.PERMISSION
    if code in RATE_CODES:
        return ErrorKind.RATE_LIMIT
    if code in NOT_READY_CODES or subcode in NOT_READY_SUBCODES:
        return ErrorKind.NOT_READY
    if code in BAD_MEDIA_CODES or subcode in BAD_MEDIA_SUBCODES:
        return ErrorKind.BAD_MEDIA
    if is_transient or code in TRANSIENT_CODES or status >= 500:
        return ErrorKind.TRANSIENT
    return ErrorKind.UNKNOWN
