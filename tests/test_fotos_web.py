"""Fotos de internet con crédito (fotos.web_con_credito): og:image del artículo, crédito en imagen y caption."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
from PIL import Image

from bot.media.photos import Photo, PhotoFinder, Visuals
from bot.publish.jobs import photo_credits
from bot.sources.rss import extract_og_image


def _jpeg(w: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, w * 2 // 3), (90, 140, 60)).save(buf, "JPEG")
    return buf.getvalue()


def _visuals(tmp_path: Path, enabled: bool, width: int = 1200) -> Visuals:
    client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, content=_jpeg(width), headers={"content-type": "image/jpeg"})))
    finder = PhotoFinder(tmp_path / "idx.json", tmp_path / "img", client=client)
    return Visuals(finder, None, web_credit=enabled)


DATA = {"title": "Gol de Almirón", "web_foto": {"url": "https://cdn.abc.com.py/f.jpg", "medio": "ABC Color",
                                                "link": "https://www.abc.com.py/nota-1?utm=x"}}


def test_og_image_absoluta_y_sin_logos() -> None:
    page = '<head><meta content="/img/a.jpg" property="og:image"><meta property="og:title" content="x"></head>'
    assert extract_og_image(page, "https://ex.com/n/1") == "https://ex.com/img/a.jpg"
    assert extract_og_image('<meta property="og:image" content="https://ex.com/logo.png">') == ""
    assert extract_og_image('<meta property="og:image" content="javascript:x">') == ""


def test_credito_web_sin_licencia() -> None:
    ph = Photo(subject="s", file="", url="u", author="ABC Color", license="", source="abc.com.py")
    assert ph.credit == "Foto: ABC Color · abc.com.py"


def test_web_con_credito_en_imagen_y_caption(tmp_path: Path) -> None:
    extra = _visuals(tmp_path, True).resolve("NOTICIA", dict(DATA), {}, "2026-12-21")
    photo = extra["photo"]
    assert extra["visual_source"] == "web" and photo["uri"].startswith("data:image/jpeg")
    assert "ABC Color" in photo["credit"] and "abc.com.py" in photo["credit"]
    assert photo["link"] == "https://www.abc.com.py/nota-1"   # sin parámetros de seguimiento
    assert photo_credits({"photo": photo}) == "Foto (editada): ABC Color (https://www.abc.com.py/nota-1)"


def test_apagada_no_usa_la_web(tmp_path: Path) -> None:
    extra = _visuals(tmp_path, False).resolve("NOTICIA", dict(DATA), {}, "2026-12-21")
    assert "photo" not in extra and extra["visual_source"] == "bosquejo"


def test_imagen_chica_se_descarta(tmp_path: Path) -> None:
    extra = _visuals(tmp_path, True, width=300).resolve("NOTICIA", dict(DATA), {}, "2026-12-21")
    assert "photo" not in extra
