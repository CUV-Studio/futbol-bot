from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from bot.clock import FixedClock
from bot.config import Settings, load_settings
from bot.context import Context
from bot.notify.telegram import Notifier
from bot.state.store import FileStateStore

PY = ZoneInfo("America/Asuncion")


def py(y: int, mo: int, d: int, h: int, mi: int = 0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=PY)


@pytest.fixture
def settings() -> Settings:
    return load_settings({"DRY_RUN": "false", "PUBLISH_TARGETS": "ig,fb", "IG_COLLABORATOR_USERNAME": "amiga",
                          "COLLAB_PILLARS": "ALL", "IG_USER_ID": "17841", "FB_PAGE_ID": "555",
                          "META_ACCESS_TOKEN": "tok_secret_123", "CLOUDINARY_URL": "cloudinary://k:s@c",
                          "ANTHROPIC_API_KEY": "x", "API_FOOTBALL_KEY": "y", "PHOTOS": "false",
                          "PUBLISH_MODE": "auto"})


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(py(2026, 12, 13, 21, 0))


@pytest.fixture
def ctx(settings: Settings, clock: FixedClock, tmp_path: Path) -> Context:
    store = FileStateStore(tmp_path / "state")
    state = store.load()
    state.daily.date_py = clock.today_local().isoformat()
    return Context(settings=settings, clock=clock, store=store, state=state,
                   notifier=Notifier("", ""), run_started=clock.now(), artifacts_dir=tmp_path / "art")
