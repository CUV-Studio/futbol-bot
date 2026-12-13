"""Interfaz StateStore y una implementación en archivos locales (escritura atómica)."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from ..clock import iso, parse_iso
from .migrations import migrate
from .models import State

log = logging.getLogger(__name__)


class StatePushError(RuntimeError):
    """No se pudo persistir el estado en el remoto: hay que bloquear publicaciones."""


class StateCorruptError(RuntimeError):
    pass


class StateStore(Protocol):
    def load(self) -> State: ...
    def save(self, state: State) -> None: ...
    def checkpoint(self, state: State, message: str) -> None: ...
    def append_published(self, record: dict[str, Any]) -> None: ...
    def append_dry_run(self, record: dict[str, Any]) -> None: ...
    def published_keys(self) -> set[str]: ...
    def dry_run_keys(self) -> set[str]: ...
    def load_seen(self) -> dict[str, str]: ...
    def save_seen(self, seen: dict[str, str]) -> None: ...
    def read_published(self) -> list[dict[str, Any]]: ...
    def append_ai_usage(self, record: dict[str, Any]) -> None: ...
    def read_ai_usage(self) -> list[dict[str, Any]]: ...
    def prune(self, now: datetime, archive_days: int) -> int: ...
    @property
    def root(self) -> Path: ...


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("línea JSONL corrupta ignorada en %s", path.name)
    return out


class FileStateStore:
    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self.restore_warning: str | None = None

    @property
    def root(self) -> Path:
        return self._root

    @property
    def state_path(self) -> Path:
        return self._root / "state.json"

    # ---- state.json --------------------------------------------------------------
    def _parse(self, text: str) -> State:
        doc = json.loads(text)
        return State.model_validate(migrate(doc))

    def load(self) -> State:
        if not self.state_path.exists():
            return State()
        try:
            return self._parse(self.state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            log.error("state.json corrupto: %s", exc)
            prev = self.previous_version()
            if prev is not None:
                try:
                    st = self._parse(prev)
                    self.restore_warning = f"state.json corrupto, se restauró la versión anterior: {exc}"
                    return st
                except (json.JSONDecodeError, ValidationError, ValueError):
                    pass
            raise StateCorruptError(f"state.json corrupto y sin versión anterior válida: {exc}") from exc

    def previous_version(self) -> str | None:
        return None

    def save(self, state: State) -> None:
        atomic_write(self.state_path, state.model_dump_json(indent=1))

    def checkpoint(self, state: State, message: str) -> None:
        self.save(state)

    # ---- JSONL ---------------------------------------------------------------------
    def _append(self, name: str, record: dict[str, Any]) -> None:
        path = self._root / name
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def append_published(self, record: dict[str, Any]) -> None:
        self._append("published.jsonl", record)

    def append_dry_run(self, record: dict[str, Any]) -> None:
        self._append("dry_run.jsonl", record)

    # ---- gasto de IA (ia_gasto.jsonl): una línea por llamada, sin claves ni textos ------------
    def append_ai_usage(self, record: dict[str, Any]) -> None:
        self._append("ia_gasto.jsonl", record)

    def read_ai_usage(self) -> list[dict[str, Any]]:
        return _read_jsonl(self._root / "ia_gasto.jsonl")

    def prune_ai_usage(self, now: datetime, keep_days: int) -> int:
        path = self._root / "ia_gasto.jsonl"
        records = _read_jsonl(path)
        cutoff = now - timedelta(days=keep_days)
        keep = [r for r in records if (ts := parse_iso(r.get("at"))) is None or ts >= cutoff]
        if len(keep) < len(records):
            atomic_write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))
        return len(records) - len(keep)

    def read_published(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        archive = self._root / "archive"
        if archive.exists():
            for p in sorted(archive.glob("*.jsonl")):
                out.extend(_read_jsonl(p))
        out.extend(_read_jsonl(self._root / "published.jsonl"))
        return out

    def published_keys(self) -> set[str]:
        return {r["dedupe_key"] for r in self.read_published() if "dedupe_key" in r}

    def dry_run_keys(self) -> set[str]:
        return {r["dedupe_key"] for r in _read_jsonl(self._root / "dry_run.jsonl") if "dedupe_key" in r}

    # ---- seen_news.json ------------------------------------------------------------
    def load_seen(self) -> dict[str, str]:
        path = self._root / "seen_news.json"
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()}
        except (json.JSONDecodeError, AttributeError):
            return {}

    def save_seen(self, seen: dict[str, str]) -> None:
        atomic_write(self._root / "seen_news.json", json.dumps(seen, indent=0, sort_keys=True))

    # ---- poda ------------------------------------------------------------------------
    def prune(self, now: datetime, archive_days: int) -> int:
        """Mueve a archive/YYYY-MM.jsonl las publicaciones de más de `archive_days`."""
        path = self._root / "published.jsonl"
        records = _read_jsonl(path)
        cutoff = now - timedelta(days=archive_days)
        keep, moved = [], 0
        for rec in records:
            ts = parse_iso(rec.get("published_at"))
            if ts is not None and ts < cutoff:
                month = ts.strftime("%Y-%m")
                arch = self._root / "archive" / f"{month}.jsonl"
                arch.parent.mkdir(parents=True, exist_ok=True)
                with arch.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                moved += 1
            else:
                keep.append(rec)
        if moved:
            atomic_write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep))
            log.info("poda: %s publicaciones archivadas (corte %s)", moved, iso(cutoff))
        return moved
