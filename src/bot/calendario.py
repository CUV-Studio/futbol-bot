"""Calendario editorial de la semana: qué sale, qué día y a qué hora (hora PY), y en qué estado está cada pieza.

Se manda solo cada lunes por Telegram (schedule.calendario_*) y a pedido con el mensaje «calendario».
No inventa nada: junta lo que el bot ya sabe.
- Slots fijos del bot (schedule.*): historias, datos curiosos, relatos, legionarios del lunes y las series de la
  semana (settings.series.calendario).
- Partidos de prioridad alta o con paraguayos (previa y resultado salen solos alrededor del partido): los de hoy
  salen del estado; los de los próximos días se consultan al armar el calendario del lunes (state.calendario_partidos).
- Efemérides del banco (historias.yaml / curiosidades.yaml con `on_this_day`).
- Piezas reales de hoy: publicadas, aprobadas, esperando ✅/❌, vencidas o en cola.
Las noticias y las alertas de mercado no tienen hora fija: salen cuando aparecen (monitoreo, noticias fuertes).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .clock import parse_iso
from .context import Context
from .pillars import relatos, series
from .state.models import TERMINAL, Job

log = logging.getLogger(__name__)

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
BUTTON = "🗓️ calendario de posteo"   # botón fijo del teclado de Telegram
CMDS = {"calendario", "calendario de posteo", "calendario de posteos", "calendario posteo", "calendario semana", "calendario de la semana", "calendario de contenido",
        "plan de la semana", "contenido de la semana"}
PILLAR_LABELS = {"NOTICIA": "Noticia", "PREVIA": "Previa", "POST_PARTIDO": "Resultado", "AGENDA": "Agenda del día",
                 "JORNADA": "Jornada", "LEGIONARIOS": "Legionarios del finde", "HISTORIA_DATO": "Historia"}
LEYENDA = "✅ publicada · 👍 aprobada · 🕓 esperando tu ✅/❌ · 📥 en cola · ⌛ venció · ▫️ planificada"
MAX_CHARS = 3800


def is_command(text: str) -> bool:
    t = (text or "").lower().replace("🗓️", "").replace("🗓", "").replace("\ufe0f", "")
    return t.strip(" /.!¡¿?") in CMDS


@dataclass
class Entry:
    day: date
    hhmm: str
    label: str
    detail: str = ""
    icon: str = "▫️"

    def line(self) -> str:
        return f"{self.icon} {self.hhmm} {self.label}" + (f": {self.detail}" if self.detail else "")


def _cfg(ctx: Context) -> dict[str, Any]:
    return ctx.settings.section("calendario")


def _hhmm_local(ctx: Context, value: str | None) -> str:
    dt = parse_iso(value)
    return ctx.clock.to_local(dt).strftime("%H:%M") if dt else "--:--"


def week_start(today: date) -> date:
    return today - timedelta(days=today.weekday())


def estimate_queue(ctx: Context) -> dict[str, tuple[str, str]]:
    """Hora estimada de salida de cada pieza en cola: {dedupe_key: ("HH:MM", texto)}.

    Imita al planificador (prioridad, cooldown entre piezas, horario activo, tope diario). Es una estimación: antes de
    publicarse, la pieza todavía pasa por tu ✅/❌ en Telegram."""
    from .insights import effective_cap
    cfg = dict(ctx.settings.section("planner"))
    cooldown = timedelta(minutes=float(cfg.get("cooldown_minutes", 45)))
    active = cfg.get("active_hours_py")
    off_min = int(cfg.get("off_hours_min_priority", 85))
    cap = effective_cap(ctx, cfg)
    count = ctx.state.daily.published_count
    last = parse_iso(ctx.state.daily.last_published_at)
    t = max(ctx.now, last + cooldown) if last else ctx.now
    today = ctx.clock.today_local()
    out: dict[str, tuple[str, str]] = {}
    items = [i for i in ctx.state.queue if (e := parse_iso(i.expires_at)) is not None and e > ctx.now]
    for item in sorted(items, key=lambda i: -i.priority_score):
        local = ctx.clock.to_local(t)
        slot = t
        if active and len(active) == 2 and item.priority_score < off_min:
            start, end = int(active[0]), int(active[1])
            if local.hour < start:
                slot = ctx.clock.local_at(local.date(), f"{start:02d}:00")
            elif local.hour >= end:
                slot = ctx.clock.local_at(local.date() + timedelta(days=1), f"{start:02d}:00")
        if count >= cap:   # tope diario: mañana desde que abre el horario
            nxt = ctx.clock.local_at(today + timedelta(days=1), f"{int(active[0]) if active else 8:02d}:00")
            slot = max(slot, nxt)
        exp = parse_iso(item.expires_at)
        local_slot = ctx.clock.to_local(slot)
        if exp is not None and slot >= exp:
            out[item.dedupe_key] = ("--:--", "en cola, vence antes de su turno")
            continue
        manana = local_slot.date() > today
        hh = local_slot.strftime("%H:%M")
        out[item.dedupe_key] = (f"≈{hh}", ("mañana " if manana else "") + "en cola: sale ≈" + hh
                                + " si hay cupo (antes te pide ✅)")
        t = max(t, slot) + cooldown
        count += 1
    return out


# ---- lo que ya existe hoy (piezas reales) ---------------------------------------------------
def _job_label(job: Job) -> str:
    d = job.data or {}
    if job.pillar == "HISTORIA_DATO":
        if d.get("serie") in series.ETIQUETAS and d.get("formato") != "relato":
            base = series.ETIQUETAS[str(d["serie"])]
        elif d.get("formato") == "relato":
            base = "Relato"
        elif d.get("formato") == "dato":
            base = "Dato curioso"
        else:
            base = "Historia"
    else:
        base = str(d.get("etiqueta") or PILLAR_LABELS.get(str(job.pillar), str(job.pillar)))
    return base + (" (pedido)" if d.get("pedido") else "")


def _job_status(job: Job) -> tuple[str, str]:
    """(ícono, texto de estado) de una pieza real."""
    from .notify.approvals import code
    if job.state.value == "DONE":
        return "✅", "publicada"
    if job.state in TERMINAL:
        return "⚠️", "falló"
    if job.approval == "PENDING":
        return "🕓", f"esperando tu respuesta #{code(job)}"
    if job.approval == "APPROVED":
        return "👍", "aprobada, saliendo"
    if job.approval == "EXPIRED":
        return "⌛", "venció sin respuesta (escribí «reabrir»)"
    if job.approval == "REJECTED":
        return "❌", "rechazada"
    return "📥", "preparándose"


def real_entries_today(ctx: Context) -> list[Entry]:
    today = ctx.clock.today_local()
    out: list[Entry] = []
    seen: set[str] = set()
    for job in ctx.state.jobs.values():
        stamp = job.approval_sent_at or job.created_at
        t = parse_iso(stamp)
        if t is None:
            continue
        pending = job.approval in ("PENDING", "APPROVED") and job.state not in TERMINAL
        if ctx.clock.to_local(t).date() != today and not pending:
            continue
        if job.approval == "REJECTED":
            continue   # lo que rechazaste no es parte del plan
        icon, status = _job_status(job)
        when = _hhmm_local(ctx, stamp if job.state.value != "DONE" else job.updated_at)
        out.append(Entry(today, when, _job_label(job), f"{job.title[:60]} · {status}".strip(" ·"), icon))
        seen.add(job.dedupe_key)
    for rec in ctx.store.read_published():
        t = parse_iso(rec.get("published_at"))
        if t is None or ctx.clock.to_local(t).date() != today or rec.get("dedupe_key") in seen:
            continue
        out.append(Entry(today, ctx.clock.to_local(t).strftime("%H:%M"),
                         PILLAR_LABELS.get(str(rec.get("pillar")), str(rec.get("pillar"))),
                         f"{str(rec.get('title', ''))[:60]} · publicada", "✅"))
    estimates = estimate_queue(ctx)
    for item in sorted(ctx.state.queue, key=lambda i: -i.priority_score):
        exp = parse_iso(item.expires_at)
        if exp is None or exp <= ctx.now or item.dedupe_key in seen:
            continue
        cand = item.candidate or {}
        when, texto = estimates.get(item.dedupe_key, ("--:--", "en cola"))
        out.append(Entry(today, when, PILLAR_LABELS.get(str(item.pillar), str(item.pillar)),
                         f"{str(cand.get('title', ''))[:60]} · {texto}".strip(), "📥"))
    return out


# ---- lo planificado -------------------------------------------------------------------------
def efemerides(ctx: Context, day: date) -> list[str]:
    mmdd = day.strftime("%m-%d")
    return [str(h.get("title", "")) for h in ctx.settings.historias
            if h.get("verified") and h.get("facts") and h.get("on_this_day") == mmdd and h.get("title")]


def _done_today(ctx: Context, name: str, day: date) -> bool:
    t = ctx.state.tasks.get(name)
    return day == ctx.clock.today_local() and t is not None and t.last_done_date_py == ctx.today_py


def _relato_titles(ctx: Context) -> dict[tuple[date, str], str]:
    try:
        return {(d, h): str(r.get("title", "")) for d, h, r in relatos.upcoming(ctx, 20)}
    except Exception:  # noqa: BLE001 - el calendario sale igual sin los títulos
        log.exception("calendario: no pude listar los relatos")
        return {}


def planned_slots(ctx: Context, day: date) -> list[Entry]:
    sched = ctx.settings.section("schedule")
    wd = day.weekday()
    out: list[Entry] = []
    efe = efemerides(ctx, day)

    def serie_entry(slot: str, name: str, default_label: str) -> None:
        if _done_today(ctx, name, day):
            return   # ya se generó: aparece como pieza real
        serie = series.serie_en_dia(ctx, name, wd)
        label = series.ETIQUETAS[serie] if serie else default_label
        detail = ""
        if serie == "tal_dia_como_hoy":
            detail = efe[0] if efe else "efeméride del banco"
        elif serie == "numeros_de_la_fecha":
            detail = "cifras del fin de semana (si hay resultados cargados)"
        elif serie == "verdad_o_mentira":
            detail = "afirmación del banco de curiosidades"
        out.append(Entry(day, slot, label, detail))

    rep = str(relatos.cfg(ctx).get("reemplaza_slot") or "")
    for slot in sched.get("historia_slots", ["11:00", "17:00"]) or []:
        if rep == slot and relatos.is_relato_day(ctx, day):
            continue   # ese día el relato ocupa el lugar de la historia
        serie_entry(slot, f"historia_{slot.split(':')[0]}", "Historia")
    for slot in sched.get("dato_slots", ["14:00"]) or []:
        serie_entry(slot, f"dato_{slot.split(':')[0]}", "Dato curioso")
    titles = _relato_titles(ctx)
    for dia, hora in relatos.slots(ctx):
        if dia == wd and not relatos.skip_day(ctx, day) and not _done_today(ctx, relatos.task_name(dia, hora), day):
            out.append(Entry(day, hora, "Relato", titles.get((day, hora), "historia larga del banco")))
    if wd == int(sched.get("legionarios_weekday", 0)) and not _done_today(ctx, "legionarios", day):
        out.append(Entry(day, str(sched.get("legionarios_at", "09:00")), "Legionarios del finde",
                         "cómo les fue a los paraguayos en el exterior"))
    return out


def _fixture_entries(ctx: Context, day: date) -> list[Entry]:
    tz = ZoneInfo(ctx.settings.timezone)
    pcfg = ctx.settings.section("previa")
    before = int(pcfg.get("due_minutes_before", 120))
    out: list[Entry] = []
    normales = 0
    rows: list[dict[str, Any]] = []
    if day == ctx.clock.today_local():
        for f in ctx.state.fixtures.values():
            if f.date_py == day.isoformat():
                rows.append({"kick": f.kickoff_utc, "home": f.home, "away": f.away, "league": f.league_name,
                             "important": f.priority == "high" or f.paraguayo, "previa": f.previa, "post": f.post})
    else:
        rows = list((ctx.state.calendario_partidos or {}).get(day.isoformat(), []))
    for r in sorted(rows, key=lambda x: str(x.get("kick", ""))):
        if not r.get("important"):
            normales += 1
            continue
        kick = parse_iso(r.get("kick"))
        if kick is None:
            continue
        local = kick.astimezone(tz)
        previa = local - timedelta(minutes=before)
        marks = []
        if r.get("previa") == "PUBLISHED":
            marks.append("previa ✅")
        else:
            marks.append(f"previa ≈{previa.strftime('%H:%M')}")
        marks.append("resultado ✅" if r.get("post") == "PUBLISHED" else "resultado al terminar")
        out.append(Entry(day, local.strftime("%H:%M"), "Partido",
                         f"{r.get('home')} vs {r.get('away')} ({r.get('league')}) · {' · '.join(marks)}", "⚽"))
    if normales:
        out.append(Entry(day, "--:--", "Otros partidos", f"{normales} más de ligas normales (entran en jornada/agenda)", "⚽"))
    return out


# ---- partidos de los próximos días (una consulta por día, solo en el armado del lunes) -------------------
def refresh_partidos(ctx: Context) -> int:
    """Guarda en state.calendario_partidos los partidos importantes de los próximos días. Devuelve cuántos."""
    days = int(_cfg(ctx).get("partidos_proximos_dias", 6))
    if ctx.api is None or days <= 0:
        return 0
    from .pillars.previa import _priority, has_paraguayo
    from .sources.apifootball import normalize_fixture
    remaining = ctx.state.daily.apifootball_remaining
    if remaining is not None and remaining < int(_cfg(ctx).get("cupo_minimo_api", 30)):
        log.info("calendario: poco cupo de API (%s), sin consultar partidos futuros", remaining)
        return 0
    tz = ZoneInfo(ctx.settings.timezone)
    today = ctx.clock.today_local()
    cache: dict[str, list[dict[str, Any]]] = {}
    total = 0
    for i in range(1, days + 1):
        day = today + timedelta(days=i)
        try:
            raw = ctx.api.fixtures_by_date(day, ctx.settings.timezone)
        except Exception as exc:  # noqa: BLE001 - un día que falla no tumba el calendario
            log.warning("calendario: partidos de %s no disponibles (%s)", day, type(exc).__name__)
            continue
        rows = []
        for r in raw:
            data = normalize_fixture(r, tz)
            prio = _priority(ctx, data)
            if prio is None:
                continue
            rows.append({"kick": str(data["kickoff_utc"]), "home": str(data["home"]["name"]),
                         "away": str(data["away"]["name"]), "league": str(data["league"]["name"]),
                         "important": prio == "high" or has_paraguayo(ctx, data)})
        cache[day.isoformat()] = rows
        total += len(rows)
    ctx.state.calendario_partidos = cache
    return total


# ---- armado del texto -----------------------------------------------------------------------
def build_entries(ctx: Context, start: date, days: int = 7) -> dict[date, list[Entry]]:
    today = ctx.clock.today_local()
    out: dict[date, list[Entry]] = {}
    real = real_entries_today(ctx)
    for i in range(days):
        day = start + timedelta(days=i)
        entries: list[Entry] = []
        if day == today:
            entries += real
        if day >= today:
            entries += planned_slots(ctx, day) + _fixture_entries(ctx, day)
        out[day] = sorted(entries, key=lambda e: (e.hhmm.replace("--:--", "99:99"), e.label))
    return out


def build_calendar(ctx: Context, start: date | None = None, days: int = 7) -> str:
    today = ctx.clock.today_local()
    start = start or today
    end = start + timedelta(days=days - 1)
    plan = build_entries(ctx, start, days)
    lines = [f"🗓️ Calendario de contenido · {DIAS[start.weekday()]} {start.strftime('%d/%m')} al "
             f"{DIAS[end.weekday()]} {end.strftime('%d/%m')} (hora PY)", ""]
    for day, entries in plan.items():
        head = f"{DIAS[day.weekday()].upper()} {day.strftime('%d/%m')}" + (" · HOY" if day == today else "")
        lines.append(head)
        if day < today:
            lines.append("  (ya pasó)")
        for e in entries:
            lines.append("  " + e.line())
        for t in efemerides(ctx, day):
            if not any(t in e.detail for e in entries):   # si "Tal día como hoy" ya la nombra, no se repite
                lines.append(f"  📅 Efeméride: {t}")
        if not entries:
            lines.append("  Sin piezas fijas: salen noticias y resultados cuando aparecen.")
        lines.append("")
    lines += footer(ctx)
    return "\n".join(lines).strip()


def footer(ctx: Context) -> list[str]:
    from .insights import effective_cap
    from .notify import approvals
    cap = effective_cap(ctx, dict(ctx.settings.section("planner")))
    pend = approvals.pending_jobs(ctx)
    maxp = int(ctx.settings.section("approval").get("max_pending", 4))
    out = [LEYENDA,
           f"Tope de hoy: {cap} publicaciones · esperando tu respuesta: {len(pend)} de {maxp} posibles.",
           "Las noticias fuertes y las alertas de mercado no tienen hora fija: salen cuando aparecen "
           "(el monitoreo mira 08:00, 13:00 y 19:00).",
           "Los partidos de los próximos días se actualizan cada lunes; los de hoy, cada mañana. "
           "Escribí «calendario» cuando quieras verlo de nuevo."]
    return out


def chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Parte el texto en mensajes de Telegram sin cortar un día por la mitad."""
    parts: list[str] = []
    cur = ""
    for block in text.split("\n\n"):
        piece = block if not cur else cur + "\n\n" + block
        if len(piece) <= limit:
            cur = piece
            continue
        if cur:
            parts.append(cur)
        cur = block[:limit]
    if cur:
        parts.append(cur)
    return parts


def send(ctx: Context) -> int:
    """Manda el calendario por Telegram (con el teclado de aprobación si hay piezas esperando). Devuelve cuántos
    mensajes salieron."""
    from .pillars import pedido
    parts = chunks(build_calendar(ctx))
    for part in parts:
        pedido._send(ctx, part, markup=pedido._keyboard(ctx))
    return len(parts)
