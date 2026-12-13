"""Cliente mínimo de la Graph API con reintentos de errores transitorios y lectura de uso."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from .errors import ErrorKind, MetaError

log = logging.getLogger(__name__)


class GraphClient:
    def __init__(
        self,
        token: str,
        version: str = "v24.0",
        host: str = "https://graph.facebook.com",
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        backoff: tuple[float, ...] = (1, 4, 10),
    ) -> None:
        self.token = token
        self.base = f"{host.rstrip('/')}/{version}"
        self.client = client or httpx.Client(timeout=60)
        self.sleep = sleep
        self.backoff = backoff
        self.max_usage_pct = 0.0

    def _track_usage(self, headers: httpx.Headers) -> None:
        for h in ("x-app-usage", "x-business-use-case-usage"):
            raw = headers.get(h)
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            vals: list[float] = []
            if h == "x-app-usage" and isinstance(data, dict):
                vals = [float(v) for v in data.values() if isinstance(v, int | float)]
            elif isinstance(data, dict):
                for entries in data.values():
                    for e in entries if isinstance(entries, list) else []:
                        vals += [float(v) for k, v in e.items() if isinstance(v, int | float) and k != "estimated_time_to_regain_access"]
            if vals:
                self.max_usage_pct = max(self.max_usage_pct, max(vals))

    def request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        token: str | None = None,
        context: str = "",
    ) -> dict[str, Any]:
        url = f"{self.base}/{path.lstrip('/')}"
        attempts = [0.0, *self.backoff]
        last: MetaError | None = None
        for delay in attempts:
            if delay:
                self.sleep(delay)
            payload = dict(data or {})
            q = dict(params or {})
            if method.upper() == "GET":
                q["access_token"] = token or self.token
            else:
                payload["access_token"] = token or self.token
            try:
                resp = self.client.request(method, url, params=q, data=payload or None)
            except httpx.TransportError as exc:
                last = MetaError(599, {"error": {"message": type(exc).__name__, "is_transient": True}}, context)
                continue
            self._track_usage(resp.headers)
            try:
                body = resp.json()
            except ValueError:
                body = {"error": {"message": resp.text[:300]}}
            if resp.status_code < 400 and not (isinstance(body, dict) and "error" in body):
                return body if isinstance(body, dict) else {"data": body}
            last = MetaError(resp.status_code, body if isinstance(body, dict) else None, context)
            log.warning("error Meta: %s", last)
            if last.kind != ErrorKind.TRANSIENT:
                raise last
        assert last is not None
        raise last

    def get(self, path: str, params: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        return self.request("GET", path, params=params, **kw)

    def post(self, path: str, data: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
        return self.request("POST", path, data=data, **kw)
