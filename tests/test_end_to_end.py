"""Simulación de un día completo en DRY_RUN con datos falsos y render real (si hay Chromium)."""

from __future__ import annotations

from pathlib import Path

import pytest

from bot.config import TEMPLATES_DIR, load_settings
from bot.render.images import LogoCache
from bot.render.renderer import Renderer


def _browser_ok(tmp: Path) -> bool:
    s = load_settings({})
    r = Renderer(TEMPLATES_DIR, s.section("render"), tmp, LogoCache(tmp, TEMPLATES_DIR / "assets/img/generic_crest.svg"))
    ok = r.available()
    r.close()
    return ok


def test_demo_dia_completo(tmp_path: Path) -> None:
    if not _browser_ok(tmp_path):
        pytest.skip("Chromium no disponible (python -m playwright install chromium)")
    from bot.demo_run import run_demo
    out = tmp_path / "demo"
    assert run_demo(out) == 0
    names = {p.name for p in out.iterdir()}
    assert any(n.startswith("POST_") for n in names)
    assert any(n.startswith("HIST_") for n in names)
    assert any(n.startswith("NEWS_") for n in names)
    assert any(n.startswith("AGENDA_") for n in names)
    assert any(n.startswith("LEGIONARIOS_") for n in names)
    from PIL import Image
    for jpg in out.rglob("*.jpg"):
        with Image.open(jpg) as im:
            assert im.format == "JPEG" and im.size == (1080, 1350)
