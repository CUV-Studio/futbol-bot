"""Clientes de IA: clasificador (Haiku) y redactor (Sonnet) con salida estructurada."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import anthropic

from ..lang import check_spanish
from ..pillars.base import Candidate
from . import usage as usage_log
from .hooks import rotate, writer_prompt
from .schemas import Clasificacion, Pieza, Slide
from .validators import PiezaInvalida, validate_piece

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).parent / "prompts"

EXPECTED_SLIDES: dict[str, tuple[int, ...]] = {
    "NOTICIA": (1, 2, 3),
    "PREVIA": (1,),
    "POST_PARTIDO": (4,),
    "HISTORIA_DATO": (2, 3, 4, 5, 6),
    "AGENDA": (1,),
    "JORNADA": (1,),
    "LEGIONARIOS": (1,),
}

PILLAR_BRIEF = {
    "NOTICIA": (
        "Noticia de último momento. {n} slide(s): 1) portada con el titular; 2) desarrollo con los hechos "
        "principales; 3) contexto o qué sigue. Usá SOLO hechos de title, summary y texto_fuente: si algo no está "
        "escrito ahí, no lo pongas (ni nombres, ni cifras, ni fechas, ni causas). No cites al medio en los slides; "
        "la fuente la agrega el sistema al caption."
    ),
    "PREVIA": "Previa del partido (Matchday). 1 slide: título con el cruce y cuerpo con competición, estadio y hora.",
    "POST_PARTIDO": (
        "Resultado final. 4 slides: 1) portada con el marcador, 2) goles y hechos clave, "
        "3) estadísticas, 4) tabla o próximo rival."
    ),
    "HISTORIA_DATO": (
        "Historia o dato curioso (mirá data.formato). {n} slides en orden, usando SOLO los hechos de data.facts: "
        "ni una cifra, nombre o fecha que no esté ahí. Si es un dato, la portada es una pregunta o una cifra "
        "llamativa tomada de los hechos, y cada slide siguiente explica un hecho. Cada slide con un título "
        "distinto: no repitas títulos ni muletillas como 'Y además'."
    ),
    "AGENDA": "Agenda del día: 1 slide de portada (título y bajada). La lista de partidos la agrega la plantilla.",
    "JORNADA": "Resultados de la jornada: 1 slide de portada. La lista de resultados la agrega la plantilla.",
    "LEGIONARIOS": (
        "Legionarios paraguayos del fin de semana: 1 slide de portada (título y bajada). La lista de jugadores "
        "la agrega la plantilla. En el caption destacá a los que hicieron goles, sin inventar minutos ni notas."
    ),
}


PEDIDO_BRIEF = (
    "Pieza pedida por el editor de la cuenta sobre el tema data.tema. {n} slide(s) en orden, usando SOLO los hechos "
    "de data.facts y, si existe, de data.texto_fuente: ni una cifra, nombre, fecha o cita que no esté escrita ahí. "
    "Si es 1 slide, título con el tema y cuerpo con el hecho principal. Si son más: 1) portada con el tema; "
    "después un hecho por slide, cada uno con un título distinto (sin muletillas repetidas). "
    "No cites al medio en los slides; la fuente la agrega el sistema al caption. Si hay data.nota_editor, seguí "
    "esa indicación de forma y enfoque, sin agregar ningún dato que no esté en data.facts."
)


POST_SLIDES = {
    "marcador": "portada con el marcador (título corto e impactante)",
    "goles": "goles y hechos clave (los eventos los dibuja la plantilla; el cuerpo, una frase de contexto)",
    "stats": "estadísticas (las cifras las dibuja la plantilla; el título resume quién dominó según data.stats)",
    "tabla": "cómo quedó la tabla o el próximo partido",
}


RELATO_BRIEF = (
    "Relato en carrusel de {n} slides, en este orden: 1) portada: título con data.tema y cuerpo con data.gancho; "
    "2 a {m}) un slide por cada hecho de data.facts, en el mismo orden, con un título corto (podés usar "
    "data.titulos) y el hecho contado en una o dos frases; {n}) cierre: título con data.pregunta y cuerpo que invite "
    "a comentar. Usá SOLO lo que está en data: ni una cifra, nombre, fecha, cita, causa ni opinión que no esté "
    "escrita ahí. Nada de rumores. En el caption: gancho, 2 a 4 líneas con lo central y la pregunta final."
)


def expected_slides(candidate: Candidate) -> tuple[int, ...]:
    if candidate.data.get("formato") == "relato":
        return (candidate.n_slides,)
    if candidate.data.get("pedido") or (candidate.pillar == "POST_PARTIDO" and candidate.data.get("plan")):
        return (candidate.n_slides,)
    return EXPECTED_SLIDES[candidate.pillar]


def brief_for(candidate: Candidate) -> str:
    plan = candidate.data.get("plan") if candidate.pillar == "POST_PARTIDO" else None
    if plan:
        steps = " ".join(f"{i}) {POST_SLIDES.get(str(n), str(n))}," for i, n in enumerate(plan, 1))
        text = (f"Resultado final. {len(plan)} slide(s) en este orden: {steps.rstrip(',')}. "
                "Nunca escribas que un dato falta o no está disponible: si no está en <datos>, no lo menciones. "
                "Si data.paraguayos tiene jugadores, destacá en el caption lo que hizo cada uno (goles, asistencias, "
                "tarjetas) tal como figura ahí. "
                "Caption de resultado: 1ª línea = el marcador exacto con el equipo ganador primero y el rasgo del "
                "partido según los datos (goleada, remontada, doblete o triplete de alguien, valla invicta, gol en el "
                "final). 2ª línea = goleadores con su minuto (de data.events). 3ª línea, si hay data.standings: en qué "
                "puesto y con cuántos puntos quedó cada equipo (rank y points de esa lista). Nada de opiniones "
                "genéricas ni preguntas al final.")
        return text
    if candidate.data.get("formato") == "relato":
        return RELATO_BRIEF.format(n=candidate.n_slides, m=candidate.n_slides - 1)
    text = PEDIDO_BRIEF if candidate.data.get("pedido") else PILLAR_BRIEF[candidate.pillar]
    text = text.format(n=candidate.n_slides)
    if candidate.data.get("rumor"):
        text += (" IMPORTANTE: esto es un RUMOR de mercado contado por medios, no un hecho. Escribí «según X» o «se "
                 "habla de», nunca afirmes que el fichaje está hecho, y cerrá aclarando que no está confirmado.")
    return text


class AIRefusal(RuntimeError):
    pass


class AIBudgetExceeded(RuntimeError):
    pass


class Writer(Protocol):
    def write(self, candidate: Candidate, feedback: str | None = None) -> Pieza: ...


class Classifier(Protocol):
    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion: ...


CostCallback = Callable[[str, int, int, int, int], None]


class ClaudeAI:
    """Implementa Writer y Classifier con el SDK oficial de Anthropic."""

    def __init__(self, cfg: dict[str, Any], api_key: str, on_usage: CostCallback | None = None,
                 client: anthropic.Anthropic | None = None) -> None:
        self.cfg = cfg
        self.client = client or anthropic.Anthropic(api_key=api_key, max_retries=3, timeout=60)
        self.on_usage = on_usage
        self.system_writer = writer_prompt((PROMPTS / "system.md").read_text(encoding="utf-8"))
        self.system_classifier = (PROMPTS / "classifier.md").read_text(encoding="utf-8")

    # ---- utilidades -------------------------------------------------------------
    def _usage(self, model: str, response: Any) -> None:
        u = getattr(response, "usage", None)
        if u is None or self.on_usage is None:
            return
        self.on_usage(
            model,
            int(getattr(u, "input_tokens", 0) or 0),
            int(getattr(u, "output_tokens", 0) or 0),
            int(getattr(u, "cache_read_input_tokens", 0) or 0),
            int(getattr(u, "cache_creation_input_tokens", 0) or 0),
        )

    @staticmethod
    def _system(text: str) -> list[dict[str, Any]]:
        return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]

    # ---- clasificador (Haiku) -----------------------------------------------------
    def classify(self, title: str, summary: str, recent_titles: list[str]) -> Clasificacion:
        model = str(self.cfg.get("model_filter", "claude-haiku-5-5"))
        recent = "\n".join(f"{i}. {t}" for i, t in enumerate(recent_titles[-60:], 1)) or "(ninguno)"
        user = (
            f"<titulares_recientes>\n{recent}\n</titulares_recientes>\n\n"
            f"<nuevo>\nTítulo: {title}\nResumen: {summary[:800]}\n</nuevo>"
        )
        max_tokens = int(self.cfg.get("max_tokens_filter", 1024))
        for attempt in range(2):
            resp = self.client.messages.parse(
                model=model,
                max_tokens=max_tokens,
                system=self._system(self.system_classifier),  # type: ignore[arg-type]
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.cfg.get("effort_filter", "low")},
                output_format=Clasificacion,
            )
            with usage_log.pieza("filtro_noticias"):
                self._usage(model, resp)
            if resp.stop_reason == "refusal":
                raise AIRefusal("el clasificador rechazó el ítem")
            if resp.stop_reason == "max_tokens" and attempt == 0:
                max_tokens *= 2
                continue
            if resp.parsed_output is None:
                raise PiezaInvalida("el clasificador no devolvió salida válida")
            return resp.parsed_output
        raise PiezaInvalida("el clasificador se quedó sin tokens")

    # ---- redactor (Sonnet) ------------------------------------------------------------
    def _write_once(self, candidate: Candidate, feedback: str | None, max_tokens: int) -> tuple[Any, str]:
        model = str(self.cfg.get("model_writer", "claude-sonnet-5-5"))
        brief = brief_for(candidate)
        user = (
            f"Pilar: {candidate.pillar}\nInstrucciones: {brief}\nCantidad de slides: {candidate.n_slides}\n\n"
            f"<datos>\n{json.dumps(candidate.data, ensure_ascii=False, default=str, indent=1)}\n</datos>"
        )
        if feedback:
            user += f"\n\nTu intento anterior no pasó la validación. Corregí esto: {feedback}"
        kwargs: dict[str, Any] = dict(
            model=model,
            max_tokens=max_tokens,
            system=self._system(self.system_writer),
            messages=[{"role": "user", "content": user}],
            output_config={"effort": str(self.cfg.get("effort_writer", "medium"))},
            output_format=Pieza,
        )
        resp: Any
        if model.startswith("claude-sonnet-5-5"):
            # Fallback del lado del servidor ante rechazos (Haiku 5.5 no lo tiene).
            resp = self.client.beta.messages.parse(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            )
        else:
            resp = self.client.messages.parse(**kwargs)
        with usage_log.pieza(usage_log.pieza_de(candidate)):
            self._usage(model, resp)
        return resp, model

    def write(self, candidate: Candidate, feedback: str | None = None) -> Pieza:
        expected = expected_slides(candidate)
        max_tokens = int(self.cfg.get("max_tokens_writer", 8000))
        for attempt in range(2):     # 1 intento + 1 reintento con el error concreto
            resp, _ = self._write_once(candidate, feedback, max_tokens)
            if resp.stop_reason == "refusal":
                raise AIRefusal(f"el redactor rechazó {candidate.dedupe_key}")
            if resp.stop_reason == "max_tokens":
                max_tokens *= 2
                feedback = "la respuesta anterior se cortó: sé más breve"
                continue
            piece: Pieza | None = resp.parsed_output
            if piece is None:
                feedback = "la salida no respetó el esquema"
                continue
            piece.pilar = candidate.pillar
            piece.hashtags = [h.lstrip("#").replace(" ", "") for h in piece.hashtags]
            try:
                validate_piece(piece, expected_slides=expected, data=candidate.data, cfg=self.cfg)
                return piece
            except PiezaInvalida as exc:
                log.warning("pieza inválida (intento %s): %s", attempt + 1, exc)
                feedback = str(exc)
        raise PiezaInvalida(f"{candidate.dedupe_key}: {feedback}")


HEADS_HISTORIA = ["Cómo empezó", "El momento clave", "La clave del partido", "Lo que pasó después", "Para la historia",
                  "El detalle", "Así se dio", "El legado", "Un capítulo único", "La cifra", "El protagonista",
                  "Lo que pocos recuerdan"]
HEADS_DATO = ["El dato", "Mirá esto", "La cifra", "Otro detalle", "Para tener en cuenta", "Lo curioso",
              "Un dato más", "Para la charla", "Lo que pocos saben", "El récord de la época"]


HEADS_NOTICIA = ["Lo que se sabe", "El contexto", "Qué pasó", "Lo que viene", "El detalle", "Para tener en cuenta"]
CAPTION_NOTICIA = ["🚨", "📰", "⚽", "🔴"]
CIERRE_NOTICIA = ["¿Qué opinás? 👇", "¿Cómo lo ves? Contanos 👇", "¿Te sorprende? 👇", "Dejá tu opinión 👇",
                  "¿Qué pensás que pasa ahora? 👇"]


HEADS_PEDIDO = ["Lo principal", "El detalle", "Para tener en cuenta", "Lo que hay que saber", "Otro punto",
                "Para la charla", "El contexto", "Un dato más"]


def _rotating_heads(key: str, dato: bool, n: int, bank: list[str] | None = None) -> list[str]:
    """Títulos de slide variados: sin repetir dentro de la pieza y con otro orden en cada pieza."""
    import hashlib as _h

    bank = bank or (HEADS_DATO if dato else HEADS_HISTORIA)
    start = int(_h.sha1(key.encode()).hexdigest(), 16) % len(bank)
    rot = bank[start:] + bank[:start]
    if dato:   # la primera siempre presenta el dato
        rot = ["El dato", *[h for h in rot if h != "El dato"]]
    return [rot[i % len(rot)] for i in range(n)]


def _tag(name: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", name)
    return "".join(c for c in t if c.isalnum() and not unicodedata.combining(c)).lower()


def _score_hook(home: str, away: str, g: dict[str, Any], key: str = "") -> str:
    """'Goleada de Real Madrid: 5-0 a Osasuna' / 'Empate 1-1 entre A y B' (ganador primero, sin opiniones)."""
    try:
        h, a = int(g.get("home")), int(g.get("away"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return f"🔚 Final: {home} {g.get('home')}-{g.get('away')} {away}"
    if h == a:
        return f"🔚 Empate {h}-{a} entre {home} y {away}"
    win, lose, w, lo = (home, away, h, a) if h > a else (away, home, a, h)
    kind = "Goleada de" if w - lo >= 3 else "Triunfo de"
    if key:   # variantes del gancho (sin opiniones, solo datos del partido), estables por pieza
        loc = "a" if win == home else "de visitante a"
        variants = [f"🔚 {kind} {win}: {w}-{lo} {loc} {lose}",
                    f"🔚 {win} le ganó {w}-{lo} a {lose}" if win == home else f"🔚 {win} ganó {w}-{lo} en la cancha de {lose}",
                    f"🔚 {w}-{lo} para {win} frente a {lose}"]
        return rotate(variants, key)
    return f"🔚 {kind} {win}: {w}-{lo} {'a' if win == home else 'de visitante a'} {lose}"


def _table_line(rows: list[dict[str, Any]], teams: tuple[str, str]) -> str:
    """'📊 Real Madrid queda 2° con 37 puntos · Osasuna, 14° con 18' (solo con la tabla real)."""
    parts = []
    for name in teams:
        row = next((r for r in rows if r.get("team") == name and r.get("rank") is not None), None)
        if row:
            pts = f" con {row['points']} puntos" if row.get("points") is not None else ""
            parts.append(f"{name}, {row['rank']}°{pts}")
    return f"\n📊 Así quedan: {' · '.join(parts)}" if parts else ""


SERIE_TAGS = {"crisis": "crisis", "liga": "ligas", "ascenso_caida": "historias", "casi": "fichajes",
              "leyenda": "leyendas", "hazana": "hazañas"}


def alerta_template(candidate: Candidate, title: str) -> tuple[list[Slide], str]:
    """«Alerta de mercado»: una sola pieza; el rumor sale siempre rotulado «sin confirmar» y con su «Vía:» real."""
    d = candidate.data
    a = d["alerta"]
    facts = [str(f) for f in d.get("facts", [])][:3]
    rumor = a.get("estado") == "rumor"
    body = " ".join(str(facts[0] if facts else "").split()[:25])
    slides = [Slide(titulo=title, cuerpo=body, dato_destacado=a.get("cifra") or None)]
    caption = f"🚨 {title.upper()}" + ("\n⚠️ RUMOR, SIN CONFIRMAR" if rumor else "\n✅ CONFIRMADO") + "\n\n" + "\n".join(facts)
    caption += "\n\n¿Qué opinás? Contanos 👇\n\nVía: " + " y ".join(a.get("fuentes") or [])
    return slides, caption


def relato_template(candidate: Candidate) -> tuple[list[Slide], str, list[str]]:
    """Relato con los textos del banco curado: portada (tema + gancho), un slide por dato y la pregunta final."""
    d = candidate.data
    facts = [str(f) for f in d.get("facts", [])]
    titulos = list(d.get("titulos") or [])
    heads = _rotating_heads(candidate.dedupe_key, False, len(facts))
    slides = [Slide(titulo=str(d.get("tema") or candidate.title)[:60], cuerpo=str(d.get("gancho") or ""))]
    for i, f in enumerate(facts):
        head = str(titulos[i]) if i < len(titulos) and titulos[i] else heads[i]
        slides.append(Slide(titulo=head[:60], cuerpo=" ".join(f.split()[:25])))
    slides.append(Slide(titulo=str(d.get("pregunta") or "¿Vos qué pensás?")[:60], cuerpo="Te leemos en comentarios"))
    lead = facts[:2] + ([facts[-1]] if len(facts) > 2 else [])
    caption = (f"📖 {d.get('tema') or candidate.title}\n{d.get('gancho') or ''}".rstrip() + "\n\n"
               + "\n".join(f"• {f}" for f in lead) + f"\n\n💬 {d.get('pregunta') or '¿Vos qué pensás?'}")
    if d.get("fecha_datos"):
        caption += f"\n🗓️ Datos al {d['fecha_datos']}."
    tags = [t for t in [_tag(str(d.get("equipo") or "")), _tag(SERIE_TAGS.get(str(d.get("serie")), "historias")),
                        "historiasdelfutbol", "futbol", "futbolmundial", "deportes", "paraguay"] if t]
    return slides, caption, list(dict.fromkeys(tags))[:10]


SERIES_FIJAS = ("verdad_o_mentira", "tal_dia_como_hoy", "numeros_de_la_fecha")


def _corto(text: str, n: int = 25) -> str:
    return " ".join(str(text).split()[:n])


def _head_numero(fact: str) -> str:
    for inicio, head in (("El partido con más goles", "El más goleador"), ("La victoria más amplia", "La goleada"),
                         ("Hubo", "Los empates")):
        if fact.startswith(inicio):
            return head
    return "Partidos y goles"


def _serie_slides(candidate: Candidate, title: str) -> tuple[list[Slide], str, str]:
    """Series fijas (pillars/series.py): textos armados solo con data.facts, sin IA y sin inventar nada."""
    from ..pillars.series import HASHTAGS

    d = candidate.data
    serie = str(d["serie"])
    facts = [str(f) for f in d.get("facts", [])]
    n = max(2, int(candidate.n_slides or 2))
    fuente = f"\nFuente: {d['fuente']}" if d.get("fuente") else ""
    if serie == "verdad_o_mentira":
        vom = d.get("vom") or {}
        af = str(vom.get("afirmacion") or (facts[0] if facts else title))
        veredicto = "¡VERDAD!" if vom.get("es_verdad", True) else "¡MENTIRA!"
        slides = [Slide(titulo=_corto(af, 20), cuerpo="Comentá V o M y deslizá para ver la respuesta 👉"),
                  Slide(titulo=veredicto, cuerpo=_corto(facts[0]) if facts else "")]
        heads = _rotating_heads(candidate.dedupe_key, True, len(facts))
        slides += [Slide(titulo=heads[i + 1], cuerpo=_corto(f)) for i, f in enumerate(facts[1:])]
        caption = (f"🤔 ¿Verdad o mentira?\n\n«{af}»\n\nComentá V o M antes de deslizar 👇 "
                   "La respuesta está en el segundo slide." + fuente)
    elif serie == "tal_dia_como_hoy":
        cuando = f"Tal día como hoy, un {d['fecha_larga']}" if d.get("fecha_larga") else "Tal día como hoy"
        slides = [Slide(titulo=title, cuerpo=cuando)]
        heads = _rotating_heads(candidate.dedupe_key, False, len(facts))
        slides += [Slide(titulo=heads[i], cuerpo=_corto(f)) for i, f in enumerate(facts)]
        caption = (f"📅 Tal día como hoy: {title}\n\n" + "\n".join(f"• {f}" for f in facts[:4])
                   + "\n\n¿Lo viviste? Contanos dónde estabas 👇" + fuente)
    else:   # numeros_de_la_fecha
        rango = ""
        if d.get("desde") and d.get("hasta"):
            a, b = str(d["desde"]), str(d["hasta"])
            rango = f"Del {a[8:10]}/{a[5:7]} al {b[8:10]}/{b[5:7]}"
        slides = [Slide(titulo=title, cuerpo=rango or "Las cifras de la fecha")]
        slides += [Slide(titulo=_head_numero(f), cuerpo=_corto(f)) for f in facts]
        caption = (f"📊 {title}\n\n" + "\n".join(f"• {f}" for f in facts[:5])
                   + "\n\n¿Qué número te sorprendió más? 👇" + fuente)
    return slides[: max(n, 2)][:6], caption, HASHTAGS.get(serie, "futbol")


class TemplateWriter:
    """Redactor sin IA (gratis): textos armados con los datos estructurados. También sirve para tests."""

    def write(self, candidate: Candidate, feedback: str | None = None) -> Pieza:
        d = candidate.data
        p = candidate.pillar
        title = candidate.title[:60]
        tags = ["futbol", "futbolparaguayo", "paraguay", "deportes", "futbolpy"]
        if p in ("PREVIA", "POST_PARTIDO"):
            home, away = d.get("home", {}).get("name", ""), d.get("away", {}).get("name", "")
            league = d.get("league", {}).get("name", "")
            tags = [_tag(home), _tag(away), _tag(league)[:30], "futbol", "paraguay"]
        if p == "PREVIA":
            slides = [Slide(titulo=f"{home} vs {away}"[:60], cuerpo="¡Se viene el partido! ¿Quién gana?")]
            caption = (f"⚽ {home} vs {away}\n{league}\n🕒 {d.get('hora_py', '')} hs (hora PY)"
                       + (f" · 📍 {d['venue']}" if d.get("venue") else "") + "\n\n¿Cuál es tu pronóstico? 👇")
        elif p == "POST_PARTIDO":
            from ..pillars.match_facts import plan as post_plan
            g = d.get("goals", {})
            score = f"{home} {g.get('home')}-{g.get('away')} {away}"
            by_name = {"marcador": Slide(titulo=score[:60], cuerpo="Final del partido"),
                     "goles": Slide(titulo="Goles y hechos clave", cuerpo=""),
                     "stats": Slide(titulo="Los números del partido", cuerpo=""),
                     "tabla": Slide(titulo="Así está la tabla" if d.get("standings") else "Lo que viene", cuerpo="")}
            slides = [by_name[n] for n in (d.get("plan") or post_plan(d))]
            scorers = ", ".join(f"{e['player']} {e['minute']}'" + (f" (asist. {e['assist']})" if e.get("assist") else "")
                                for e in d.get("events", []) if e.get("type") != "red")
            pys = "".join(f"\n🇵🇾 {r['name']} ({r['team']}): {r['resumen']}" for r in d.get("paraguayos", []) or [])
            caption = f"{_score_hook(home, away, g, candidate.dedupe_key)}\n{league}" + (f"\n⚽ {scorers}" if scorers else "") + pys + \
                _table_line(d.get("standings") or [], (home, away))
        elif p == "HISTORIA_DATO" and d.get("formato") == "relato":
            slides, caption, tags = relato_template(candidate)
        elif p == "HISTORIA_DATO" and d.get("fixtures"):
            slides = [Slide(titulo=title, cuerpo=str(d.get("bajada") or ""))]
            caption = f"📅 {title}\n\n" + "\n".join(f"• {f}" for f in d.get("facts", [])[:12]) + \
                ("\n…y el resto en las fotos." if len(d.get("facts", [])) > 12 else "") + "\n\n¿Cuál no te perdés? 👇"
            if d.get("equipo"):
                tags = [_tag(str(d["equipo"])), *tags]
        elif p == "HISTORIA_DATO" and (d.get("alerta") or {}):
            slides, caption = alerta_template(candidate, title)
            if d.get("equipo"):
                tags = [_tag(str(d["equipo"])), *tags]
        elif p == "HISTORIA_DATO" and d.get("pedido"):
            facts = list(d.get("facts", []))
            dato = d.get("formato") == "dato"
            ftitles = list(d.get("fact_titles") or [])
            if candidate.n_slides == 1:
                slides = [Slide(titulo=title, cuerpo=" ".join(str(facts[0] if facts else "").split()[:25]))]
            elif d.get("origen") == "captura":   # portada, un slide por dato (con su título) y cierre con pregunta
                slides = [Slide(titulo=title, cuerpo="Lo que tenés que saber")]
                slides += [Slide(titulo=(ftitles[i] if i < len(ftitles) else HEADS_PEDIDO[i % len(HEADS_PEDIDO)]),
                                 cuerpo=" ".join(f.split()[:25])) for i, f in enumerate(facts[:4])]
                slides.append(Slide(titulo="¿Qué te parece?", cuerpo="Contanos en los comentarios qué opinás."))
            else:
                slides = [Slide(titulo=title, cuerpo="¿Lo sabías?" if dato else "Lo que tenés que saber")]
                heads = _rotating_heads(candidate.dedupe_key, dato, len(facts), None if dato else HEADS_PEDIDO)
                slides += [Slide(titulo=heads[i], cuerpo=" ".join(f.split()[:25]))
                           for i, f in enumerate(facts[: candidate.n_slides - 1])]
            caption = f"{'🤓' if dato else '⚽'} {title}\n\n" + "\n".join(f"• {f}" for f in facts[:5]) + \
                "\n\n" + ("⚠️ Rumor: ningún club lo confirmó. " if d.get("rumor") else "") + "¿Qué opinás? Contanos 👇"
            if d.get("equipo"):
                tags = [_tag(str(d["equipo"])), *tags]
        elif p == "HISTORIA_DATO" and d.get("serie") in SERIES_FIJAS:
            slides, caption, tag = _serie_slides(candidate, title)
            tags = [tag, *tags]
            if d.get("equipo"):
                tags = [_tag(str(d["equipo"])), *tags]
        elif p == "HISTORIA_DATO":
            facts = list(d.get("facts", []))
            dato = d.get("formato") == "dato"
            slides = [Slide(titulo=title, cuerpo="¿Lo sabías?" if dato else "Una historia para recordar")]
            heads = _rotating_heads(candidate.dedupe_key, dato, len(facts))
            slides += [Slide(titulo=heads[i], cuerpo=" ".join(f.split()[:25])) for i, f in enumerate(facts)]
            while len(slides) < candidate.n_slides:
                slides.append(Slide(titulo=title, cuerpo="Seguinos para más historias del fútbol"))
            slides = slides[:6]
            caption = f"{'🤓' if dato else '📜'} {title}\n\n" + "\n".join(f"• {f}" for f in facts[:4]) + \
                ("\n\n¿Lo sabías? Contanos 👇" if dato else "\n\n¿Lo recordabas? Contanos 👇")
            if d.get("fuente"):
                caption += f"\nFuente: {d['fuente']}"
        elif p == "LEGIONARIOS":
            pl = d.get("players", [])
            slides = [Slide(titulo=title, cuerpo=str(d.get("bajada", "")))]
            lines = [f"• {r['player']} ({r['team']}): {r['score']} vs {r['rival']}"
                     + (f" ⚽x{r['goals']}" if r.get("goals") else "") for r in pl[:12]]
            caption = f"🇵🇾 {title}\n\n" + "\n".join(lines) + "\n\n¿Quién fue el mejor? 👇"
            tags = ["legionarios", "paraguayos", "albirroja", "futbolparaguayo", "paraguay"]
        elif p in ("AGENDA", "JORNADA"):
            n = len(d.get("fixtures", []))
            slides = [Slide(titulo=title, cuerpo=str(d.get("bajada", f"{n} partidos")))]
            lines = []
            for f in d.get("fixtures", [])[:12]:
                g = f.get("goals") or {}
                mid = f"{g.get('home')}-{g.get('away')}" if g.get("home") is not None else f"{f.get('hora_py', '')} hs"
                lines.append(f"• {f['home']['name']} {mid} {f['away']['name']}")
            caption = f"📅 {title}\n\n" + "\n".join(lines) + "\n\n¿Cuál no te perdés? 👇"
        else:   # NOTICIA: respaldo cuando no hay cupo de IA. Solo frases del texto de la fuente, sin inventar.
            import re as _re
            pick = int(hashlib.sha1(candidate.dedupe_key.encode()).hexdigest(), 16)
            heads = HEADS_NOTICIA[pick % len(HEADS_NOTICIA):] + HEADS_NOTICIA[:pick % len(HEADS_NOTICIA)]
            summary = " ".join(str(d.get("summary", "")).split())
            slides = [Slide(titulo=title[:60], cuerpo=" ".join(summary.split()[:25]))]
            sentences = [s.strip() for s in _re.split(r"(?<=[.!?])\s+", str(d.get("texto_fuente", "")))
                         if len(s) > 40 and s.strip()[:60] not in summary]
            for i, s in enumerate(sentences[: max(0, candidate.n_slides - 1)]):
                slides.append(Slide(titulo=heads[i], cuerpo=" ".join(s.split()[:25])))
            while len(slides) < candidate.n_slides:
                slides.append(Slide(titulo=heads[len(slides) - 1], cuerpo=" ".join(summary.split()[25:50]) or
                                    "Seguinos para más novedades"))
            lead = " ".join(summary.split()[:45])
            caption = f"{CAPTION_NOTICIA[pick % len(CAPTION_NOTICIA)]} {title}\n\n{lead}\n\n" \
                f"{CIERRE_NOTICIA[(pick // 7) % len(CIERRE_NOTICIA)]}"
            ents = [_tag(str(e))[:30] for e in d.get("entidades", []) or []]
            tags = [*[e for e in ents if e][:4], "futbol", "noticias", "ultimomomento", "deportes", "futbolpy"]
        piece = Pieza(pilar=p, slides=slides, caption=caption[:2000],
                      hashtags=[t for t in dict.fromkeys(tags) if t][:10] or ["futbol"] * 5,
                      datos_usados=["plantilla sin IA"])
        check_spanish(piece)   # la plantilla copia la fuente: si está en inglés, no sale (PiezaEnIngles)
        return piece
