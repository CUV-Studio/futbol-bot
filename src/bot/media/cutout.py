"""Recorte del fondo de una foto del editor (gratis, sin servicios externos).

1) Si `rembg` está instalado se usa (mejor calidad). 2) Si no, una máscara simple: se toma el color del borde y se
borra lo que se le parece y se conecta con el borde (relleno por inundación). Solo sirve con fondos lisos o casi lisos;
si el resultado no es plausible (casi todo borrado o casi nada) devuelve None y la pieza usa la foto enmarcada."""

from __future__ import annotations

import io
import logging
from typing import Any

log = logging.getLogger("bot.cutout")

MAX_SIDE = 900
MIN_KEEP, MAX_KEEP = 0.12, 0.85   # fracción de la imagen que debe quedar como sujeto
BORDER_STD = 38.0                 # desvío máximo del color del borde para considerarlo un fondo liso


def _rembg(image: bytes) -> bytes | None:
    try:
        from rembg import remove  # type: ignore[import-not-found,unused-ignore]
    except Exception:  # noqa: BLE001 - no instalado: se usa la máscara simple
        return None
    try:
        return bytes(remove(image))
    except Exception as exc:  # noqa: BLE001 - sin modelo o sin red
        log.info("rembg falló (%s); máscara simple", type(exc).__name__)
        return None


def simple_mask(image: bytes, tolerance: int = 46) -> bytes | None:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    w, h = img.size
    band = max(2, min(w, h) // 40)
    ring = Image.new("L", (w, h), 0)   # arriba y costados de la parte alta: abajo casi siempre está el cuerpo
    dr = ImageDraw.Draw(ring)
    dr.rectangle((0, 0, w - 1, band), fill=255)
    dr.rectangle((0, 0, band, int(h * 0.6)), fill=255)
    dr.rectangle((w - 1 - band, 0, w - 1, int(h * 0.6)), fill=255)
    st = ImageStat.Stat(img, mask=ring)
    if max(st.stddev) > BORDER_STD:
        return None   # fondo con mucho detalle: la máscara simple no lo separa bien
    marker = (255, 0, 255)
    work = img.copy()
    seeds = [(x, 0) for x in range(0, w, max(1, w // 12))] + \
            [(x, y) for y in range(0, int(h * 0.9), max(1, h // 12)) for x in (0, w - 1)]
    for s in seeds:
        if work.getpixel(s) != marker:
            ImageDraw.floodfill(work, s, marker, thresh=tolerance)
    bg = ImageChops.difference(work, Image.new("RGB", (w, h), marker)).convert("L").point(lambda v: 255 if v else 0)
    alpha = bg.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(1.6))   # borde suave, sin halo
    keep = ImageStat.Stat(alpha).mean[0] / 255
    if not (MIN_KEEP <= keep <= MAX_KEEP):
        return None
    out = img.convert("RGBA")
    out.putalpha(alpha.point(lambda v: 0 if v < 40 else (255 if v > 215 else v)))
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def cutout(image: bytes) -> bytes | None:
    """PNG con transparencia (sujeto recortado) o None si no se pudo separar el fondo con seguridad."""
    got: Any = _rembg(image) or simple_mask(image)
    return got if isinstance(got, bytes) else None
