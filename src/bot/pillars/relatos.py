"""Relatos: carruseles largos que cuentan una historia (crisis de clubes, ligas que perdieron brillo, ascenso y
caída, casi fichajes, leyendas, hazañas). Banco curado en config/relatos.yaml, con fuente por cada dato.

El bot no navega la web: solo usa los datos del banco. Por defecto el texto se arma con plantilla (gratis, sin
IA y sin riesgo de invento); con `relatos.redactar_con_ia: true` lo redacta la IA con el validador de números y
nombres. Siempre pide aprobación ✅/❌ por Telegram (nunca entra en la aprobación automática).

Calendario: `schedule.relato_slots` (día de la semana + hora PY). El día que sale un relato se saltea el slot de
historia de `relatos.reemplaza_slot` (17:00) para no sumar piezas al día.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlparse

from ..context import Context
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)

PREFIX = "RELATO:"
SERIES = {
    "crisis": "Crisis",
    "liga": "Ligas en caída",
    "ascenso_caida": "Ascenso y caída",
    "casi": "Casi fichó",
    "leyenda": "Leyendas",
    "hazana": "Hazañas",
}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MIN_FACTS, MAX_FACTS = 3, 6
TRIGGER_RE = re.compile(r"^\s*/?historia(?:@\w+)?\s*[:\-–]\s*", re.I)
LISTA_RE = re.compile(r"^\s*/?(historias|relatos|pr[oó]ximas historias)(?:@\w+)?\s*[?.!]*\s*$", re.I)


# ---- banco ----------------------------------------------------------------------------------
def cfg(ctx: Context) -> dict[str, Any]:
    return dict(ctx.settings.section("relatos") or {})


def bank(ctx: Context) -> list[dict[str, Any]]:
    return list(getattr(ctx.settings, "relatos", []) or [])


def problems(r: dict[str, Any]) -> list[str]:
    """Lo que impide publicar un relato (vacío = está listo). También lo usan los tests del banco."""
    out: list[str] = []
    facts = r.get("facts") or []
    if not r.get("topic_key") or not r.get("title"):
        out.append("falta topic_key o title")
    if str(r.get("serie", "")) not in SERIES:
        out.append(f"serie desconocida: {r.get('serie')!r}")
    if not MIN_FACTS <= len(facts) <= MAX_FACTS:
        out.append(f"tiene {len(facts)} datos (van de {MIN_FACTS} a {MAX_FACTS})")
    for i, f in enumerate(facts, 1):
        if not isinstance(f, dict) or not f.get("texto") or not f.get("fuente"):
            out.append(f"dato {i}: falta texto o fuente")
            continue
        if len(str(f["texto"]).split()) > 25:
            out.append(f"dato {i}: más de 25 palabras")
        if len(str(f.get("titulo", ""))) > 60:
            out.append(f"dato {i}: título de más de 60 caracteres")
    if len(str(r.get("title", ""))) > 60:
        out.append("título de más de 60 caracteres")
    if not r.get("pregunta"):
        out.append("falta la pregunta final")
    return out


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def available(ctx: Context, today: date, *, used: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Relatos que pueden salir hoy, en orden de salida."""
    c = cfg(ctx)
    used = ctx.state.topics if used is None else used
    block = int(c.get("topic_block_days", 365))
    out = []
    for r in bank(ctx):
        if not r.get("verified") or problems(r):
            continue
        hasta = _date(r.get("vigente_hasta"))
        if hasta is not None and today > hasta:
            continue
        last = _date(used.get(str(r["topic_key"])))
        if last is not None and (today - last).days < block:
            continue
        out.append(r)
    # prioridad explícita primero; después los que vencen antes; después el orden del archivo
    order = {id(r): i for i, r in enumerate(out)}
    out.sort(key=lambda r: (int(r.get("prioridad") or 999), str(r.get("vigente_hasta") or "9999"), order[id(r)]))
    return out


def pick(ctx: Context) -> dict[str, Any] | None:
    options = [r for r in available(ctx, ctx.clock.today_local())
               if f"{PREFIX}{r['topic_key']}:{ctx.today_py}" not in ctx.state.jobs]
    return options[0] if options else None


