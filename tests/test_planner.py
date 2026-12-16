from __future__ import annotations

from datetime import timedelta

from bot.clock import FixedClock, iso
from bot.planner import plan
from bot.state.models import QueueItem, State

from .conftest import py

CFG = {"daily_cap": 8, "reserve_post_high": 2, "reserve_until_hour_py": 18, "cooldown_minutes": 45,
       "cooldown_minutes_post_high": 10, "max_per_run": 1, "max_per_run_post_high": 2, "quiet_hours_py": [2, 7]}


def item(key: str, pillar: str = "NOTICIA", score: int = 80, high: bool = False, exp_h: float = 2,
         clock: FixedClock | None = None) -> QueueItem:
    now = clock.now() if clock else py(2026, 12, 13, 12)
    return QueueItem(dedupe_key=key, pillar=pillar, priority_score=score, high=high,  # type: ignore[arg-type]
                     expires_at=iso(now + timedelta(hours=exp_h)) or "")


def test_orden_y_maximo_por_run() -> None:
    c = FixedClock(py(2026, 12, 13, 19))
    r = plan([item("a", score=80, clock=c), item("b", score=95, clock=c)], State(), c.now(), c, CFG, set())
    assert [i.dedupe_key for i in r.selected] == ["b"]
    assert [i.dedupe_key for i in r.keep] == ["a"]


def test_dos_post_high_en_el_mismo_run() -> None:
    c = FixedClock(py(2026, 12, 13, 23))
    q = [item(f"POST:{i}", "POST_PARTIDO", 100, True, clock=c) for i in range(3)]
    r = plan(q, State(), c.now(), c, CFG, set())
    assert len(r.selected) == 2


def test_cooldown_y_excepcion_post_high() -> None:
    c = FixedClock(py(2026, 12, 13, 20))
    st = State()
    st.daily.last_published_at = iso(c.now() - timedelta(minutes=20))
    r = plan([item("n", clock=c)], st, c.now(), c, CFG, set())
    assert not r.selected and r.reasons["n"] == "cooldown"
    r = plan([item("p", "POST_PARTIDO", 100, True, clock=c)], st, c.now(), c, CFG, set())
    assert [i.dedupe_key for i in r.selected] == ["p"]


def test_tope_y_reserva() -> None:
    c = FixedClock(py(2026, 12, 13, 12))
    st = State()
    st.daily.published_count = 6   # 8 - 2 reservados
    r = plan([item("n", clock=c)], st, c.now(), c, CFG, set())
    assert r.reasons["n"] == "cupo reservado para POST_PARTIDO high"
    r = plan([item("p", "POST_PARTIDO", 100, True, clock=c)], st, c.now(), c, CFG, set())
    assert r.selected
    c.set(py(2026, 12, 13, 19))   # después de las 18:00 la reserva se libera
    r = plan([item("n", clock=c)], st, c.now(), c, CFG, set())
    assert r.selected
    st.daily.published_count = 10   # tope (8) + margen para resultados de grandes (extra_post_high, 2 por defecto)
    r = plan([item("p", "POST_PARTIDO", 100, True, clock=c)], st, c.now(), c, CFG, set())
    assert r.reasons["p"] == "tope diario"


def test_horas_de_silencio() -> None:
    c = FixedClock(py(2026, 12, 13, 3))
    r = plan([item("n", clock=c), item("h", "HISTORIA_DATO", 40, clock=c)], State(), c.now(), c, CFG, set())
    assert not r.selected
    r = plan([item("p", "POST_PARTIDO", 100, True, clock=c)], State(), c.now(), c, CFG, set())
    assert r.selected


def test_caducados_y_publicados() -> None:
    c = FixedClock(py(2026, 12, 13, 12))
    r = plan([item("old", exp_h=-1, clock=c), item("pub", clock=c), item("pub", clock=c)], State(), c.now(), c,
             CFG, {"pub"})
    assert [i.dedupe_key for i in r.expired] == ["old"]
    assert len(r.duplicates) == 2 and not r.selected


def test_breaker_bloquea_pilar() -> None:
    c = FixedClock(py(2026, 12, 13, 12))
    r = plan([item("n", clock=c)], State(), c.now(), c, CFG, set(), {"NOTICIA"})
    assert not r.selected


def test_calentamiento_del_tope(ctx) -> None:  # type: ignore[no-untyped-def]
    from bot.insights import effective_cap
    from bot.state.models import FixtureState
    cfg = {"daily_cap": 8, "cap_ramp": [{"from_day": 0, "cap": 3}, {"from_day": 14, "cap": 5}],
           "match_day_cap_after_day": 14}
    assert effective_cap(ctx, cfg) == 3                       # cuenta nueva
    ctx.state.first_live_date_py = "2026-11-20"               # 23 días después
    assert effective_cap(ctx, cfg) == 5
    ctx.state.fixtures["1"] = FixtureState(league_id=250, priority="high", kickoff_utc="2026-12-13T23:00:00Z",
                                           date_py=ctx.today_py)
    assert effective_cap(ctx, cfg) == 8                       # día de partido


def test_horario_activo_deja_salir_solo_noticias_grandes_de_madrugada() -> None:
    cfg = {**CFG, "quiet_hours_py": None, "active_hours_py": [8, 22], "off_hours_min_priority": 85}
    c = FixedClock(py(2026, 12, 13, 3))   # madrugada
    r = plan([item("normal", score=78, clock=c), item("hist", "HISTORIA_DATO", 40, clock=c)], State(), c.now(), c, cfg,
             set())
    assert not r.selected and "fuera del horario activo" in r.reasons["normal"]
    r = plan([item("bomba", score=92, clock=c)], State(), c.now(), c, cfg, set())
    assert [i.dedupe_key for i in r.selected] == ["bomba"]
    c.set(py(2026, 12, 13, 8, 30))   # dentro del horario sale todo
    r = plan([item("normal", score=78, clock=c)], State(), c.now(), c, cfg, set())
    assert [i.dedupe_key for i in r.selected] == ["normal"]
    c.set(py(2026, 12, 13, 22, 15))   # pasadas las 22 vuelve a regir el corte
    r = plan([item("normal", score=78, clock=c)], State(), c.now(), c, cfg, set())
    assert not r.selected


def test_configuracion_real_tiene_horario_de_8_a_22(ctx) -> None:   # type: ignore[no-untyped-def]
    p = ctx.settings.section("planner")
    assert p["active_hours_py"] == [8, 22] and p["quiet_hours_py"] is None
    assert {s["from_day"]: s["cap"] for s in p["cap_ramp"]} == {0: 6, 14: 8}
