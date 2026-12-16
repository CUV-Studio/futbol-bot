"""Capturas de pantalla del celular: detectarlas y quedarse solo con la fotografía principal (gratis, sin servicios).

Una captura de una nota (barra de estado, menú, titular, anuncios, barra del navegador) no puede usarse entera como
foto de portada. `looks_like_screenshot` la reconoce por la proporción vertical y el fondo liso de la interfaz;
`isolate_photo` recorta la franja con pinta de foto y devuelve None (con el motivo) si no lo puede hacer con confianza,
para que el bot pregunte o use la ilustración en vez de publicar la captura entera."""

from __future__ import annotations

import io

from .crop import detect_region, extract_photo

MIN_ASPECT = 1.6          # alto / ancho: los celulares modernos pasan de 2; una foto vertical normal está en 1.25-1.5
MIN_FLAT = 0.35           # fracción de la imagen con el mismo color liso (fondo de la interfaz)
MAX_PHOTO_AREA = 0.6      # la foto de una nota ocupa bastante menos que toda la captura
PHOTO_ASPECT = (0.6, 2.6) # ancho / alto razonable de una fotografía


def _flat_fraction(img) -> float:  # type: ignore[no-untyped-def]
    small = img.convert("RGB").resize((90, max(2, round(90 * img.height / img.width))))
    counts: dict[tuple[int, int, int], int] = {}
    px = small.load()
    for y in range(small.height):
        for x in range(small.width):
            r, g, b = px[x, y]
            k = (r // 24, g // 24, b // 24)
            counts[k] = counts.get(k, 0) + 1
    return float(max(counts.values()) / (small.width * small.height))


def looks_like_screenshot(image: bytes) -> bool:
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(image))
        img.load()
    except Exception:  # noqa: BLE001
        return False
    if img.width < 300 or img.height / img.width < MIN_ASPECT:
        return False
    return _flat_fraction(img) >= MIN_FLAT


def isolate_photo(image: bytes) -> tuple[bytes | None, str]:
    """(jpeg de la foto principal, "") o (None, motivo) si no se pudo aislar con confianza."""
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(image)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None, "no pude abrir la imagen"
    box = detect_region(img)
    if box is None:
        return None, "no distinguí una foto grande en la captura"
    bh, bw = (box[2] - box[0]) / 1000 * img.height, (box[3] - box[1]) / 1000 * img.width
    if (box[2] - box[0]) * (box[3] - box[1]) / 1_000_000 > MAX_PHOTO_AREA or not (PHOTO_ASPECT[0] <= bw / bh <= PHOTO_ASPECT[1]):
        return None, "la zona que parece foto no tiene proporción de fotografía"
    return extract_photo(image, box)