# ---- calendario -----------------------------------------------------------------------------
def slots(ctx_or_cfg: Any) -> list[tuple[int, str]]:
    """[(día de la semana 0=lunes, "HH:MM"), …] desde schedule.relato_slots."""
    sched = ctx_or_cfg if isinstance(ctx_or_cfg, dict) else ctx_or_cfg.settings.section("schedule")
    out = []
    for s in sched.get("relato_slots", []) or []:
        try:
            out.append((int(s["dia"]), str(s["hora"])))
        except (KeyError, TypeError, ValueError):
            log.warning("relato_slots: entrada inválida %r", s)
    return out


def task_name(dia: int, hora: str) -> str:
    return f"relato_{dia}_{hora.split(':')[0]}"


def skip_day(ctx: Context, day: date) -> bool:
    return day.isoformat() in {str(d) for d in cfg(ctx).get("saltar_fechas", []) or []}


def is_relato_day(ctx: Context, day: date) -> bool:
    return not skip_day(ctx, day) and any(d == day.weekday() for d, _ in slots(ctx))


def replaces_slot(ctx: Context, slot_hhmm: str) -> bool:
    """True si hoy hay relato y este slot de historia se saltea para no sumar piezas al día."""
    rep = str(cfg(ctx).get("reemplaza_slot") or "")
    return bool(rep) and rep == slot_hhmm and is_relato_day(ctx, ctx.clock.today_local())


def upcoming(ctx: Context, n: int = 6) -> list[tuple[date, str, dict[str, Any]]]:
    """Próximos relatos programados si se aprueban todos (para 'historias' por Telegram y el resumen)."""
    today = ctx.clock.today_local()
    used = dict(ctx.state.topics)
    sl = slots(ctx)
    out: list[tuple[date, str, dict[str, Any]]] = []
    now_hhmm = ctx.clock.to_local(ctx.now).strftime("%H:%M")
    for i in range(0, 120):
        day = today + timedelta(days=i)
        if skip_day(ctx, day):
            continue
        for d, hora in sl:
            if d != day.weekday():
                continue
            if i == 0:
                t = ctx.state.tasks.get(task_name(d, hora))
                if hora < now_hhmm or (t is not None and t.last_done_date_py == ctx.today_py):
                    continue
            opts = available(ctx, day, used=used)
            if not opts:
                return out
            r = opts[0]
            used[str(r["topic_key"])] = day.isoformat()
            out.append((day, hora, r))
            if len(out) >= n:
                return out
    return out


# ---- candidato ------------------------------------------------------------------------------
def _source_name(f: dict[str, Any]) -> str:
    name = str(f.get("fuente") or "").split("(")[0].strip()
    if name:
        return name
    host = urlparse(str(f.get("url") or "")).netloc
    return host.removeprefix("www.")


def sources(r: dict[str, Any]) -> str:
    seen: list[str] = []
    for f in r.get("facts") or []:
        for part in _source_name(f).split(";"):
            part = part.strip()
            if part and part not in seen:
                seen.append(part)
    return ", ".join(seen)


def build_candidate(ctx: Context, r: dict[str, Any], slot_hhmm: str) -> Candidate:
    c = cfg(ctx)
    facts = list(r["facts"])
    start = ctx.clock.local_at(ctx.clock.today_local(), slot_hhmm)
    expires = start + timedelta(minutes=int(ctx.settings.get("schedule", "relato_window_minutes", 180)))
    serie = str(r.get("serie"))
    fecha = _date(r.get("fecha_datos"))
    return Candidate(
        dedupe_key=f"{PREFIX}{r['topic_key']}:{ctx.today_py}",
        pillar="HISTORIA_DATO",
        priority_score=int(c.get("priority", 45)),
        expires_at=expires,
        title=str(r["title"]),
        topic_key=str(r["topic_key"]),
        entity=r.get("entity"),
        template="historia",
        data={
            "formato": "relato", "serie": serie, "serie_label": SERIES.get(serie, "Historias"),
            "tema": r["title"], "gancho": r.get("gancho") or "", "pregunta": r.get("pregunta") or "",
            "facts": [str(f["texto"]) for f in facts],
            "titulos": [str(f.get("titulo") or "") for f in facts],
            "fuente": sources(r), "urls": [str(f.get("url") or "") for f in facts],
            "fecha_datos": fecha.strftime("%d/%m/%Y") if fecha and r.get("vigente_hasta") else "",
            "foto": r.get("foto"), "equipo": r.get("equipo"), "equipos": list(r.get("equipos") or []),
            "entity": r.get("entity"),
            "fondos": list(r.get("fondos") or []), "topic_key": str(r["topic_key"]),
        },
        n_slides=len(facts) + 2,
    )


