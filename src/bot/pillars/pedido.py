"""Pedidos a demanda: una pieza puntual que pide el editor.

Dos caminos, gratis y sin servidor:
1. Workflow manual "pedido" (Actions → pedido → Run workflow): llena tema, texto, formato y fotos.
   Llega acá por las variables PEDIDO_* de entorno.
2. Mensaje al bot de Telegram: "pedido: <tema> | <dato 1> | <dato 2>". Se lee en la siguiente corrida
   (el disparador externo corre cada 10 min) junto con las aprobaciones.

Reglas:
- Solo se usan los datos que da el editor (texto) o el texto de un link que él pase (fuente verificable).
  Sin datos ni link no se arma nada: no hay nada que inventar.
- La pieza SIEMPRE pasa por la aprobación de Telegram (✅/❌), aunque PUBLISH_MODE=auto.
- Mismo estilo que el resto: plantilla "historia", escudo del equipo, fotos de assets/fotos/<carpeta>/
  (con su crédito) o fondos libres de Wikimedia, y créditos al final del caption.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from datetime import timedelta
from typing import Any

from ..clock import iso, parse_iso
from ..context import Context
from ..media.photos import OWN_DIR
from .base import Candidate
from .common import enqueue

log = logging.getLogger(__name__)

PREFIX = "PEDIDO:"
FORMATOS = ("post", "carrusel", "dato", "alerta", "fixture")
OPTION_RE = re.compile(r"^\s*(formato|fotos?|equipo|fuente|link|etiqueta|estado|cifra|jugador)\s*[:=]\s*(.+?)\s*$", re.I)
URL_RE = re.compile(r"^https?://\S+$", re.I)
CONFIRM_RE = re.compile(r"^\s*(✅|❌)\s*(pedido|investigar)\s*#([0-9a-f]{4})", re.I)
# temas que piden una lista o ranking: sin datos concretos, el bot no arma una pieza vacía
LIST_RE = re.compile(r"\b(jugadores|lista|listado|top|ranking|los\s+\d+|las\s+\d+|mejores|peores|goleadores|"
                     r"refuerzos|fichajes|clubes|equipos|figuras|t[eé]cnicos|entrenadores|arqueros|delanteros|"
                     r"[ií]dolos|cracks|campeones)\b", re.I)
REDO_RE = re.compile(r"\b(arm[aá]|hac[eé]|haceme|rehac[eé]|pon[eé]|ponele|agreg[aá]|sum[aá]|cambi[aá]|sac[aá]|"
                     r"quiero|quer[ií]a|la idea|mostr[aá]|us[aá])\b", re.I)
ADD_RE = re.compile(r"\b(falta\w*|agreg\w+|sum[aá]\w*|otros?|otras?|m[aá]s|incluí\w*|inclu[ií]\w*|cuart[oa]|quint[oa]|sext[oa]|"
                    r"tercer\w*|segund[oa])\b", re.I)
INVESTIGAR_TTL_HOURS = 48
TRIGGER_RE = re.compile(r"^\s*/?(?:pedido|investig[aá])(?:@\w+)?\b\s*[:\-–]?\s*", re.I)

AYUDA = (
    "Para pedir una pieza escribime así (una sola línea o varias):\n\n"
    "pedido: Tema de la pieza | dato 1 | dato 2 | dato 3\n"
    "formato: carrusel   (post, carrusel, dato, alerta o fixture)\n"
    "fotos: nombre-de-carpeta   (opcional, de assets/fotos/)\n"
    "equipo: Olimpia   (opcional, para el escudo)\n"
    "fuente: ABC Color   (opcional)\n"
    "link: https://…   (opcional: uso solo lo que dice esa nota)\n\n"
    "Uso solo los datos que me pasás o los del link. Te llega para aprobar con ✅/❌ como siempre."
)


class PedidoInvalido(ValueError):
    pass


class PedidoInvestigar(PedidoInvalido):
    """Pedido de lista/ranking sin datos: hay que investigarlo con fuentes antes de armar nada."""


def _words(text: str) -> set[str]:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) > 3}


def restates(fact: str, tema: str) -> bool:
    """True si el 'dato' solo repite el tema con otras palabras (no aporta ningún hecho)."""
    fw, tw = _words(fact), _words(tema)
    if not fw or re.search(r"\d", fact):
        return not fw
    return len(fw & tw) / len(fw) >= 0.5 and len(fw - tw) <= 3


NAME_RE = re.compile(r"^\s*((?:[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’.-]+\s+){1,3}[A-ZÁÉÍÓÚÑ][\wáéíóúñü'’-]+)")
NOT_NAMES = {"el", "la", "los", "las", "en", "un", "una", "con", "su", "del", "de", "para", "por", "tras", "hasta"}


def protagonist(fact: str) -> str:
    """'Edu Nascimento (Brasil) llegó…' o 'Edu Nascimento: llegó…' → 'Edu Nascimento' (o "" si no empieza por
    un nombre de al menos dos palabras con mayúscula)."""
    head = fact.split(":", 1)[0] if ":" in fact[:60] else fact
    m = NAME_RE.match(head)
    if not m:
        return ""
    words = m.group(1).split()
    while words and words[-1].lower().strip(".") in NOT_NAMES:
        words.pop()
    if len(words) < 2 or words[0].lower() in NOT_NAMES:
        return ""
    return " ".join(words)


CONNECTORS = {"de", "del", "con", "y", "e", "a", "al", "la", "el", "los", "las", "en", "por", "para", "su", "sus", "un",
              "una", "que", "tras", "ante"}


def fit_title(text: str, limit: int = 60) -> str:
    """Título que entra en `limit` sin cortar palabras ni nombres: si no entra, corta en la última coma o conector
    (antes de «y», «con»…) y nunca deja una palabra suelta al final."""
    t = " ".join((text or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit + 1]
    spots = [m.start() for m in re.finditer(r",| y | e | con ", cut)]
    best = max((i for i in spots if i >= limit * 0.5), default=-1)
    head = cut[:best] if best >= 0 else cut[:cut.rfind(" ")] if " " in cut else t[:limit]
    words = head.rstrip(" ,;:").split()
    while len(words) > 1 and words[-1].lower() in CONNECTORS:
        words.pop()
    return " ".join(words)


def is_list_request(tema: str) -> bool:
    return bool(LIST_RE.search(tema or ""))


def slug(text: str, max_len: int = 40) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:max_len].strip("-") or "pedido"


def is_pedido(text: str) -> bool:
    return bool(TRIGGER_RE.match(text or ""))


def parse_message(text: str) -> dict[str, str]:
    """'pedido: tema | dato | dato\\nformato: carrusel' → {tema, texto, formato, fotos, equipo, fuente, link}."""
    body = TRIGGER_RE.sub("", text or "", count=1)
    out: dict[str, str] = {}
    facts: list[str] = []
    tema = ""
    for raw in re.split(r"[\n|]", body):
        part = raw.strip(" •-\t")
        if not part:
            continue
        opt = OPTION_RE.match(part)
        if opt:
            key = opt.group(1).lower()
            out["fotos" if key.startswith("foto") else key] = opt.group(2)
        elif URL_RE.match(part):
            out["link"] = part
        elif not tema:
            tema = part
        else:
            facts.append(part)
    out["tema"] = tema
    out["texto"] = " | ".join(facts)
    return out


def is_redo_request(text: str) -> bool:
    """Texto tras un ❌ que pide cambiar la pieza (no solo un motivo suelto como «foto mala»)."""
    from ..media.feedback import parse_reason
    if REDO_RE.search(text) or ADD_RE.search(text):
        return True
    return len(text.split()) >= 4 and not parse_reason(text)


def split_facts(texto: str) -> list[str]:
    """Datos del editor: separados por '|' o por renglón; si viene un solo bloque, por oraciones."""
    parts = [p.strip(" •-\t") for p in re.split(r"[\n|]", texto or "")]
    parts = [p for p in parts if p]
    if len(parts) == 1 and len(parts[0].split()) > 30:
        parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", parts[0]) if s.strip()]
    return parts[:8]


def _sentences(text: str, n: int) -> list[str]:
    out = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if len(s.strip()) > 40]
    return out[:n]


def _json_list(raw: str | None) -> list[str]:
    try:
        val = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(x).strip() for x in val] if isinstance(val, list) else []


def build_candidate(ctx: Context, req: dict[str, str], origen: str) -> Candidate:
    """Arma el candidato o explica qué falta (PedidoInvalido). No inventa nada."""
    tema = fit_title(req.get("tema") or "", 90)
    if not tema:
        raise PedidoInvalido("Falta el tema. Ejemplo: pedido: Olimpia campeón | dato 1 | dato 2")
    formato = (req.get("formato") or "carrusel").strip().lower()
    if formato not in FORMATOS:
        formato = "carrusel"
    captura = origen == "captura"
    raw_facts = split_facts(req.get("texto", ""))
    titles = [t.strip() for t in re.split(r"[\n|]", req.get("titulos", "") or "") if t.strip()]
    titles = titles if len(titles) == len(raw_facts) else []   # solo si hay uno por dato
    # una captura trae un dato por protagonista: aunque nombren al mismo club que el título, cada uno vale su slide
    keep = [i for i, f in enumerate(raw_facts) if captura or origen == "album" or not restates(f, tema)]
    facts = [raw_facts[i] for i in keep]
    prot_all = _json_list(req.get("protagonistas"))
    prots = [prot_all[i] for i in keep] if len(prot_all) == len(raw_facts) else []
    fact_titles = [fit_title(titles[i], 35) for i in keep] if titles else []
    link = (req.get("link") or "").strip()
    texto_fuente = ""
    if link:
        if not URL_RE.match(link):
            raise PedidoInvalido(f"El link no parece válido: {link[:80]}")
        texto_fuente = _fetch(ctx, link)
        if not texto_fuente and not facts:
            raise PedidoInvalido("No pude leer el texto de ese link y no pasaste datos. Pasame los datos "
                                 "separados por | o probá con otro link.")
    investigado: dict[str, Any] = {}
    if is_list_request(tema) and not texto_fuente:
        facts, investigado = investigate(ctx, tema, facts, str(req.get("nota") or ""), req)
        if len(facts) < 2:
            raise PedidoInvestigar(tema)
        if (origen not in ("captura", "album") and formato not in ("fixture", "alerta")
                and not (req.get("fuente") or "").strip() and not link and not investigado.get("fuentes")):
            # regla "lista con datos y fuente": sin saber de dónde salen, la lista no se arma (6 rechazos con Cerro)
            raise PedidoInvalido(
                f"La lista «{tema}» no dice de dónde sale cada dato y no encontré titulares que la respalden. "
                "Sumá una fuente (fuente: ABC Color) o un link (link: https://…) y la armo. Ejemplo:\n"
                "pedido: Refuerzos de Cerro 2027 | Romero: llega libre | Benítez: préstamo\n"
                "fuente: ABC Color")
    if not facts and not texto_fuente:
        raise PedidoInvalido("Necesito al menos un dato (separados por |) o un link a una nota: "
                             "solo uso lo que me pasás, no invento.")
    if not facts:   # solo link: los hechos salen del texto de la nota
        facts = _sentences(texto_fuente, 5) or [texto_fuente[:240]]
    fotos = slug(req.get("fotos", ""), 60) if req.get("fotos") else ""
    equipo = (req.get("equipo") or "").strip()[:60]
    if not fotos and equipo and has_photos(ctx, slug(equipo, 60)):
        fotos = slug(equipo, 60)   # fotos que mandaste por Telegram (o subiste) para ese equipo
    if fotos and not has_photos(ctx, fotos):
        log.warning("pedido: la carpeta assets/fotos/%s no existe; se usan fondos libres", fotos)
        ctx.notifier.send("WARN", f"Pedido «{tema}»: no encontré la carpeta assets/fotos/{fotos}/. "
                          "Uso fondos libres (Wikimedia). Podés mandarme la foto por acá con el pie «foto: carpeta».")
        fotos = ""
    fixture_rows: list[dict[str, Any]] = []
    if formato == "fixture":   # carrusel con el diseño de la agenda: los partidos salen solo de lo que cargó el editor
        from . import fixture as fixture_mod
        fixture_rows = fixture_mod.parse_lines(facts)
        if not fixture_rows:
            raise PedidoInvalido("Para un fixture necesito los partidos, uno por dato, así: «Fecha 1: Cerro Porteño vs "
                                 "Libertad (dom 25/01 16:00)». La fecha y la hora son opcionales; no los invento.")
        fotos = ""   # un fixture no lleva fotos de fondo: ni capturas del celular ni fotos del club
    alerta: dict[str, Any] = {}
    if formato == "alerta":   # «ALERTA DE MERCADO»: una sola pieza con cifra enorme, protagonista y rótulo
        from . import alerta as alerta_mod
        name = (req.get("jugador") or "").strip()[:60] or alerta_mod.find_person(tema, *facts)
        try:
            alerta = alerta_mod.build(req, tema, facts, name)
        except ValueError as exc:
            raise PedidoInvalido(str(exc)) from exc
    if formato in ("alerta", "fixture"):
        n = 1
    elif captura:   # portada + un slide por dato (hasta 4) + cierre con pregunta
        facts, fact_titles, prots = facts[:4], fact_titles[:4], prots[:4]
        n = 1 if formato == "post" else len(facts) + 2
    else:
        n = 1 if formato == "post" else max(2, min(6, len(facts) + 1))
    stamp = ctx.clock.to_local(ctx.now).strftime("%Y%m%d%H%M")
    key = f"{PREFIX}{slug(tema)}:{stamp}"
    n_try = 1
    while key in ctx.state.jobs or any(q.dedupe_key == key for q in ctx.state.queue):
        n_try += 1   # rehacer el mismo pedido en el mismo minuto
        key = f"{PREFIX}{slug(tema)}:{stamp}-{n_try}"
    fuente = (req.get("fuente") or "").strip()[:120] or link
    data: dict[str, Any] = {
        "pedido": True, "origen": origen, "tema": tema, "facts": facts, "formato": "dato" if formato == "dato"
        else "pedido", "formato_pedido": formato, "fuente": fuente, "link": link,
        "equipo": equipo or None, "carpeta_fotos": fotos,
        "etiqueta": (req.get("etiqueta") or "").strip()[:28] or ("Dato curioso" if formato == "dato" else "Especial"),
        "topic_key": f"pedido-{slug(tema)}",
    }
    if fixture_rows:
        from . import fixture as fixture_mod
        torneo = fixture_mod.tournament(tema, *facts)
        club = equipo or ""
        data.update({"fixtures": fixture_mod.fixtures_data(fixture_rows, torneo), "fecha_py": torneo,
                     "bajada": f"{len(fixture_rows)} partidos{' de ' + club if club else ''} · {torneo}",
                     "chip": f"{len(fixture_rows)} {'fechas' if all(r['n'] for r in fixture_rows) else 'partidos'}",
                     "etiqueta": "Fixture", "facts": [fixture_mod.line_of(r) for r in fixture_rows]})
    if alerta:
        data.update({"alerta": alerta, "rumor": alerta["estado"] == "rumor", "fuente": " y ".join(alerta["fuentes"]),
                     "etiqueta": "Alerta de mercado", "protagonistas": [alerta["protagonista"]]
                     if alerta["protagonista"] else []})
    if fact_titles:
        data["fact_titles"] = fact_titles
    if texto_fuente:
        data["texto_fuente"] = texto_fuente
    if investigado:
        data["investigado"] = True
        data["links_investigados"] = investigado.get("links", [])
        if investigado.get("fuentes") and not req.get("fuente") and not link:
            data["fuente"] = ", ".join(investigado["fuentes"])[:120]
    if is_list_request(tema) and formato != "post":
        # lista: cada dato es de un protagonista → su foto va en su slide (o ninguna cara, nunca otra)
        data["protagonistas"] = [protagonist(f) for f in facts[: n - 1]]
    elif captura and any(prots) and formato != "post":
        data["protagonistas"] = prots   # una persona por dato → su foto (o la ilustración) arriba en su slide
    if req.get("nota"):
        data["nota_editor"] = str(req["nota"])[:300]   # cómo lo quiere (no agrega datos)
    hours = float(ctx.settings.get("pedidos", "expire_hours", 24))
    return Candidate(
        dedupe_key=key, pillar="HISTORIA_DATO", priority_score=int(ctx.settings.get("pedidos", "priority", 95)),
        expires_at=ctx.now + timedelta(hours=hours), title=fit_title(tema, 60), topic_key=None, template="historia",
        data=data, n_slides=n,
    )


def investigate(ctx: Context, tema: str, facts: list[str], nota: str,
                req: dict[str, str]) -> tuple[list[str], dict[str, Any]]:
    """Pedido de lista (ej. «Jugadores de Cerro que no funcionaron»): en vez de pedir datos, el bot los busca.

    1) Nombres sueltos que dio el editor se sostienen con un titular real (medio citado).
    2) Si faltan datos, suma titulares recientes de medios paraguayos sobre ese club y ángulo.
    Solo titulares reales con su medio: si no aparece nada, devuelve lo que había (y el pedido ofrece investigar).
    """
    from ..sources import monitor
    maxn = int(monitor.cfg(ctx).get("pedido_max_datos", 5))
    club = monitor.find_club(ctx, f"{tema} {req.get('equipo', '')}")
    club_name = club["nombre"] if club else ""
    out: list[str] = []
    links: list[str] = list(req.get("links_previos", "").split(",")) if req.get("links_previos") else []
    fuentes: set[str] = set()
    names = [n for n in monitor.names_in(nota) if not monitor.find_club(ctx, n)]
    for f in [*facts, *[n for n in names if n not in facts]]:
        if monitor.is_bare_name(f) and club:
            h = monitor.enrich_name(ctx, f, club_name)
            if h is not None:
                out.append(f"{f}: {h.fact}")
                links.append(h.link)
                fuentes.add(h.source)
                continue
        out.append(f)
    have = len(out)
    if nota and have and not ADD_RE.search(nota):
        return out, ({"links": links, "fuentes": sorted(x for x in fuentes if x)} if links else {})
    if have < maxn and (len(facts) < 2 or nota):
        want = 1 if nota and have else maxn - have   # "falta un cuarto jugador": una más de las que había
        res = monitor.research(ctx, tema, nota, exclude=links, want=want)
        known = " ".join(out).lower()
        for fact, link in zip(res.facts, res.links, strict=False):
            if fact.lower() not in known:
                out.append(fact)
                links.append(link)
        fuentes |= set(res.fuentes)
    if len(out) > have or links:
        return out[:maxn + 3], {"links": [x for x in links if x], "fuentes": sorted(x for x in fuentes if x)}
    return out, {}


def has_photos(ctx: Context, folder: str) -> bool:
    roots = [OWN_DIR, ctx.store.root / "fotos"]
    return any((r / folder).is_dir() and any((r / folder).iterdir()) for r in roots)


def _fetch(ctx: Context, url: str) -> str:
    try:
        if ctx.rss is not None:
            return str(ctx.rss.fetch_article(url, 2500) or "")
        from ..sources.rss import RSSReader
        return RSSReader([], ctx.settings.section("news")).fetch_article(url, 2500)
    except Exception as exc:  # noqa: BLE001 - un link roto no tumba el run
        log.info("pedido: no se pudo leer el link (%s)", type(exc).__name__)
        return ""


def from_env(ctx: Context) -> dict[str, str] | None:
    env = ctx.settings.env
    tema = str(env.get("PEDIDO_TEMA", "") or "").strip()
    if not tema:
        return None
    return {k: str(env.get(f"PEDIDO_{k.upper()}", "") or "").strip()
            for k in ("tema", "texto", "formato", "fotos", "equipo", "fuente", "link", "etiqueta", "estado", "cifra", "jugador")}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def match_result(ctx: Context, req: dict[str, str]) -> Any:
    """Si el pedido habla de un partido terminado cuyo resultado está en cola (POST:<id>), devuelve ese ítem.

    Ej.: "Real Madrid ganó 5 a 0" con POST:2506324 (Real Madrid 5-0 Osasuna) esperando por el tope diario.
    Así el pedido sale con los datos reales del partido (goles, autores, tabla) en vez de una plantilla de 1 frase.
    """
    text = _fold(" ".join(str(req.get(k) or "") for k in ("tema", "texto", "equipo")))
    if not text.strip():
        return None
    for q in ctx.state.queue:
        if not q.dedupe_key.startswith("POST:") or q.pillar != "POST_PARTIDO":
            continue
        fid = q.dedupe_key.split(":", 1)[1]
        f = ctx.state.fixtures.get(fid)
        if f is None:
            continue
        names = [n for n in (_fold(f.home), _fold(f.away)) if len(n) >= 4]
        if any(n in text for n in names):
            return q
    return None


def add(ctx: Context, req: dict[str, str], origen: str) -> tuple[bool, str]:
    """Encola el pedido. Devuelve (ok, mensaje para el editor)."""
    q = match_result(ctx, req)
    if q is not None:
        old = q.dedupe_key
        q.dedupe_key = f"{PREFIX}{old}"          # PEDIDO:POST:<id> → sale en esta corrida, sin tope ni cooldown
        q.candidate["dedupe_key"] = q.dedupe_key
        log.info("pedido %r: se usa el resultado en cola %s", req.get("tema"), old)
        return True, (f"📝 Pedido recibido: ya tenía el resultado «{q.candidate.get('title', '')}» con los datos "
                      "del partido (goles, autores, tabla). Lo armo ahora y te llega acá para aprobar con ✅/❌.")
    try:
        cand = build_candidate(ctx, req, origen)
    except PedidoInvestigar:
        return False, offer_research(ctx, req)
    except PedidoInvalido as exc:
        return False, f"⚠️ No pude armar el pedido: {exc}"
    enqueue(ctx, cand)
    fmt = cand.data["formato_pedido"]
    n = cand.n_slides
    log.info("pedido encolado: %s (%s, %s slides)", cand.dedupe_key, fmt, n)
    return True, (f"📝 Pedido recibido: «{cand.title}» ({fmt}, {n} {'slide' if n == 1 else 'slides'}). "
                  "Lo armo ahora y te llega acá para aprobar con ✅/❌.")


def needs_help(msg: str) -> bool:
    """El mensaje de error merece la ayuda de formato (no la oferta de investigar)."""
    return msg.startswith("⚠️")


def offer_research(ctx: Context, req: dict[str, str]) -> str:
    tema = " ".join((req.get("tema") or "").split())[:90]
    code = hashlib.sha1(f"{tema}{iso(ctx.now)}".encode()).hexdigest()[:4]
    ctx.state.pedidos_investigar[code] = {"req": dict(req), "at": iso(ctx.now)}
    log.info("pedido de lista sin datos: se ofrece investigar #%s (%s)", code, tema)
    return (f"📋 «{tema}»: busqué en medios paraguayos (ABC, Última Hora, La Nación, D10, Tigo Sports, APF) y no "
            "encontré suficientes titulares para armar la lista sin inventar nada.\n\n"
            f"¿Querés que lo investigue con fuentes (ABC, APF, Transfermarkt, Wikipedia…)? Tocá «✅ investigar #{code}» "
            f"o «❌ investigar #{code}».\n\nTambién podés pasarme vos los datos: pedido: {tema} | jugador 1: dato | "
            "jugador 2: dato")


def handle_research(ctx: Context, ok: bool, code: str) -> bool:
    """✅ investigar: deja la tarea anotada como issue del repo (gratis) para investigarla con fuentes."""
    p = (ctx.state.pedidos_investigar or {}).pop(code, None)
    if p is None:
        _send(ctx, f"Ese pedido (#{code}) ya no está pendiente.", markup=_keyboard(ctx))
        return False
    req = dict(p.get("req") or {})
    if not ok:
        _send(ctx, f"Listo, no lo investigo (#{code}).", markup=_keyboard(ctx))
        return False
    url = _open_issue(ctx, req)
    where = f"Quedó anotado como tarea: {url}" if url else "Quedó anotado (no pude crear la tarea en GitHub)."
    _send(ctx, f"🔎 {where}\nAvisale a Claude en el proyecto para que lo investigue con fuentes verificables. "
               "Cuando esté la lista, la pieza te llega acá para aprobar con ✅/❌.", markup=_keyboard(ctx))
    return True


def _open_issue(ctx: Context, req: dict[str, str]) -> str:
    repo = ctx.settings.env.get("GITHUB_REPOSITORY", "")
    token = ctx.settings.secret("GITHUB_TOKEN")
    if not repo or not token:
        return ""
    tema = req.get("tema", "")
    body = "\n".join([
        "Pedido del editor por Telegram que necesita investigación antes de armar la pieza.", "",
        f"**Tema:** {tema}",
        f"**Datos que dio:** {req.get('texto') or '(ninguno)'}",
        f"**Formato:** {req.get('formato') or 'carrusel'} · **Equipo:** {req.get('equipo') or '-'}",
        f"**Indicación:** {req.get('nota') or '-'}", "",
        "Reglas: solo fuentes verificables (ABC, APF, Última Hora, Transfermarkt, Wikipedia…), fuente y año por dato, "
        "sin opiniones ni insultos; marcar lo que no se pueda verificar. Con la lista lista, mandar la pieza con el "
        "workflow `pedido` (datos separados por |) para aprobarla en Telegram.",
    ])
    try:
        r = ctx.notifier.client.post(f"https://api.github.com/repos/{repo}/issues",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Accept": "application/vnd.github+json"},
                                     json={"title": f"Investigar pedido: {tema}"[:120], "body": body,
                                           "labels": ["investigar"]})
        if r.status_code == 201:
            return str((r.json() or {}).get("html_url", ""))
        log.warning("no se pudo crear el issue de investigación: HTTP %s", r.status_code)
    except Exception as exc:  # noqa: BLE001
        log.warning("no se pudo crear el issue de investigación: %s", type(exc).__name__)
    return ""


def redo(ctx: Context, data: dict[str, Any], nota: str) -> tuple[bool, str]:
    """Rehace un pedido rechazado con la indicación del editor ("armá la lista", "más corto"…), sin inventar datos."""
    req = {"tema": str(data.get("tema") or ""), "texto": " | ".join(data.get("facts") or []),
           "formato": str(data.get("formato_pedido") or "carrusel"), "equipo": str(data.get("equipo") or ""),
           "fuente": str(data.get("fuente") or ""), "link": str(data.get("link") or ""),
           "fotos": str(data.get("carpeta_fotos") or ""), "nota": nota,
           "links_previos": ",".join(str(x) for x in data.get("links_investigados") or [])}
    return add(ctx, req, "rehacer")


def queued(ctx: Context) -> list[Any]:
    return [q for q in ctx.state.queue if q.dedupe_key.startswith(PREFIX)]


# ---- pedidos por nota de voz ----------------------------------------------------------------
MAX_AUDIO_SECONDS = 180          # notas más largas: se pide que lo escriba o lo parta
MAX_AUDIO_BYTES = 8 * 1024 * 1024
VOZ_TTL_HOURS = 12


def _tg(ctx: Context) -> tuple[str, str]:
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    return (f"https://api.telegram.org/bot{token}" if token else ""), ctx.settings.secret("TELEGRAM_CHAT_ID")


def _send(ctx: Context, text: str, reply_to: Any = None, markup: dict[str, object] | None = None) -> int | None:
    base, chat = _tg(ctx)
    if not base or not chat:
        ctx.notifier.send("INFO", text)
        return None
    body: dict[str, Any] = {"chat_id": chat, "text": text[:4000]}
    if reply_to:
        body["reply_to_message_id"] = reply_to
    if markup is not None:
        body["reply_markup"] = markup
    try:
        r = ctx.notifier.client.post(f"{base}/sendMessage", json=body)
        return int(((r.json() or {}).get("result") or {}).get("message_id", 0)) or None
    except Exception as exc:  # noqa: BLE001
        log.info("telegram (pedido por voz): %s", type(exc).__name__)
        return None


def _keyboard(ctx: Context) -> dict[str, object]:
    from ..notify import approvals
    return approvals.keyboard(approvals.pending_jobs(ctx), list((ctx.state.pedidos_voz or {}).keys()),
                              list((ctx.state.pedidos_investigar or {}).keys()))


def _transcriber(ctx: Context) -> Any:
    if hasattr(ctx.writer, "transcribe_pedido"):
        return ctx.writer
    key = ctx.settings.secret("GEMINI_API_KEY")
    if not key:
        return None
    from ..ai.gemini import GeminiAI
    return GeminiAI(ctx.settings.section("ai"), key)


def _download(ctx: Context, file_id: str) -> bytes:
    base, _ = _tg(ctx)
    r = ctx.notifier.client.get(f"{base}/getFile", params={"file_id": file_id})
    path = ((r.json() or {}).get("result") or {}).get("file_path") if r.status_code == 200 else None
    if not path:
        raise RuntimeError(f"getFile respondió {r.status_code}")
    token = ctx.settings.secret("TELEGRAM_BOT_TOKEN")
    f = ctx.notifier.client.get(f"https://api.telegram.org/file/bot{token}/{path}", timeout=60)
    if f.status_code != 200:
        raise RuntimeError(f"descarga respondió {f.status_code}")
    return f.content


def entendi(req: dict[str, str], code: str) -> str:
    facts = split_facts(req.get("texto", ""))
    lines = [f"🎙️ Entendí este pedido (#{code}):", "", f"Tema: {req.get('tema')}"]
    lines += ["Datos:", *[f"• {f}" for f in facts]] if facts else ["Datos: (ninguno)"]
    lines.append(f"Formato: {req.get('formato') or 'carrusel'}")
    if req.get("equipo"):
        lines.append(f"Equipo: {req['equipo']}")
    if req.get("fuente"):
        lines.append(f"Fuente: {req['fuente']}")
    if req.get("formato") == "alerta":
        lines.append(f"Alerta: {req.get('jugador') or 'jugador a detectar'} · "
                     f"{'confirmado' if str(req.get('estado', '')).startswith('conf') else 'rumor (sin confirmar)'}"
                     + (f" · cifra {req['cifra']}" if req.get("cifra") else ""))
    lines += ["", f"¿Lo armo así? Tocá «✅ pedido #{code}» o «❌ pedido #{code}», o respondé sí / no a este mensaje.",
              "Si entendí mal, tocá ❌ y mandalo de nuevo (o escribilo: pedido: tema | dato | dato)."]
    return "\n".join(lines)


def handle_voice(ctx: Context, voice: dict[str, Any]) -> bool:
    """Transcribe la nota de voz y pide confirmación de lo entendido. True si quedó esperando el ✅."""
    msg_id = voice.get("message_id")
    escribilo = "Escribilo así: pedido: tema | dato 1 | dato 2"
    if int(voice.get("duration") or 0) > MAX_AUDIO_SECONDS or int(voice.get("file_size") or 0) > MAX_AUDIO_BYTES:
        _send(ctx, f"⚠️ El audio es muy largo (máx. {MAX_AUDIO_SECONDS // 60} min): partilo en dos. {escribilo}", msg_id)
        return False
    ai = _transcriber(ctx)
    if ai is None:
        _send(ctx, f"⚠️ No puedo escuchar audios: falta el secreto GEMINI_API_KEY. {escribilo}", msg_id)
        return False
    try:
        audio = _download(ctx, str(voice.get("file_id", "")))
        out = ai.transcribe_pedido(audio, str(voice.get("mime_type") or "audio/ogg"))
    except Exception as exc:  # noqa: BLE001 - sin cupo, red o salida inválida: se avisa y listo
        cupo = "429" in str(exc) or "sin cupo" in str(exc)
        log.warning("pedido por voz: no se pudo transcribir (%s)", str(exc)[:120])
        _send(ctx, ("⚠️ Ahora no tengo cupo gratis para escuchar audios. " if cupo else
                    "⚠️ No pude entender el audio. ") + escribilo, msg_id)
        return False
    if not out.tema.strip():
        _send(ctx, f"⚠️ No entendí un pedido en el audio. Escuché: «{out.transcripcion[:300]}». {escribilo}", msg_id)
        return False
    req = {"tema": out.tema.strip(), "texto": " | ".join(d.strip() for d in out.datos if d.strip()),
           "formato": out.formato, "equipo": out.equipo.strip(), "fuente": out.fuente.strip()}
    if out.formato == "alerta":
        from .alerta import big_figure
        req.update({"jugador": out.jugador.strip(), "estado": out.estado.strip(),
                    "cifra": big_figure(out.cifra) if out.cifra.strip() else ""})   # «7.500.000 dólares» → $7.5M
    code = hashlib.sha1(str(voice.get("file_unique_id") or voice.get("file_id")).encode()).hexdigest()[:4]
    ctx.state.pedidos_voz[code] = {"req": req, "at": iso(ctx.now), "transcripcion": out.transcripcion[:1000]}
    sent = _send(ctx, entendi(req, code), msg_id, _keyboard(ctx))
    ctx.state.pedidos_voz[code]["msg_id"] = sent
    return True


def entendi_captura(req: dict[str, str], code: str, foto: bool | str | None = None) -> str:
    base = entendi(req, code).replace("🎙️ Entendí este pedido", "🖼️ Entendí esta noticia de tu captura", 1)
    nota = ("Reescribo solo los datos (no copio la redacción del medio) y cito la fuente.")
    if foto is True:
        nota += (f" Recorté la foto de tu captura y la uso en la pieza con el crédito visible «Foto: {req.get('fuente') or '…'}» "
                 "(decisión tuya).")
    elif isinstance(foto, str) and foto:   # motivo concreto de por qué no se usó la foto de la captura
        nota += (f" No usé la foto de la captura: {foto}. Va con la ilustración. Si querés foto, mandala aparte con "
                 "«foto: X | crédito: Y» o mandá otra captura donde la foto se vea más grande.")
    return base.replace("\n\n¿Lo armo así?", f"\n\n{nota}\n\n¿Lo armo así?", 1)


def handle_screenshot(ctx: Context, file: dict[str, Any], msg_id: Any, *, forced: bool) -> bool:
    """Captura de una noticia → lee titular, datos y medio con Gemini visión y pide ✅ como un audio. True si la tomó
    como captura (se respondió algo); False si no lo parece y conviene seguir con el flujo de fotos."""
    ai = _transcriber(ctx)
    if ai is None or not hasattr(ai, "leer_captura"):
        if forced:
            _send(ctx, "⚠️ No puedo leer capturas: falta el secreto GEMINI_API_KEY. Escribilo así: "
                       "pedido: tema | dato 1 | dato 2", msg_id)
            return True
        return False
    try:
        image = _download(ctx, str(file.get("file_id", "")))
        mime = "image/png" if image[:4] == b"\x89PNG" else "image/jpeg"
        out = ai.leer_captura(image, mime)
    except Exception as exc:  # noqa: BLE001 - sin cupo, red o salida inválida: se avisa o se sigue como foto
        cupo = "429" in str(exc) or "sin cupo" in str(exc)
        log.warning("captura: no se pudo leer (%s)", str(exc)[:120])
        if forced:
            _send(ctx, ("⚠️ Ahora no tengo cupo gratis para leer capturas. " if cupo else "⚠️ No pude leer la captura. ")
                  + "Escribilo así: pedido: tema | dato 1 | dato 2", msg_id)
            return True
        return False
    datos = [d.strip() for d in out.datos if d.strip()]
    titulos = [t.strip() for t in out.titulos]
    if not out.legible or not datos or not out.titular.strip():
        if forced:
            _send(ctx, "⚠️ No pude leer la captura (se ve cortada o borrosa). Mandala de nuevo más nítida o escribilo: "
                       "pedido: tema | dato 1 | dato 2", msg_id)
            return True
        return False
    fecha = out.fecha.strip()
    medio = out.medio.strip()
    req = {"tema": fit_title(out.titular, 60), "texto": " | ".join(datos[:5]), "formato": "carrusel",
           "equipo": out.equipo.strip(), "fuente": f"{medio} ({fecha})" if medio and fecha else medio,
           "titulos": " | ".join(titulos[:5]) if len(titulos) >= len(datos[:5]) else ""}
    prot = [str(x).strip() for x in out.protagonistas][:5]
    if len(prot) == len(datos[:5]) and any(prot):
        req["protagonistas"] = json.dumps(prot, ensure_ascii=False)   # uno por dato (alineado), "" si no es persona
    code = hashlib.sha1(str(file.get("file_unique_id") or file.get("file_id")).encode()).hexdigest()[:4]
    entry: dict[str, Any] = {"req": req, "at": iso(ctx.now), "origen": "captura", "medio": medio}
    ctx.state.pedidos_voz[code] = entry
    from ..media.crop import extract_photo
    crop, motivo = extract_photo(image, [int(v) for v in out.foto] if out.foto else None,
                                  [int(v) for v in out.logo] if out.logo else None)
    log.info("captura: foto %s", "recortada" if crop else f"no usada ({motivo})")
    if crop is not None:   # la foto de la captura que eligió el editor: se guarda y va en la pieza (docs/CAPTURAS.md)
        folder = f"captura-{code}"
        dest = ctx.store.root / "fotos" / folder
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "captura.jpg").write_bytes(crop)
        entry["carpeta"] = folder
        req["fotos"] = folder
    if _save_personas(ctx, image, out.personas, code, entry):
        req["fotos"] = entry["carpeta"]
    entry["foto_motivo"] = motivo
    foto: bool | str = True if crop is not None else motivo
    if req["fuente"]:
        text = entendi_captura(req, code, foto)
    else:
        entry["falta_fuente"] = True
        text = (entendi_captura(req, code, foto).split("\n\n¿Lo armo así?")[0]
                + "\n\n❓ No pude identificar el medio en la captura. Respondé a este mensaje con el nombre "
                  "(por ejemplo: ABC Color) y te pido el ✅.")
    entry["msg_id"] = _send(ctx, text, msg_id, _keyboard(ctx))
    return True


def _save_personas(ctx: Context, image: bytes, personas: list[Any], code: str, entry: dict[str, Any]) -> bool:
    """Recorta a cada persona que el pie de foto o el texto de la captura identifica con su posición (nunca por la
    cara) y guarda el recorte en fotos/captura-<código>/personas/<nombre>.jpg para el slide de ese dato."""
    from ..media.crop import crop_person
    saved: list[str] = []
    for item in personas[:4]:
        name = str(getattr(item, "nombre", "") or "").strip()
        box = [int(v) for v in (getattr(item, "caja", None) or [])]
        data = crop_person(image, box) if name and len(name.split()) >= 2 else None
        if data is None:
            continue
        dest = ctx.store.root / "fotos" / f"captura-{code}" / "personas"
        dest.mkdir(parents=True, exist_ok=True)
        (dest / f"{slug(name, 60)}.jpg").write_bytes(data)
        saved.append(name)
    if saved:
        entry["carpeta"] = f"captura-{code}"
        entry["personas"] = saved
    return bool(saved)


def set_captura_fuente(ctx: Context, code: str, text: str) -> bool:
    """El editor aclara el medio de una captura que no lo mostraba."""
    p = (ctx.state.pedidos_voz or {}).get(code)
    medio = re.sub(r"^\s*(fuente|medio)\s*[:=]\s*", "", text, flags=re.I).strip()[:80]
    if p is None or not p.get("falta_fuente") or not medio:
        return False
    p["req"]["fuente"] = p["medio"] = medio
    p.pop("falta_fuente", None)
    p["msg_id"] = _send(ctx, entendi_captura(p["req"], code, True if p.get("carpeta") else (p.get("foto_motivo") or None)), p.get("msg_id"),
                        _keyboard(ctx)) or p.get("msg_id")
    return True


def handle_confirmation(ctx: Context, ok: bool, code: str) -> bool:
    """✅/❌ a lo entendido de un audio. Con ✅ se encola el pedido (después viene la aprobación de la pieza)."""
    p = (ctx.state.pedidos_voz or {}).pop(code, None)
    if p is None:
        _send(ctx, f"Ese pedido (#{code}) ya no está pendiente.", markup=_keyboard(ctx))
        return False
    if ok and p.get("falta_fuente"):
        ctx.state.pedidos_voz[code] = p
        _send(ctx, "Antes del ✅ necesito el medio de la noticia: respondé a la captura con el nombre "
                   "(por ejemplo: ABC Color).", p.get("msg_id"), _keyboard(ctx))
        return False
    if not ok and p.get("carpeta"):
        import shutil
        shutil.rmtree(ctx.store.root / "fotos" / str(p["carpeta"]), ignore_errors=True)
    if ok and p.get("carpeta"):   # el crédito visible es el medio que se leyó en la captura (o el que aclaró el editor)
        credit = str(p.get("medio") or p["req"].get("fuente") or "captura del editor")
        folder = ctx.store.root / "fotos" / str(p["carpeta"])
        (folder / "captura.txt").write_text(credit, encoding="utf-8")
        for img in (folder / "personas").glob("*.jpg"):   # recortes de personas: mismo crédito (el medio)
            img.with_suffix(".txt").write_text(credit, encoding="utf-8")
    if not ok:
        _send(ctx, f"❌ Pedido #{code} descartado. Mandalo de nuevo cuando quieras.", p.get("msg_id"), _keyboard(ctx))
        return False
    added, msg = add(ctx, dict(p["req"]), str(p.get("origen") or "voz"))
    _send(ctx, f"{msg}\n\n{AYUDA}" if needs_help(msg) else msg, p.get("msg_id"), _keyboard(ctx))
    return added


def expire_voice(ctx: Context) -> None:
    for code, p in list((ctx.state.pedidos_voz or {}).items()):
        at = parse_iso(p.get("at"))
        if at is None or ctx.now - at > timedelta(hours=VOZ_TTL_HOURS):
            del ctx.state.pedidos_voz[code]
    for code, p in list((ctx.state.pedidos_investigar or {}).items()):
        at = parse_iso(p.get("at"))
        if at is None or ctx.now - at > timedelta(hours=INVESTIGAR_TTL_HOURS):
            del ctx.state.pedidos_investigar[code]
