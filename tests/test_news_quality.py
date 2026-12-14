"""Noticias: texto de la fuente, anti-invento de nombres y vista previa por Telegram."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from bot.ai.schemas import Pieza, Slide
from bot.ai.validators import PiezaInvalida, validate_piece
from bot.notify.telegram import Notifier
from bot.sources.rss import extract_article_text

DATA = {"title": "River es campeón del Clausura", "summary": "Venció a Rosario Central por penales.",
        "texto_fuente": "River Plate venció a Rosario Central en los penales y es campeón del Clausura 2026. "
                        "Marcelo Gallardo celebró con el plantel en el Monumental."}
CFG = {"hashtags_min": 1, "hashtags_max": 10, "allowed_names": ["Cancha", "Sur"]}


def _piece(cuerpo: str) -> Pieza:
    return Pieza(pilar="NOTICIA", slides=[Slide(titulo="River campeón del Clausura", cuerpo=cuerpo)],
                 caption="River es campeón. ¿Qué opinás?", hashtags=["river"], datos_usados=[])


def test_noticia_con_hechos_de_la_fuente_pasa() -> None:
    validate_piece(_piece("Venció a Rosario Central en los penales; Gallardo celebró en el Monumental."),
                   expected_slides=(1, 2, 3), data=DATA, cfg=CFG)


def test_noticia_con_nombre_inventado_se_rechaza() -> None:
    with pytest.raises(PiezaInvalida, match="Borja"):
        validate_piece(_piece("Gol decisivo de Borja en el Monumental."), expected_slides=(1, 2, 3),
                       data=DATA, cfg=CFG)


def test_extrae_texto_del_articulo() -> None:
    html = ('<html><head><meta property="og:description" content="Resumen oficial del club."></head><body>'
            '<nav><p>Menú que no debe aparecer en el texto del artículo, aunque sea largo y tenga muchas palabras</p></nav>'
            '<p>Foto: AFP</p><p>Olimpia anunció hoy la llegada de un delantero que firmó por dos temporadas con el club.</p>'
            '<script>var x = "<p>nada</p>";</script></body></html>')
    text = extract_article_text(html)
    assert text.startswith("Resumen oficial del club.")
    assert "Olimpia anunció" in text and "Menú" not in text and "Foto" not in text and "nada" not in text


def test_vista_previa_manda_album_y_caption(tmp_path: Path) -> None:
    files = []
    for i in range(3):
        f = tmp_path / f"slide_{i}.jpg"
        f.write_bytes(b"\xff\xd8\xff fake")
        files.append(str(f))
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}})

    n = Notifier("TOK123456", "42", client=httpx.Client(transport=httpx.MockTransport(handler)), dry_run=True)
    assert n.send_preview(files, "Vista previa · NOTICIA: x (3 slides)", "Caption completo #tags") == 77
    assert calls[0].url.path.endswith("/sendMediaGroup") and b'attach://f2' in calls[0].content
    assert calls[1].url.path.endswith("/sendMessage") and "Caption completo" in calls[1].content.decode()



def test_gemini_timeout_reintenta_y_luego_responde() -> None:
    import json as _json

    import httpx

    from bot.ai.gemini import GeminiAI

    calls = {"n": 0}
    ok = {"es_relevante": True}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("lento", request=req)
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                                                          "content": {"parts": [{"text": _json.dumps(ok)}]}}]})

    from pydantic import BaseModel

    class M(BaseModel):
        es_relevante: bool

    g = GeminiAI({}, "k", client=httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda s: None)
    out = g._call("sys", "user", M)
    assert calls["n"] == 2 and isinstance(out, M)


def test_dato_curioso_numeros_de_la_jornada(settings, clock, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from bot.pillars import historia
    from bot.state.models import FixtureState

    class Ctx:
        pass

    ctx: Any = Ctx()
    ctx.clock = clock
    ctx.settings = settings
    from bot.state.models import State
    ctx.state = State()
    games = [("A", "B", 1, 1), ("C", "D", 5, 0), ("E", "F", 3, 3), ("G", "H", 2, 1)]
    for i, (h, a, gh, ga) in enumerate(games):
        ctx.state.fixtures[str(i)] = FixtureState(league_id=39, league_name="Premier League",
                                                  kickoff_utc="2026-12-12T15:00:00Z", status="FT", home=h, away=a,
                                                  date_py="2026-12-12",
                                                  data={"goals": {"home": gh, "away": ga}, "home": {"name": h},
                                                        "away": {"name": a}})
    got = historia.jornada_numbers(ctx)
    assert got is not None and got["formato"] == "dato"
    text = " ".join(got["facts"])
    assert "4 partidos" in text and "16 goles" in text and "E 3-3 F" in text and "C 5-0 D" in text


def test_curiosidades_se_cargan_como_dato(settings) -> None:  # type: ignore[no-untyped-def]
    datos = [h for h in settings.historias if h.get("formato") == "dato"]
    assert len(datos) >= 8 and all(h.get("verified") and h.get("facts") and h.get("source") for h in datos)


def test_vista_previa_real_no_dice_dry_run(tmp_path: Path) -> None:
    f = tmp_path / "slide_0.jpg"
    f.write_bytes(b"\xff\xd8\xff fake")
    bodies: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(req.content.decode("utf-8", "ignore"))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 5}})

    real = Notifier("TOK123456", "42", client=httpx.Client(transport=httpx.MockTransport(handler)), dry_run=False)
    real.send_preview([str(f)], "¿Publicamos?", "Caption")
    assert not any("DRY_RUN" in b for b in bodies)
    bodies.clear()
    seco = Notifier("TOK123456", "42", client=httpx.Client(transport=httpx.MockTransport(handler)), dry_run=True)
    seco.send_preview([str(f)], "¿Publicamos?", "Caption")
    assert any("DRY_RUN" in b for b in bodies)
