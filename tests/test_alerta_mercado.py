"""«Alerta de mercado»: cifra enorme, protagonista (recorte, foto o silueta), rótulo de rumor y 2 fuentes."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from bot.ai.client import TemplateWriter
from bot.config import TEMPLATES_DIR
from bot.context import Context
from bot.media.cutout import cutout
from bot.media.photos import PhotoFinder, Visuals
from bot.pillars import alerta, pedido
from bot.render.templates import SlideBuilder

REQ = {"tema": "Olimpia rechazó una oferta del Grupo City por Eduardo Delmás", "formato": "alerta",
       "texto": "La oferta rondaba los 7.500.000$ | Olimpia no quiere vender", "equipo": "Olimpia",
       "fuente": "ABC Color, Última Hora"}


def _photo() -> bytes:
    im = Image.new("RGB", (800, 1000), (20, 20, 25))
    d = ImageDraw.Draw(im)
    d.ellipse((260, 120, 540, 440), fill=(230, 190, 160))
    d.rectangle((120, 440, 680, 1000), fill=(60, 130, 200))
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


def test_cifra_se_lee_de_montos_reales() -> None:
    assert alerta.big_figure("oferta de 7.500.000$ por él") == "$7.5M"
    assert alerta.big_figure("US$ 7,5 millones") == "$7.5M"
    assert alerta.big_figure("800 mil dólares") == "$800K"
    assert alerta.big_figure("gol en el 2026 con 3 asistencias") == ""   # años y conteos no son plata


def test_rumor_exige_dos_fuentes_y_confirmado_una() -> None:
    with pytest.raises(ValueError, match="2 fuentes"):
        alerta.build({"fuente": "ABC Color"}, "x", [], "A B")
    ok = alerta.build({"fuente": "ABC Color y Última Hora"}, "Olimpia rechazó 7.5M", [], "A B")
    assert ok["estado"] == "rumor" and ok["fuentes"] == ["ABC Color", "Última Hora"] and ok["cifra"] == "$7.5M"
    assert alerta.build({"fuente": "Comunicado de Olimpia", "estado": "confirmado"}, "x", [], "A B")["estado"] == "confirmado"
    with pytest.raises(ValueError, match="fuente"):
        alerta.build({"estado": "confirmado"}, "x", [], "A B")


def test_pedido_alerta_arma_una_pieza_con_rotulo_y_via(ctx: Context) -> None:
    c = pedido.build_candidate(ctx, REQ, "telegram")
    assert c.n_slides == 1 and c.data["alerta"]["cifra"] == "$7.5M" and c.data["rumor"] is True
    assert c.data["alerta"]["protagonista"] == "Eduardo Delmás" and c.data["protagonistas"] == ["Eduardo Delmás"]
    piece = TemplateWriter().write(c)
    assert "SIN CONFIRMAR" in piece.caption and "Vía: ABC Color y Última Hora" in piece.caption
    assert piece.caption.startswith("🚨 OLIMPIA RECHAZÓ")
    with pytest.raises(pedido.PedidoInvalido, match="2 fuentes"):
        pedido.build_candidate(ctx, {**REQ, "fuente": "ABC Color"}, "telegram")


def test_parse_acepta_estado_cifra_y_jugador() -> None:
    got = pedido.parse_message("pedido: Tema | dato\nformato: alerta\nestado: confirmado\ncifra: $9M\njugador: Ana Pérez")
    assert got["formato"] == "alerta" and got["estado"] == "confirmado" and got["cifra"] == "$9M"
    assert got["jugador"] == "Ana Pérez"


def _html(ctx: Context, hero: dict[str, str], **extra: object) -> str:
    c = pedido.build_candidate(ctx, REQ, "telegram")
    piece = TemplateWriter().write(c)
    data = {**c.data, "alerta_hero": hero, "crest_logo": "data:image/png;base64,ESCUDO", **extra}
    return SlideBuilder(TEMPLATES_DIR, ctx.settings.section("render")).build(
        c.pillar, piece.model_dump(), data, key="k")[0]


def test_plantilla_recorte_marco_y_silueta(ctx: Context) -> None:
    rec = _html(ctx, {"kind": "recorte", "uri": "data:image/png;base64,RECORTE", "credit": "Foto: Ana · recortada"})
    assert "$7.5M" in rec and "RECORTE" in rec and "Foto: Ana · recortada" in rec and "ESCUDO" in rec
    assert "Mercado de pases" in rec and "Sin confirmar" in rec and "Vía: <b>ABC Color · Última Hora" in rec
    assert 'class="hl">' in rec   # palabra clave resaltada
    marco = _html(ctx, {"kind": "marco", "uri": "data:image/jpeg;base64,MARCO", "credit": "Foto: Ana"})
    assert 'class="frame"' in marco and "MARCO" in marco
    sil = _html(ctx, {})
    assert "ILUSTRACIÓN CONCEPTUAL" in sil and "Eduardo Delmás" in sil and "RECORTE" not in sil


def test_cutout_borra_el_fondo_liso_y_no_inventa_con_fondos_dificiles() -> None:
    out = cutout(_photo())
    assert out is not None
    img = Image.open(io.BytesIO(out))
    assert img.mode == "RGBA" and img.getpixel((5, 5))[3] == 0 and img.getpixel((300, 600))[3] == 255
    buf = io.BytesIO()
    Image.new("RGB", (800, 1000), (20, 20, 25)).save(buf, "JPEG")
    assert cutout(buf.getvalue()) is None   # nada que recortar
    import random
    rnd = Image.new("RGB", (200, 250))
    px = rnd.load()
    assert px is not None
    r = random.Random(3)
    for x in range(200):
        for y in range(250):
            px[x, y] = (r.randrange(256), r.randrange(256), r.randrange(256))
    buf = io.BytesIO()
    rnd.save(buf, "JPEG")
    assert cutout(buf.getvalue()) is None   # fondo con ruido: no se arriesga


def test_protagonista_prefiere_la_foto_del_editor_recortada(tmp_path: Path) -> None:
    root = tmp_path / "fotos" / "eduardo-delmas"
    root.mkdir(parents=True)
    (root / "a.jpg").write_bytes(_photo())
    (root / "a.txt").write_text("Foto: Ramiro", encoding="utf-8")
    v = Visuals(PhotoFinder(tmp_path / "p.json", tmp_path / "img", offline=True), None, own_roots=[tmp_path / "fotos"])
    got = v.alerta_hero("Eduardo Delmás", {}, "2026-12-14")
    assert got["kind"] == "recorte" and got["uri"].startswith("data:image/png") and got["credit"].startswith("Foto: Ramiro")
    assert v.alerta_hero("Otro Jugador", {}, "2026-12-14") == {}   # sin foto: silueta