def relato_candidate(ctx: Context, slot_hhmm: str) -> int:
    r = pick(ctx)
    if r is None:
        ctx.notifier.send("WARN", "El banco config/relatos.yaml no tiene relatos disponibles: pedile a Claude que "
                          "investigue nuevos (por Telegram: «historia: tema»).",
                          state=ctx.state, alert_key="banco_agotado_relato", now=ctx.now)
        return 0
    log.info("relato programado: %s (%s)", r["topic_key"], slot_hhmm)
    return 1 if enqueue(ctx, build_candidate(ctx, r, slot_hhmm)) else 0


def use_template(ctx: Context) -> bool:
    return not bool(cfg(ctx).get("redactar_con_ia", False))


# ---- Telegram: "historias" e "historia: tema" -----------------------------------------------
def is_command(text: str) -> bool:
    return bool(TRIGGER_RE.match(text or "") or LISTA_RE.match(text or ""))


def listado(ctx: Context) -> str:
    prox = upcoming(ctx, 6)
    listos = available(ctx, ctx.clock.today_local())
    if not prox:
        return ("📚 No hay relatos listos en el banco. Mandame «historia: tema» y queda anotado para investigarlo "
                "con fuentes.")
    lines = [f"• {DIAS[d.weekday()]} {d.strftime('%d/%m')} {h} · {SERIES.get(str(r.get('serie')), '')}: {r['title']}"
             for d, h, r in prox]
    return (f"📚 Relatos listos en el banco: {len(listos)}.\nPróximos (si los aprobás):\n" + "\n".join(lines)
            + "\n\nPara sumar uno: «historia: tema» (lo investigo con fuentes) o «historia: tema | dato | dato | dato» "
              "(con tus datos sale como pedido).")


def handle_command(ctx: Context, text: str) -> tuple[str, dict[str, str] | None]:
    """Devuelve (respuesta, pedido). pedido != None: el editor pasó datos y se arma ya como pedido."""
    if LISTA_RE.match(text or ""):
        return listado(ctx), None
    body = TRIGGER_RE.sub("", text or "", count=1)
    parts = [p.strip(" •-\t") for p in re.split(r"[\n|]", body) if p.strip(" •-\t")]
    if not parts:
        return ("Escribime el tema así: «historia: Crisis del Manchester United». Si tenés los datos: "
                "«historia: tema | dato 1 | dato 2 | dato 3».", None)
    tema, datos = parts[0][:90], parts[1:]
    if len(datos) >= 3:
        return "", {"tema": tema, "texto": " | ".join(datos), "formato": "carrusel", "etiqueta": "Historias"}
    url = open_research_issue(ctx, tema, datos)
    where = f"Quedó anotado como tarea: {url}" if url else "Quedó anotado (no pude crear la tarea en GitHub)."
    return (f"🔎 «{tema}»: {where}\nAvisale a Claude en el proyecto para que lo investigue con fuentes (fecha, cifra "
            "y fuente por dato, sin rumores). Cuando entre al banco te llega para aprobar con ✅/❌ en su día.", None)


def open_research_issue(ctx: Context, tema: str, datos: list[str]) -> str:
    repo = ctx.settings.env.get("GITHUB_REPOSITORY", "")
    token = ctx.settings.secret("GITHUB_TOKEN")
    if not repo or not token:
        return ""
    body = "\n".join([
        "Historia pedida por el editor por Telegram para el banco de relatos (config/relatos.yaml).", "",
        f"**Tema:** {tema}",
        f"**Pistas que dio:** {' | '.join(datos) if datos else '(ninguna)'}", "",
        "Cómo investigarla: seguir docs/RELATOS.md. De 3 a 6 datos verificables (fecha, cifra, nombre), cada uno con "
        "`fuente` y `url`; nada de rumores ni acusaciones sin sentencia firme; lo dudoso va en `no_confirmado`. "
        "Agregarla con un PR al banco y avisar en qué fecha sale.",
    ])
    try:
        r = ctx.notifier.client.post(f"https://api.github.com/repos/{repo}/issues",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Accept": "application/vnd.github+json"},
                                     json={"title": f"Investigar historia: {tema}"[:120], "body": body,
                                           "labels": ["investigar", "historia"]})
        if r.status_code == 201:
            return str((r.json() or {}).get("html_url", ""))
        log.warning("no se pudo crear el issue de historia: HTTP %s", r.status_code)
    except Exception as exc:  # noqa: BLE001
        log.warning("no se pudo crear el issue de historia: %s", type(exc).__name__)
    return ""

