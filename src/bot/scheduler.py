"""Tareas vencidas según el reloj real (America/Asuncion) y el estado. Tolerante a runs perdidos."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .clock import Clock
from .state.models import State


def _window(clock: Clock, now: datetime, start: str, end: str | None = None, minutes: int | None = None) -> bool:
    day = clock.to_local(now).date()
    s = clock.local_at(day, start)
    if end is not None:
        e = clock.local_at(day, end)
    elif minutes is not None:
        e = s + timedelta(minutes=minutes)
    else:
        e = clock.local_at(day, "23:59") + timedelta(minutes=1)
    return s <= now < e


def due_tasks(state: State, clock: Clock, now: datetime, cfg: dict[str, Any]) -> list[str]:
    today = clock.to_local(now).date().isoformat()
    due: list[str] = []

    def not_done(name: str) -> bool:
        t = state.tasks.get(name)
        return t is None or t.last_done_date_py != today

    if not_done("daily_fixtures") and _window(
        clock, now, cfg.get("daily_fixtures_at", "07:30"), cfg.get("daily_fixtures_until", "12:00")
    ):
        due.append("daily_fixtures")
    if not_done("fixtures_refresh") and _window(
        clock, now, cfg.get("fixtures_refresh_at", "15:00"), cfg.get("fixtures_refresh_until", "20:00")
    ):
        due.append("fixtures_refresh")
    win = int(cfg.get("historia_window_minutes", 90))
    for slot in cfg.get("historia_slots", ["11:00", "17:00"]):
        name = f"historia_{slot.split(':')[0]}"
        if not_done(name) and _window(clock, now, slot, minutes=win):
            due.append(name)
    for slot in cfg.get("dato_slots", ["14:00"]):
        name = f"dato_{slot.split(':')[0]}"
        if not_done(name) and _window(clock, now, slot, minutes=win):
            due.append(name)
    mwin = int(cfg.get("monitor_window_minutes", 120))
    for slot in cfg.get("monitor_slots", []) or []:   # monitoreo del fútbol paraguayo (config/paraguay.yaml)
        name = f"monitor_{slot.split(':')[0]}"
        if not_done(name) and _window(clock, now, slot, minutes=mwin):
            due.append(name)
    local = clock.to_local(now)
    rwin = int(cfg.get("relato_window_minutes", 180))
    for slot in cfg.get("relato_slots", []) or []:   # relatos: día de la semana + hora (ver config/relatos.yaml)
        try:
            dia, hora = int(slot["dia"]), str(slot["hora"])
        except (KeyError, TypeError, ValueError):
            continue
        name = f"relato_{dia}_{hora.split(':')[0]}"
        if local.weekday() == dia and not_done(name) and _window(clock, now, hora, minutes=rwin):
            due.append(name)
    if local.weekday() == int(cfg.get("legionarios_weekday", 0)) and not_done("legionarios") and _window(
        clock, now, cfg.get("legionarios_at", "09:00"), cfg.get("legionarios_until", "13:00")
    ):
        due.append("legionarios")
    if local.weekday() == int(cfg.get("weekly_report_weekday", 0)) and not_done("weekly_report") and _window(
        clock, now, cfg.get("weekly_report_at", "09:30")
    ):
        due.append("weekly_report")
    if cfg.get("calendario_activo", True) and local.weekday() == int(cfg.get("calendario_weekday", 0)) \
            and not_done("calendario_semanal") and _window(clock, now, cfg.get("calendario_at", "07:30")):
        due.append("calendario_semanal")   # después de daily_fixtures (07:30): ya trae los partidos de hoy
    if not_done("daily_summary") and _window(clock, now, cfg.get("daily_summary_at", "23:30")):
        due.append("daily_summary")
    return due


def mark_done(state: State, name: str, today_py: str) -> None:
    t = state.task(name)
    t.last_done_date_py = today_py
    t.attempts = 0
