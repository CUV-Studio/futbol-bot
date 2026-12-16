"""Calendario de contenido semanal: armado, estados de las piezas, envío del lunes y comando «calendario»."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import respx

from bot import app, calendario
from bot.clock import FixedClock, iso
from bot.config import Settings
from bot.context import Context
from bot.notify import approvals
from bot.notify.telegram import Notifier
from bot.scheduler import due_tasks, mark_done
from bot.state.models import FixtureState, Job, JobState, QueueItem, State
from bot.state.store import FileStateStore

from .conftest import py

TG = "https://api.telegram.org/botTGTOKEN99"
CFG = {"daily_fixtures_at": "07:30", "daily_fixtures_until": "12:00", "historia_slots": [], "dato_slots": [],
       "calendario_at": "07:30", "daily_summary_at": "23:30"}


def _ctx(settings: Settings, tmp_path: Path, at: datetime) -> Context:
    clock = FixedClock(at)
    store = FileStateStore(tmp_path / "state")
    state = store.load()
    state.daily.date_py = clock.today_local().isoformat()
    return Context(settings=settings, clock=clock, store=store, state=state, notifier=Notifier("", ""),
                   run_started=clock.now(), artifacts_dir=tmp_path / "art")


def _job(ctx: Context, key: str, pillar: str, title: str, **kw: Any) -> Job:
    j = Job(dedupe_key=key, pillar=pillar, created_at=iso(ctx.now) or "", updated_at=iso(ctx.now) or "",
            title=title, **kw)
    ctx.state.jobs[key] = j
    return j


# ---- envío del lunes ------------------------------------------------------------------------
def test_se_manda_solo_los_lunes_desde_las_0730_y_una_vez() -> None:
    st = State()
    c = FixedClock(py(2026, 12, 14, 7, 20))   # lunes
    assert "calendario_semanal" not in due_tasks(st, c, c.now(), CFG)
    c.set(py(2026, 12, 14, 7, 40))
    assert "calendario_semanal" in due_tasks(st, c, c.now(), CFG)
    c.set(py(2026, 12, 14, 12, 10))   # si se perdieron corridas, igual sale ese día
    assert "calendario_semanal" in due_tasks(st, c, c.now(), CFG)
    mark_done(st, "calendario_semanal", "2026-12-14")
    assert "calendario_semanal" not in due_tasks(st, c, c.now(), CFG)
    c.set(py(2026, 12, 15, 9, 0))   # martes: no
    assert "calendario_semanal" not in due_tasks(st, c, c.now(), CFG)


def test_se_puede_apagar() -> None:
    c = FixedClock(py(2026, 12, 14, 9, 0))
    assert "calendario_semanal" not in due_tasks(State(), c, c.now(), {**CFG, "calendario_activo": False})


# ---- contenido ------------------------------------------------------------------------------
def test_semana_con_slots_series_y_efemerides(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 7, 45))   # lunes
    txt = calendario.build_calendar(ctx)
    assert "lunes 14/12 al domingo 20/12" in txt
    assert "LUNES 14/12 · HOY" in txt and "MARTES 15/12" in txt and "DOMINGO 20/12" in txt
    assert "09:00 Legionarios del finde" in txt
    assert "Números de la fecha" in txt                    # lunes, slot de las 14:00
    assert "¿Verdad o mentira?" in txt                     # martes y domingo
    assert "Tal día como hoy" in txt                       # jueves a sábado
    assert txt.count("El Inter de Porto Alegre sorprendió al Barcelona") == 1   # sin repetir la efeméride
    assert "Tope de hoy:" in txt and "esperando tu respuesta: 0 de 6" in txt
    assert calendario.LEYENDA in txt


def test_estado_de_las_piezas_de_hoy(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 12, 0))
    _job(ctx, "NEWS:1", "NOTICIA", "Fichaje bomba", state=JobState.RENDERED, approval="PENDING",
         approval_token="abcd1234", approval_sent_at=iso(ctx.now))
    _job(ctx, "NEWS:2", "NOTICIA", "Lesión de un crack", state=JobState.RENDERED, approval="APPROVED")
    _job(ctx, "NEWS:3", "NOTICIA", "Noticia vieja", state=JobState.RENDERED, approval="EXPIRED")
    _job(ctx, "NEWS:4", "NOTICIA", "No me gustó", state=JobState.RENDERED, approval="REJECTED")
    _job(ctx, "HIST:x", "HISTORIA_DATO", "El Maracanazo", state=JobState.DONE, data={"formato": "dato"})
    txt = calendario.build_calendar(ctx)
    assert "🕓 12:00 Noticia: Fichaje bomba · esperando tu respuesta #abcd" in txt
    assert "👍" in txt and "Lesión de un crack · aprobada, saliendo" in txt
    assert "⌛" in txt and "reabrir" in txt
    assert "No me gustó" not in txt                      # lo rechazado no es parte del plan
    assert "✅ 12:00 Dato curioso: El Maracanazo · publicada" in txt
    assert "esperando tu respuesta: 1 de 6" in txt


def test_slot_ya_generado_hoy_no_se_repite_como_planificado(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 12, 0))
    assert "09:00 Legionarios del finde" in calendario.build_calendar(ctx)
    mark_done(ctx.state, "legionarios", ctx.today_py)
    assert "09:00 Legionarios del finde" not in calendario.build_calendar(ctx).split("MARTES")[0]


def test_partidos_de_hoy_y_de_los_proximos_dias(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 8, 0))
    ctx.state.fixtures["1"] = FixtureState(
        league_id=1, league_name="Premier League", priority="high", kickoff_utc="2026-12-14T18:00:00Z",
        home="Brighton", away="Sunderland", date_py="2026-12-14", previa="PUBLISHED")
    ctx.state.fixtures["2"] = FixtureState(
        league_id=2, league_name="Serie A", priority="normal", kickoff_utc="2026-12-14T19:00:00Z",
        home="Genoa", away="Torino", date_py="2026-12-14")
    ctx.state.calendario_partidos = {"2026-12-16": [
        {"kick": "2026-12-16T21:00:00Z", "home": "Palmeiras", "away": "PSG", "league": "Copa Intercontinental",
         "important": True}]}
    txt = calendario.build_calendar(ctx)
    assert "⚽ 15:00 Partido: Brighton vs Sunderland (Premier League) · previa ✅ · resultado al terminar" in txt
    assert "1 más de ligas normales" in txt
    assert "⚽ 18:00 Partido: Palmeiras vs PSG (Copa Intercontinental) · previa ≈16:00" in txt


def test_efemerides_del_banco(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 7, 14, 9, 0))   # el 16-jul hay una efeméride (Maracanazo)
    txt = calendario.build_calendar(ctx)   # jueves: la serie «Tal día como hoy» ya la nombra y no se repite
    assert "Tal día como hoy: El Maracanazo" in txt and txt.count("El Maracanazo") == 1
    ctx.settings.raw["series"] = {"activa": False}   # sin la serie, la efeméride sale como línea propia
    assert "📅 Efeméride: El Maracanazo" in calendario.build_calendar(ctx)


def test_dia_sin_piezas_fijas_lo_dice(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 16, 9, 0))   # miércoles
    settings.raw["schedule"] = {**settings.section("schedule"), "historia_slots": [], "dato_slots": []}
    hoy = calendario.build_calendar(ctx).split("MIÉRCOLES 16/12 · HOY")[1].split("JUEVES")[0]
    assert "Sin piezas fijas" in hoy


def test_partir_en_mensajes_sin_cortar_dias() -> None:
    dias = "\n\n".join(f"DIA {i}\n" + "x" * 900 for i in range(10))
    partes = calendario.chunks(dias, limit=2000)
    assert len(partes) > 1 and all(len(p) <= 2000 for p in partes)
    assert "\n\n".join(partes) == dias


# ---- partidos futuros (API) -----------------------------------------------------------------
class FakeApi:
    def __init__(self) -> None:
        self.days: list[str] = []

    def fixtures_by_date(self, day: Any, tz: str) -> list[dict[str, Any]]:
        self.days.append(day.isoformat())
        if day.isoformat() != "2026-12-16":
            return []
        return [{"fixture": {"id": 9, "date": "2026-12-16T21:00:00+00:00", "status": {"short": "NS"}},
                 "league": {"id": 99999, "name": "Copa Intercontinental", "country": "World"},
                 "teams": {"home": {"id": 1, "name": "Palmeiras"}, "away": {"id": 2, "name": "PSG"}},
                 "goals": {"home": None, "away": None}}]


def test_refresh_partidos_guarda_solo_los_importantes(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 8, 0))
    ctx.api = FakeApi()   # type: ignore[assignment]
    n = calendario.refresh_partidos(ctx)
    assert n == 1 and len(ctx.api.days) == 6 and ctx.api.days[0] == "2026-12-15"   # type: ignore[attr-defined]
    rows = ctx.state.calendario_partidos["2026-12-16"]
    assert rows[0]["home"] == "Palmeiras" and rows[0]["important"] is True   # Palmeiras: club de legionarios
    assert "Palmeiras vs PSG" in calendario.build_calendar(ctx)


def test_poco_cupo_no_consulta(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 8, 0))
    ctx.api = FakeApi()   # type: ignore[assignment]
    ctx.state.daily.apifootball_remaining = 5
    assert calendario.refresh_partidos(ctx) == 0 and ctx.api.days == []   # type: ignore[attr-defined]


# ---- comando «calendario» -------------------------------------------------------------------
def test_reconoce_el_comando() -> None:
    for t in ("calendario", "Calendario!", "/calendario", "calendario semana", "plan de la semana",
              "calendario de posteo", "🗓️ calendario de posteo", "🗓 Calendario de posteo"):
        assert calendario.is_command(t), t
    for t in ("calendario de partidos de hoy", "agenda", ""):
        assert not calendario.is_command(t), t


@respx.mock
def test_comando_por_telegram_manda_el_calendario(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 15, 10, 0))
    ctx.settings.env.update({"TELEGRAM_BOT_TOKEN": "TGTOKEN99", "TELEGRAM_CHAT_ID": "4242"})
    ctx.notifier = Notifier("TGTOKEN99", "4242")
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 7, "message": {"message_id": 1, "chat": {"id": 4242}, "text": "calendario"}}]})
    sent = respx.post(f"{TG}/sendMessage").respond(json={"ok": True, "result": {"message_id": 5}})
    assert approvals.poll(ctx) == 0 and ctx.stats.get("calendario_ahora") is True
    app.take_pedidos(ctx)
    assert "calendario_ahora" not in ctx.stats and sent.call_count == 1
    body = json.loads(sent.calls.last.request.content)
    assert body["text"].startswith("🗓️ Calendario de contenido · martes 15/12 al lunes 21/12")


def test_envio_sin_telegram_usa_el_notificador(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 14, 8, 0))
    assert calendario.send(ctx) >= 1
    assert ctx.notifier.sent and ctx.notifier.sent[0][1].startswith("🗓️ Calendario de contenido")


def _en_cola(ctx: Context, key: str, pillar: str, prio: int, title: str, horas: float = 12) -> None:
    from datetime import timedelta
    ctx.state.queue.append(QueueItem(dedupe_key=key, pillar=pillar, priority_score=prio,  # type: ignore[arg-type]
                                     expires_at=iso(ctx.now + timedelta(hours=horas)) or "",
                                     candidate={"title": title, "data": {}}))


def test_cola_muestra_hora_estimada_en_vez_de_guiones(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 16, 15, 0))
    ctx.state.daily.published_count = 4
    ctx.state.daily.last_published_at = iso(py(2026, 12, 16, 14, 30))
    _en_cola(ctx, "NEWS:a", "NOTICIA", 80, "Cristiano lo va a conseguir")
    _en_cola(ctx, "NEWS:b", "NOTICIA", 90, "PSG conquista la Intercontinental")
    est = calendario.estimate_queue(ctx)
    assert est["NEWS:b"][0] == "≈15:15" and est["NEWS:a"][0] == "≈16:00"   # prioridad + cooldown de 45 min
    txt = calendario.build_calendar(ctx)
    assert "--:--" not in txt.split("MARTES")[0] and "sale ≈15:15" in txt


def test_cola_sin_cupo_o_de_noche_sale_a_la_manana(settings: Settings, tmp_path: Path) -> None:
    ctx = _ctx(settings, tmp_path, py(2026, 12, 16, 23, 0))   # fuera del horario 08-22
    _en_cola(ctx, "NEWS:a", "NOTICIA", 80, "Noticia normal")
    _en_cola(ctx, "NEWS:b", "NOTICIA", 92, "Bomba", horas=3)
    est = calendario.estimate_queue(ctx)
    assert est["NEWS:b"][0] == "≈23:00"      # prioridad >= 85: sale también de noche (tras tu ✅)
    assert est["NEWS:a"][0] == "≈08:00" and "mañana" in est["NEWS:a"][1]


def test_monitor_da_de_baja_la_nota_policial_de_la_cola(ctx: Context) -> None:
    from bot.pillars import monitor as pillar
    _en_cola_ctx = QueueItem(dedupe_key="MONITOR:nacional:fichajes:20261216", pillar="HISTORIA_DATO", priority_score=62,
                             expires_at=iso(ctx.now + __import__("datetime").timedelta(hours=5)) or "",
                             candidate={"title": "AUDIO: Piquetes tras temporal: Policía Nacional promete",
                                        "data": {"tema": "AUDIO: Piquetes tras temporal: Policía Nacional promete refuerzo",
                                                 "facts": ["En Nacional priorizan refuerzos paraguayos (D10)"]}})
    bueno = QueueItem(dedupe_key="MONITOR:olimpia:fichajes:20261216", pillar="HISTORIA_DATO", priority_score=62,
                      expires_at=_en_cola_ctx.expires_at,
                      candidate={"title": "Olimpia cierra al delantero", "data": {"tema": "Olimpia: fichaje", "facts": []}})
    ctx.state.queue = [_en_cola_ctx, bueno]
    assert pillar.purgar_ruido(ctx) == 1
    assert [q.dedupe_key for q in ctx.state.queue] == ["MONITOR:olimpia:fichajes:20261216"]
    assert ctx.state.daily.discarded[-1]["key"].startswith("MONITOR:nacional")
