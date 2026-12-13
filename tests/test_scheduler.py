from __future__ import annotations

from bot.clock import FixedClock
from bot.scheduler import due_tasks, mark_done
from bot.state.models import State

from .conftest import py

CFG = {"daily_fixtures_at": "07:30", "daily_fixtures_until": "12:00", "fixtures_refresh_at": "15:00",
       "fixtures_refresh_until": "20:00", "historia_slots": ["11:00", "17:00"], "historia_window_minutes": 90,
       "daily_summary_at": "23:30"}


def test_cron_perdido_igual_ejecuta_la_tarea_diaria() -> None:
    st = State()
    c = FixedClock(py(2026, 12, 13, 7, 22))
    assert "daily_fixtures" not in due_tasks(st, c, c.now(), CFG)
    c.set(py(2026, 12, 13, 8, 52))   # se perdieron las ejecuciones de 07:37 a 08:37
    assert "daily_fixtures" in due_tasks(st, c, c.now(), CFG)
    mark_done(st, "daily_fixtures", "2026-12-13")
    assert "daily_fixtures" not in due_tasks(st, c, c.now(), CFG)


def test_slot_historia_no_se_acumula() -> None:
    st = State()
    c = FixedClock(py(2026, 12, 13, 12, 31))   # fuera de la ventana 11:00-12:30
    assert "historia_11" not in due_tasks(st, c, c.now(), CFG)
    c.set(py(2026, 12, 13, 11, 7))
    assert "historia_11" in due_tasks(st, c, c.now(), CFG)


def test_cambio_de_dia_en_hora_py() -> None:
    st = State()
    mark_done(st, "daily_summary", "2026-12-13")
    c = FixedClock(py(2026, 12, 13, 23, 52))  # 02:52 UTC del día siguiente, pero sigue siendo 13 en PY
    assert "daily_summary" not in due_tasks(st, c, c.now(), CFG)
    assert c.today_local().isoformat() == "2026-12-13"
