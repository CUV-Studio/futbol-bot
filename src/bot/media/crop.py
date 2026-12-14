"""Recorte de la foto principal de la captura de una noticia (foto que el editor mandó y eligió usar).

1. La caja que marca Gemini visión ([ymin, xmin, ymax, xmax], 0-1000).
2. Si no hay caja o no sirve, se busca por la imagen: la franja más alta de filas que están «llenas» de contenido
   (una foto ocupa el ancho; el texto y los menús dejan casi todo el fondo).
Devuelve (jpeg, "") o (None, motivo concreto) para avisarle al editor por qué no se usó.
"""

from __future__ import annotations

import io
from typing import Any

MIN_W, MIN_H = 480, 270      # más chico que esto se ve pixelado en una pieza de 1080 px
MIN_AREA = 0.03              # la foto tiene que ocupar al menos el 3 % de la captura
INSET = 0.02                 # 2 % hacia adentro: sin bordes ni restos de la interfaz


def _valid(box: list[int]) -> tuple[int, int, int, int] | None:
    y0, x0, y1, x1 = (max(0, min(1000, int(v))) for v in box)
    if y1 > y0 and x1 > x0 and (y1 - y0) * (x1 - x0) >= MIN_AREA * 1_000_000:
        return y0, x0, y1, x1
    return None


def detect_region(img: Any) -> list[int] | None:
    """Caja [ymin, xmin, ymax, xmax] (0-1000) de la franja con más pinta de foto, o None."""
    from PIL import Image

    small = img.convert("RGB").resize((120, max(2, round(120 * img.height / img.width))), Image.Resampling.BILINEAR)
    w, h = small.size
    px = small.load()
    assert px is not None
    counts: dict[tuple[int, int, int], int] = {}
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            k = (r // 32, g // 32, b // 32)
            counts[k] = counts.get(k, 0) + 1
    bgk = max(counts, key=lambda k: counts[k])
    bg = (bgk[0] * 32 + 16, bgk[1] * 32 + 16, bgk[2] * 32 + 16)

    def busy(x: int, y: int) -> bool:
        p = px[x, y]
        return bool(max(abs(p[0] - bg[0]), abs(p[1] - bg[1]), abs(p[2] - bg[2])) > 40)

    full = [sum(busy(x, y) for x in range(w)) / w > 0.85 for y in range(h)]
    best, start = (0, 0), None
    for y, f in enumerate([*full, False]):
        if f and start is None:
            start = y
        if not f and start is not None:
            if y - start > best[1] - best[0]:
                best = (start, y)
            start = None
    y0, y1 = best
    if (y1 - y0) / h < 0.12:
        return None
    cols = [sum(busy(x, y) for y in range(y0, y1)) / (y1 - y0) > 0.85 for x in range(w)]
    xs = [x for x, c in enumerate(cols) if c]
    if not xs:
        return None
    return [round(y0 * 1000 / h), round(xs[0] * 1000 / w), round(y1 * 1000 / h), round((xs[-1] + 1) * 1000 / w)]


def avoid_logo(region: tuple[int, int, int, int], logo: list[int] | None) -> tuple[int, int, int, int]:
    """Si un logo del medio queda sobre la foto, recorta por el lado que menos foto pierde (si deja lo suficiente)."""
    if not logo or len(logo) != 4:
        return region
    y0, x0, y1, x1 = region
    ly0, lx0, ly1, lx1 = (max(0, min(1000, int(v))) for v in logo)
    if ly1 <= y0 or lx1 <= x0 or ly0 >= y1 or lx0 >= x1:
        return region   # el logo está afuera de la foto
    pad = 8
    options = {   # nueva caja -> lo que se pierde
        (min(ly1 + pad, y1), x0, y1, x1): (min(ly1 + pad, y1) - y0) * (x1 - x0),
        (y0, x0, max(ly0 - pad, y0), x1): (y1 - max(ly0 - pad, y0)) * (x1 - x0),
        (y0, min(lx1 + pad, x1), y1, x1): (min(lx1 + pad, x1) - x0) * (y1 - y0),
        (y0, x0, y1, max(lx0 - pad, x0)): (x1 - max(lx0 - pad, x0)) * (y1 - y0),
    }
    area = (y1 - y0) * (x1 - x0)
    for box, lost in sorted(options.items(), key=lambda kv: kv[1]):
        if _valid(list(box)) and lost <= 0.35 * area:   # no regalar más de un tercio de la foto
            return box
    return region


def extract_photo(image: bytes, box: list[int] | None,
                  logo: list[int] | None = None) -> tuple[bytes | None, str]:
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
    except Exception:  # noqa: BLE001 - no es una imagen válida
        return None, "no pude abrir la imagen"
    w, h = img.size
    region: tuple[int, int, int, int] | None = None
    motivo = "no distinguí una foto en la nota (solo texto o gráficos)"
    if box and len(box) == 4:
        region = _valid(box)
        if region is None:
            motivo = "la zona que marqué para la foto era demasiado chica"
    if region is None:
        found = detect_region(img)
        if found:
            region = _valid(found)
    if region is None:
        return None, motivo
    y0, x0, y1, x1 = avoid_logo(region, logo)
    mx, my = (x1 - x0) * INSET, (y1 - y0) * INSET
    crop = img.crop((round((x0 + mx) * w / 1000), round((y0 + my) * h / 1000),
                     round((x1 - mx) * w / 1000), round((y1 - my) * h / 1000)))
    if crop.width < MIN_W or crop.height < MIN_H:
        return None, (f"la foto de la captura mide {crop.width}×{crop.height} px y hacen falta al menos "
                      f"{MIN_W}×{MIN_H} (se vería pixelada)")
    out = io.BytesIO()
    crop.save(out, "JPEG", quality=92)
    return out.getvalue(), ""


MIN_PERSON = 240   # lado menor mínimo de un recorte de persona (menos se vería pixelado)


def crop_person(image: bytes, box: list[int]) -> bytes | None:
    """Recorta una persona (cabeza y hombros) de la captura con su caja [ymin, xmin, ymax, xmax] (0-1000), con un
    margen, en formato casi cuadrado. None si la caja es inválida o el recorte quedaría chico."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1]:
        return None
    w, h = img.size
    y0, x0, y1, x1 = (max(0, min(1000, int(v))) for v in box)
    bw, bh = (x1 - x0) * w / 1000, (y1 - y0) * h / 1000
    side = max(bw, bh) * 1.25
    cx, cy = (x0 + x1) / 2 * w / 1000, (y0 + y1) / 2 * h / 1000
    left = max(0.0, min(w - side, cx - side / 2)) if side < w else 0.0
    top = max(0.0, min(h - side, cy - side / 2)) if side < h else 0.0
    crop = img.crop((round(left), round(top), round(min(w, left + side)), round(min(h, top + side))))
    if min(crop.size) < MIN_PERSON:
        return None
    out = io.BytesIO()
    crop.save(out, "JPEG", quality=92)
    return out.getvalue()
