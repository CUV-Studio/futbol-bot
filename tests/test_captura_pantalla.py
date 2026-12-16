"""Capturas de pantalla de una nota: se recorta solo la foto principal; si no se puede, no se usa la captura entera."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from bot.media.screenshot import isolate_photo, looks_like_screenshot


def _png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def _nota() -> Image.Image:
    im = Image.new("RGB", (1179, 2556), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 1179, 70), fill=(235, 235, 235))            # barra de estado
    for y in (900, 1000, 1100):
        d.rectangle((60, y, 1000, y + 40), fill=(10, 10, 10))      # titular
    foto = Image.effect_noise((1060, 620), 80).convert("RGB")
    im.paste(Image.blend(foto, Image.new("RGB", foto.size, (40, 60, 160)), 0.6), (60, 1200))
    d.rectangle((60, 1900, 900, 1930), fill=(120, 120, 120))       # anuncio / texto
    d.rounded_rectangle((100, 2300, 1000, 2420), 30, fill=(235, 235, 235))   # barra del navegador
    return im


def test_captura_se_detecta_y_se_recorta_solo_la_foto() -> None:
    data = _png(_nota())
    assert looks_like_screenshot(data)
    out, motivo = isolate_photo(data)
    assert out is not None and not motivo
    w, h = Image.open(io.BytesIO(out)).size
    assert 900 < w <= 1060 and 500 < h <= 620      # la foto, no la captura de 1179×2556


def test_foto_normal_no_se_toca() -> None:
    foto = Image.effect_noise((1200, 800), 90).convert("RGB")
    assert not looks_like_screenshot(_png(foto))
    vertical = Image.effect_noise((900, 1200), 90).convert("RGB")   # retrato 3:4
    assert not looks_like_screenshot(_png(vertical))


def test_captura_sin_foto_no_se_usa_entera() -> None:
    im = Image.new("RGB", (1179, 2556), "white")
    d = ImageDraw.Draw(im)
    for y in range(200, 2300, 80):
        d.rectangle((60, y, 1000, y + 30), fill=(10, 10, 10))      # solo texto
    data = _png(im)
    assert looks_like_screenshot(data)
    out, motivo = isolate_photo(data)
    assert out is None and motivo
