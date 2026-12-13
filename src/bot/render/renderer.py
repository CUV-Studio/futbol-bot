"""Render HTML -> PNG con Playwright (Chromium) -> JPEG sRGB con Pillow, con validaciones de Meta."""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path
from types import TracebackType
from typing import Any

from PIL import Image

from .images import LogoCache
from .templates import SlideBuilder

log = logging.getLogger(__name__)


class TextOverflow(RuntimeError):
    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__(f"texto que no entra en la plantilla: {', '.join(fields)}")


class RenderError(RuntimeError):
    pass


class BrowserUnavailable(RuntimeError):
    pass


def to_jpeg(png: bytes, quality: int, width: int, height: int, max_bytes: int) -> bytes:
    img = Image.open(io.BytesIO(png)).convert("RGB")   # sin alfa ni perfil exótico
    if img.size != (width, height):
        img = img.resize((width, height), Image.Resampling.LANCZOS)
    for q in (quality, 85, 80, 75):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True, progressive=False, subsampling="4:2:0")
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data
    raise RenderError("JPEG supera el máximo de bytes permitido")


def validate_jpeg(path: Path, width: int, height: int, max_bytes: int) -> None:
    size = path.stat().st_size
    if size > max_bytes:
        raise RenderError(f"{path.name}: {size} bytes > {max_bytes}")
    with Image.open(path) as img:
        if img.format != "JPEG":
            raise RenderError(f"{path.name}: formato {img.format}, se requiere JPEG")
        if img.size != (width, height):
            raise RenderError(f"{path.name}: tamaño {img.size}, se esperaba {(width, height)}")
        ratio = img.size[0] / img.size[1]
        if not (0.8 - 1e-3 <= ratio <= 1.91) or not (320 <= img.size[0] <= 1440):
            raise RenderError(f"{path.name}: relación/ancho fuera de lo que acepta Instagram")


class Renderer:
    def __init__(self, templates_dir: Path, render_cfg: dict[str, Any], out_dir: Path, logos: LogoCache) -> None:
        self.builder = SlideBuilder(templates_dir, render_cfg)
        self.cfg = render_cfg
        self.out_dir = out_dir
        self.logos = logos
        self.width = int(render_cfg.get("width", 1080))
        self.height = int(render_cfg.get("height", 1350))
        self._pw: Any = None
        self._browser: Any = None

    # ---- navegador --------------------------------------------------------------
    def __enter__(self) -> Renderer:
        return self

    def __exit__(self, et: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            exe = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
            self._browser = self._pw.chromium.launch(executable_path=exe, args=["--force-color-profile=srgb"])
        except Exception as exc:  # noqa: BLE001 - cualquier fallo de arranque = navegador no disponible
            self.close()
            raise BrowserUnavailable(str(exc)[:300]) from exc
        return self._browser

    def available(self) -> bool:
        try:
            self._ensure_browser()
            return True
        except BrowserUnavailable:
            return False

    def close(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
            if self._pw is not None:
                self._pw.stop()
        finally:
            self._browser = None
            self._pw = None

    # ---- render -----------------------------------------------------------------------
    def html_pages(self, pillar: str, piece: dict[str, Any], data: dict[str, Any], key: str = "") -> list[str]:
        return self.builder.build(pillar, piece, self.logos.embed(data), key)

    def render(self, key: str, pillar: str, piece: dict[str, Any], data: dict[str, Any]) -> list[Path]:
        pages = self.html_pages(pillar, piece, data, key)
        browser = self._ensure_browser()
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
        folder = self.out_dir / safe
        folder.mkdir(parents=True, exist_ok=True)
        max_bytes = int(self.cfg.get("max_bytes", 8_000_000))
        quality = int(self.cfg.get("jpeg_quality", 90))
        paths: list[Path] = []
        ctx = browser.new_context(viewport={"width": self.width, "height": self.height}, device_scale_factor=1)
        try:
            page = ctx.new_page()
            for i, html in enumerate(pages, 1):
                page.set_content(html, wait_until="load")
                page.evaluate("document.fonts.ready.then(() => true)")
                page.wait_for_function(
                    "Array.from(document.images).every(i => i.complete)", timeout=10_000
                )
                over: list[str] = page.evaluate("window.__fit()")
                if over:
                    raise TextOverflow(over)
                png = page.screenshot(type="png", full_page=False)
                path = folder / f"slide_{i}.jpg"
                path.write_bytes(to_jpeg(png, quality, self.width, self.height, max_bytes))
                validate_jpeg(path, self.width, self.height, max_bytes)
                paths.append(path)
        finally:
            ctx.close()
        log.info("render %s: %s slides", key, len(paths))
        return paths
