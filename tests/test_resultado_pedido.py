"""Resultado de un grande fuera del tope diario y pedido del editor sobre un partido que ya tiene datos."""

from __future__ import annotations

from datetime import timedelta

from bot.clock import FixedClock, iso
from bot.context import Context
from bot.pillars import pedido
from bot.planner import plan
from bot.state.models import FixtureState, QueueItem, State

from .conftest import py
from .test_planner import CFG, item


def test_post_high_pasa_el_tope_con_margen() -> None:
    c = FixedClock(py(2026, 12, 13, 19, 30))
    st = State()
    st.daily.published_count = 8   # tope lleno, después de la hora de reserva
    q = [item("POST:1", "POST_PARTIDO", 100, True, clock=c), item("n", clock=c)]
    r = plan(q, st, c.now(), c, {**CFG, "extra_post_high": 2}, set())
    assert [i.dedupe_key for i in r.selected] == ["POST:1"]
    assert r.reasons["n"] == "tope diario"
    st.daily.published_count = 10   # margen usado
    r = plan(q, st, c.now(), c, {**CFG, "extra_post_high": 2}, set())
    assert not r.selected


def test_pedido_usa_el_resultado_en_cola(ctx: Context) -> None:
    ctx.state.fixtures["2506324"] = FixtureState(league_id=140, league_name="LaLiga", priority="high",
                                                 kickoff_utc="2026-12-13T20:00:00Z", status="FT",
                                                 home="Real Madrid", away="Osasuna", date_py="2026-12-13")
    ctx.state.queue.append(QueueItem(dedupe_key="POST:2506324", pillar="POST_PARTIDO", priority_score=100, high=True,
                                     expires_at=iso(ctx.now + timedelta(hours=3)) or "",
                                     candidate={"dedupe_key": "POST:2506324", "title": "Real Madrid 5-0 Osasuna"}))
    ok, msg = pedido.add(ctx, {"tema": "Real Madrid ganó 5 a 0", "texto": "El Real Madrid ganó 5 a 0",
                               "formato": "post", "equipo": "Real Madrid"}, "voz")
    assert ok and "Real Madrid 5-0 Osasuna" in msg
    assert [q.dedupe_key for q in pedido.queued(ctx)] == ["PEDIDO:POST:2506324"]
    assert len(ctx.state.queue) == 1   # no se agrega la plantilla de una frase


def test_pedido_sin_partido_sigue_igual(ctx: Context) -> None:
    ok, _ = pedido.add(ctx, {"tema": "Olimpia campeón", "texto": "Ganó el Clausura 2026"}, "telegram")
    assert ok and pedido.queued(ctx)[0].dedupe_key.startswith("PEDIDO:olimpia")
