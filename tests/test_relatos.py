"""Relatos: banco curado con fuente por dato, calendario mar/jue/sáb, carrusel 5-8 slides y comandos de Telegram."""

from __future__ import annotations

from bot import app
from bot.ai.client import TemplateWriter, brief_for, expected_slides
from bot.ai.validators import validate_piece
from bot.clock import FixedClock
from bot.config import TEMPLATES_DIR
from bot.context import Context
from bot.notify import auto_approval
from bot.pillars import relatos
from bot.render.templates import SlideBuilder
from bot.scheduler import due_tasks

from .conftest import py


def _at(ctx: Context, *args: int) -> None:
    ctx.clock = FixedClock(py(*args))   # type: ignore[assignment]
    ctx.run_started = ctx.clock.now()


def test_banco_completo_y_valido(ctx: Context) -> None:
    bank = relatos.bank(ctx)
    assert 12 <= len(bank) <= 20
    keys = [r["topic_key"] for r in bank]
    assert len(keys) == len(set(keys))
    for r in bank:
        assert relatos.problems(r) == [], (r["topic_key"], relatos.problems(r))
        for f in r["facts"]:
            assert str(f.get("url", "")).startswith("https://"), (r["topic_key"], f["texto"])


def test_cada_relato_pasa_el_validador_anti_invento(ctx: Context) -> None:
    _at(ctx, 2026, 12, 15, 20, 5)
    ai_cfg = ctx.settings.section("ai")
    for r in relatos.bank(ctx):
        c = relatos.build_candidate(ctx, r, "20:00")
        piece = TemplateWriter().write(c)
        assert 5 <= len(piece.slides) <= 8 and len(piece.slides) == c.n_slides
        assert piece.slides[-1].titulo == r["pregunta"][:60]
        # mismo validador que la IA: números y nombres propios solo si están en los datos
        validate_piece(piece, expected_slides=expected_slides(c), data=c.data, cfg=ai_cfg)
        assert "relato" in brief_for(c).lower()


def test_calendario_martes_jueves_sabado(ctx: Context) -> None:
    sched = ctx.settings.section("schedule")
    assert "relato_1_20" in due_tasks(ctx.state, ctx.clock, py(2026, 12, 15, 20, 30), sched)
    assert "relato_3_20" in due_tasks(ctx.state, ctx.clock, py(2026, 12, 17, 21, 0), sched)
    assert "relato_5_16" in due_tasks(ctx.state, ctx.clock, py(2026, 12, 19, 16, 10), sched)
    lunes = due_tasks(ctx.state, ctx.clock, py(2026, 12, 14, 20, 30), sched)
    assert not any(t.startswith("relato_") for t in lunes)
    assert not any(t.startswith("relato_") for t in due_tasks(ctx.state, ctx.clock, py(2026, 12, 15, 23, 30), sched))


def test_el_dia_del_relato_no_sale_la_historia_de_las_17(ctx: Context) -> None:
    _at(ctx, 2026, 12, 15, 17, 5)
    assert relatos.replaces_slot(ctx, "17:00") and not relatos.replaces_slot(ctx, "11:00")
    _at(ctx, 2026, 12, 14, 17, 5)
    assert not relatos.replaces_slot(ctx, "17:00")
    _at(ctx, 2026, 12, 24, 17, 5)   # Nochebuena (jueves): sin relato, la historia sale normal
    assert not relatos.replaces_slot(ctx, "17:00")


def test_gather_encola_el_relato_y_saltea_historia(ctx: Context) -> None:
    _at(ctx, 2026, 12, 15, 20, 5)
    app.gather(ctx, ["relato_1_20", "historia_17"])
    keys = [q.dedupe_key for q in ctx.state.queue]
    assert keys == ["RELATO:man-united-crisis-2026:2026-12-15"]
    q = ctx.state.queue[0]
    assert q.pillar == "HISTORIA_DATO" and q.priority_score == 45
    assert q.candidate["data"]["fecha_datos"] == "13/12/2026"
    assert "Sky Sports" not in q.candidate["data"]["fuente"] and "ESPN" in q.candidate["data"]["fuente"]


def test_crisis_vencida_no_sale(ctx: Context) -> None:
    _at(ctx, 2026, 12, 22, 20, 5)
    keys = [r["topic_key"] for r in relatos.available(ctx, ctx.clock.today_local())]
    assert "man-united-crisis-2026" not in keys and keys[0] == "romerito-fifa-100"


def test_publicado_no_se_repite(ctx: Context) -> None:
    _at(ctx, 2026, 12, 15, 20, 5)
    ctx.state.topics["man-united-crisis-2026"] = "2026-12-15"
    _at(ctx, 2026, 12, 17, 20, 5)
    assert relatos.pick(ctx)["topic_key"] == "romerito-fifa-100"


def test_proximos_y_comando_historias(ctx: Context) -> None:
    prox = relatos.upcoming(ctx, 4)   # domingo 13-dic 21:00
    assert [(d.isoformat(), h, r["topic_key"]) for d, h, r in prox] == [
        ("2026-12-15", "20:00", "man-united-crisis-2026"),
        ("2026-12-17", "20:00", "romerito-fifa-100"),
        ("2026-12-19", "16:00", "serie-a-perdio-brillo"),
        ("2026-12-22", "20:00", "ronaldinho-casi-united-2003"),
    ]
    assert relatos.is_command("historias") and relatos.is_command("Historia: Crisis del Chelsea")
    assert not relatos.is_command("historia del Maracanazo me encanta")
    msg, req = relatos.handle_command(ctx, "historias")
    assert req is None and "martes 15/12 20:00" in msg and "Manchester United" in msg


def test_historia_con_tema_abre_tarea_y_con_datos_es_pedido(ctx: Context) -> None:
    msg, req = relatos.handle_command(ctx, "historia: Crisis del Chelsea")
    assert req is None and "Crisis del Chelsea" in msg and "Claude" in msg
    msg, req = relatos.handle_command(ctx, "historia: Olimpia 2002 | Ganó la Libertadores 2002 | "
                                           "La final fue ante São Caetano | Se definió por penales")
    assert req is not None and req["tema"] == "Olimpia 2002" and req["texto"].count("|") == 2


def test_relato_siempre_pide_aprobacion() -> None:
    assert auto_approval.tipo("HISTORIA_DATO", {"formato": "relato"}) == "relato"
    assert "relato" in auto_approval.NUNCA_AUTO


def test_render_relato(ctx: Context) -> None:
    _at(ctx, 2026, 12, 15, 20, 5)
    r = relatos.pick(ctx)
    c = relatos.build_candidate(ctx, r, "20:00")
    piece = TemplateWriter().write(c)
    html = SlideBuilder(TEMPLATES_DIR, ctx.settings.section("render")).build(c.pillar, piece.model_dump(), c.data,
                                                                            c.dedupe_key)
    assert len(html) == c.n_slides == 8
    assert "Crisis" in html[0] and "Capítulo 1 de 6" in html[1] and r["pregunta"] in html[-1]
