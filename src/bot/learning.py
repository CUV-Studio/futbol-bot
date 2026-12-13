"""Aprender de los rechazos de Telegram (además de las fotos, que ya aprende media/feedback.py).

Cada ✅/❌ queda anotado (State.aprendizaje["decisiones"], últimas 200) con su tipo, entidades, fuentes y motivo:
- Motivo "tema": el tema no interesa. Las entidades (clubes, jugadores) y los medios con varios rechazos por tema y
  pocas aprobaciones dejan de entrar en noticias; la historia rechazada no vuelve a proponerse en 180 días.
- Motivo "texto": la redacción no gustó. Las notas que escribís al rechazar ("❌ #abcd texto: muy largo", o
  respondiendo a la pieza rechazada) se suman como correcciones a las instrucciones del redactor.
- "foto" y "diseño" los usa el aprendizaje de imágenes; acá no cuentan contra el tema.
Todo es reversible: con "olvidar rechazos" por Telegram se borra lo aprendido.
"""

from __future__ import annotations

import logging
import unicodedata
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .clock import iso

if TYPE_CHECKING:
    from .context import Context

log = logging.getLogger(__name__)

MAX_DECISIONES = 200


def _norm(name: str) -> str:
    t = unicodedata.normalize("NFKD", str(name).lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def cfg(ctx: Context) -> dict[str, Any]:
    return dict(ctx.settings.section("aprendizaje") or {})


def store(ctx: Context) -> dict[str, Any]:
    st = ctx.state.aprendizaje
    st.setdefault("decisiones", [])
    return st


def _entities(job: Any) -> list[str]:
    d = job.data or {}
    ents = [str(e) for e in d.get("entidades", []) or []]
    if d.get("entity"):
        ents.append(str(d["entity"]))
    return [e for e in dict.fromkeys(_norm(e) for e in ents) if e]


def sync(ctx: Context) -> None:
    """Anota las decisiones nuevas y actualiza motivo/nota de las ya anotadas. Idempotente."""
    rows: list[dict[str, Any]] = store(ctx)["decisiones"]
    by_key = {r["key"]: r for r in rows}
    for job in ctx.state.jobs.values():
        if job.approval not in ("APPROVED", "REJECTED") or not job.approval_decided_at:
            continue
        if str(job.approval_decided_at) <= str(store(ctx).get("olvidado_at", "")):
            continue
        d = job.data or {}
        row = by_key.get(job.dedupe_key)
        if row is None:
            row = {"key": job.dedupe_key, "pilar": job.pillar, "titulo": job.title[:80],
                   "r": "ok" if job.approval == "APPROVED" else "no", "at": job.approval_decided_at,
                   "ents": _entities(job), "feeds": [str(f) for f in d.get("fuentes", []) or []],
                   "topic": str(job.topic_key or d.get("topic_key") or ""), "motivo": "", "nota": ""}
            rows.append(row)
            by_key[job.dedupe_key] = row
        row["motivo"] = str(getattr(job, "reject_reason", "") or row.get("motivo", ""))
        row["nota"] = str(getattr(job, "reject_note", "") or row.get("nota", ""))
        if row["r"] == "no" and row["motivo"] == "tema" and row["topic"] and not row.get("bloqueado"):
            # la historia rechazada por el tema no vuelve en ~180 días (historia.py bloquea topic_block_days)
            extra = int(cfg(ctx).get("bloqueo_tema_dias", 180)) - int(ctx.settings.get("historia", "topic_block_days", 60))
            ctx.state.topics[row["topic"]] = (ctx.clock.today_local() + timedelta(days=max(0, extra))).isoformat()
            row["bloqueado"] = True
    rows.sort(key=lambda r: str(r.get("at", "")))
    del rows[:-MAX_DECISIONES]


def _tally(rows: list[dict[str, Any]], field: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        for v in r.get(field, []) or []:
            t = out.setdefault(v, {"ok": 0, "tema": 0})
            if r.get("r") == "ok":
                t["ok"] += 1
            elif r.get("motivo") == "tema":
                t["tema"] += 1
    return out


def avoided_entities(ctx: Context) -> set[str]:
    """Entidades con al menos `min_rechazos_tema` rechazos por tema y más rechazos que el doble de aprobaciones."""
    n = int(cfg(ctx).get("min_rechazos_tema", 2))
    return {e for e, t in _tally(store(ctx)["decisiones"], "ents").items() if t["tema"] >= n and t["tema"] > 2 * t["ok"]}


def feed_penalty(ctx: Context, feeds: list[str]) -> int:
    """Puntos a restar a una noticia por venir de un medio cuyas noticias rechazás seguido por el tema."""
    c = cfg(ctx)
    tally = _tally(store(ctx)["decisiones"], "feeds")
    worst = 0
    for f in feeds:
        t = tally.get(f)
        if not t:
            continue
        total = t["ok"] + t["tema"]
        if total >= int(c.get("min_decisiones_medio", 5)) and t["tema"] / total > float(c.get("max_rechazo_medio", 0.6)):
            worst = max(worst, int(c.get("penalidad_medio", 10)))
    return worst


def news_verdict(ctx: Context, entidades: list[str], feeds: list[str], score: int) -> tuple[bool, int, str]:
    """(pasa, score_ajustado, motivo) para una noticia ya clasificada."""
    sync(ctx)
    bad = avoided_entities(ctx) & {_norm(e) for e in entidades}
    if bad:
        return False, score, f"tema que venís rechazando ({', '.join(sorted(bad))[:60]})"
    pen = feed_penalty(ctx, feeds)
    new = score - pen
    min_score = int(ctx.settings.get("news", "min_score", 75))
    if pen and new < min_score:
        return False, new, f"medio con muchos rechazos por tema ({', '.join(feeds)[:40]})"
    return True, new, ""


def writer_notes(ctx: Context) -> str:
    """Correcciones del editor para el redactor (rechazos por el texto con nota), las más recientes."""
    sync(ctx)
    rows = [r for r in store(ctx)["decisiones"] if r.get("r") == "no" and len(str(r.get("nota", "")).split()) >= 2
            and r.get("motivo") in ("texto", "")]
    rows = rows[-int(cfg(ctx).get("max_notas_redactor", 8)):]
    if not rows:
        return ""
    lines = [f"- ({r.get('pilar', '')}) «{str(r.get('titulo', ''))[:50]}»: {str(r['nota'])[:160]}" for r in rows]
    return ("\n\nCorrecciones del editor de la cuenta (piezas que rechazó por cómo estaban escritas). Tenelas en "
            "cuenta en el estilo, sin dejar de cumplir las reglas de arriba y sin sumar datos que no estén en "
            "<datos>:\n" + "\n".join(lines))


def summary_line(ctx: Context) -> str:
    sync(ctx)
    rows = store(ctx)["decisiones"]
    week = (ctx.clock.today_local() - timedelta(days=7)).isoformat()
    recent = [r for r in rows if str(r.get("at", ""))[:10] >= week]
    if not recent:
        return ""
    ok = sum(1 for r in recent if r.get("r") == "ok")
    motivos: dict[str, int] = {}
    for r in recent:
        if r.get("r") == "no":
            m = r.get("motivo") or "sin motivo"
            motivos[m] = motivos.get(m, 0) + 1
    parts = [f"Aprendizaje (7 días): {ok}/{len(recent)} aprobadas"]
    if motivos:
        parts.append("rechazos: " + ", ".join(f"{k} {v}" for k, v in sorted(motivos.items())))
    av = avoided_entities(ctx)
    if av:
        parts.append("evito: " + ", ".join(sorted(av))[:120])
    notas = sum(1 for r in rows if r.get("nota"))
    if notas:
        parts.append(f"{notas} notas de estilo para el redactor")
    return "\n  · ".join(parts)


def forget(ctx: Context) -> None:
    ctx.state.aprendizaje.clear()
    ctx.state.aprendizaje["olvidado_at"] = iso(ctx.now) or ""   # lo decidido antes no se vuelve a anotar
    log.info("aprendizaje de rechazos borrado")

