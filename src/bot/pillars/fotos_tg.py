"""Fotos que manda el editor por Telegram (pensado para el celular).

- Carpeta = equipo ("olimpia") o PERSONA ("gustavo-gomez", nombre exacto). El bot elige por pertinencia (jugador de la
  pieza > equipo) y rota las fotos (la que hace más que no se usa primero): ver media/own_photos.py.
- Si una pieza nombra a un protagonista sin foto libre ni guardada, sale igual con la ilustración y el bot pregunta
  «¿Tenés foto de X?»: la foto respondida (con «crédito: Y») se guarda y la pieza se rehace para ✅/❌.
- Imagen sin pie (o con pie «captura») = captura de una noticia: Gemini visión lee los datos y el medio (pedido.py).
- «fotos» (texto) lista qué personas y clubes tienen fotos y a quiénes les faltan.

- Foto con pie "foto: olimpia | crédito: ABC Color" (o solo "olimpia | ABC Color") → se guarda en la rama
  bot-state, en fotos/olimpia/, con su .txt de crédito. Se usa en las piezas siguientes de ese equipo.
- Foto con pie "pedido: tema | dato | dato" → se guarda en la carpeta del pedido y se arma esa pieza con ella.
- Foto sin pie → el bot pregunta de qué equipo es; se responde (deslizando sobre la foto) "foto: olimpia".
Solo del chat autorizado (lo filtra approvals.poll), JPEG o PNG, hasta 10 MB. Nunca va a main.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from ..clock import iso, parse_iso
from ..context import Context
from ..media import own_photos, screenshot
from ..state.models import TERMINAL, Job, JobState
from . import pedido

log = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
PENDING_TTL_HOURS = 24
PEDIDA_TTL_HOURS = 48
FALTANTES_DAYS = 30
CAPTURE_RE = re.compile(r"^\s*(captura|noticia)\b", re.I)
# «crédito: AFP», «Crédito AFP» (sin dos puntos, como se escribe en el celular), «fuente: X», «foto: olimpia»
KEY_RE = re.compile(r"^\s*(fotos?|equipo|carpeta|cr[eé]dito|fuente|autor)(?:\s*[:=]\s*|(?<=dito)\s+(?:[-–—]\s*)?)(.+?)\s*$", re.I)


def parse_caption(text: str) -> tuple[str, str]:
    """'foto: olimpia | crédito: ABC Color' o 'olimpia | ABC Color' → (carpeta, crédito)."""
    folder, credit, loose = "", "", []
    for raw in re.split(r"[\n|]", text or ""):
        part = raw.strip()
        if not part:
            continue
        m = KEY_RE.match(part)
        if m:
            key = m.group(1).lower()
            if key.startswith(("foto", "equipo", "carpeta")):
                folder = m.group(2)
            else:
                credit = m.group(2)
        else:
            loose.append(part)
    if not folder and loose:
        folder = loose.pop(0)
        if re.match(r"\s*cr[eé]ditos?\b", folder, re.I):   # «Créditos AFP»: nunca una carpeta, es el crédito
            credit, folder = credit or re.sub(r"^\s*cr[eé]ditos?\s*[-–—:=]?\s*", "", folder, flags=re.I), ""
    if not credit and loose:
        credit = loose.pop(0)
    credit = re.sub(r"^fotos?:\s*", "", credit, flags=re.I).strip()[:80]
    return (pedido.slug(folder, 60) if folder else ""), credit


def root(ctx: Context) -> Path:
    return ctx.store.root / "fotos"


def _file_of(m: dict[str, Any]) -> dict[str, Any] | None:
    if m.get("photo"):
        return dict(m["photo"][-1])   # la versión más grande
    doc = m.get("document") or {}
    if str(doc.get("mime_type", "")) in ("image/jpeg", "image/png"):
        return dict(doc)
    return None


def is_photo(m: dict[str, Any]) -> bool:
    return _file_of(m) is not None


def save(ctx: Context, file: dict[str, Any], folder: str, credit: str) -> Path:
    if int(file.get("file_size") or 0) > MAX_BYTES:
        raise ValueError("la foto pesa más de 10 MB")
    data = pedido._download(ctx, str(file.get("file_id", "")))
    if len(data) > MAX_BYTES:
        raise ValueError("la foto pesa más de 10 MB")
    if data[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    else:
        raise ValueError("solo acepto fotos JPEG o PNG")
    if screenshot.looks_like_screenshot(data):   # captura de una nota: solo la fotografía, nunca la captura entera
        crop, motivo = screenshot.isolate_photo(data)
        if crop is None:
            raise ValueError(f"parece una captura de pantalla y no pude aislar la foto ({motivo}). Mandame la foto sola "
                             "(guardala o recortala) para no publicar la captura entera")
        data, ext = crop, ".jpg"
        log.info("captura de pantalla recortada a la foto principal (%d bytes)", len(data))
    dest = root(ctx) / folder
    dest.mkdir(parents=True, exist_ok=True)
    stamp = ctx.clock.to_local(ctx.now).strftime("%Y%m%d-%H%M%S")
    uid = re.sub(r"[^A-Za-z0-9]", "", str(file.get("file_unique_id") or ""))[:8] or "tg"
    path = dest / f"{stamp}-{uid}{ext}"
    path.write_bytes(data)
    path.with_suffix(".txt").write_text(credit or own_photos.NO_CREDIT, encoding="utf-8")
    log.info("foto de Telegram guardada en fotos/%s/%s", folder, path.name)
    return path


def _saved_msg(folder: str, credit: str) -> str:
    who = (f"Crédito: {credit}." if credit else
           f"Sin crédito: va como «{own_photos.NO_CREDIT}» (si es de otro, mandala de nuevo con «crédito: …»).")
    return f"📷 Guardada para {folder}. {who} La uso (rotando con las otras) en las piezas de {folder}."


def handle(ctx: Context, messages: list[dict[str, Any]]) -> int:
    """Guarda las fotos recibidas. Un álbum comparte el pie de la primera foto. Devuelve cuántas guardó."""
    saved = 0
    captions: dict[str, str] = {m["media_group_id"]: str(m.get("caption") or "")
                                for m in messages if m.get("media_group_id") and m.get("caption")}
    pedidos: dict[str, tuple[dict[str, str], Any]] = {}
    for m in messages:
        file = _file_of(m)
        if file is None:
            continue
        caption = str(m.get("caption") or captions.get(str(m.get("media_group_id") or ""), ""))
        msg_id = m.get("message_id")
        reply_to = str((m.get("reply_to_message") or {}).get("message_id") or "")
        if reply_to in (ctx.state.fotos_pedidas or {}):
            saved += handle_requested(ctx, m, file, caption, reply_to)
            continue
        if (not caption.strip() or CAPTURE_RE.match(caption)) and not m.get("media_group_id") \
                and pedido.handle_screenshot(ctx, file, msg_id, forced=bool(caption.strip())):
            continue   # era la captura de una noticia: se armó el pedido (o se avisó por qué no)
        if pedido.is_pedido(caption):
            req = pedido.parse_message(caption)
            folder = pedido.slug(req.get("fotos") or req.get("equipo") or req.get("tema") or "", 60)
            credit = ""
            for line in re.split(r"[\n|]", caption):
                km = KEY_RE.match(line)
                if km and not km.group(1).lower().startswith(("foto", "equipo", "carpeta")):
                    credit = km.group(2)[:80]
        else:
            folder, credit = parse_caption(caption)
            req = {}
        if not folder:
            open_key = latest_request(ctx)   # hay un «¿Tenés foto de X?» abierto: la foto suelta es para esa pieza
            if open_key is not None and not m.get("media_group_id"):
                req = ctx.state.fotos_pedidas[open_key]
                if explicit_credit(caption):
                    saved += handle_requested(ctx, m, file, caption, open_key)
                else:   # sin crédito no se asume uno: se pregunta antes de guardarla
                    _hold(ctx, m, file, pedida=open_key)
                    pedido._send(ctx, f"📷 ¿Es para la pieza #{_code_of(ctx, req)} de {req['persona']}? Respondé con "
                                      "el crédito (por ejemplo «crédito: BBC») y la uso para rehacerla.", msg_id)
                continue
            _hold(ctx, m, file)
            continue
        try:
            save(ctx, file, folder, credit)
        except Exception as exc:  # noqa: BLE001 - una foto rota no tumba el run
            pedido._send(ctx, f"⚠️ No pude guardar la foto: {str(exc)[:150]}.", msg_id)
            continue
        saved += 1
        if req:
            req["fotos"] = folder
            key = str(m.get("media_group_id") or msg_id)
            pedidos.setdefault(key, (req, msg_id))   # un álbum = un solo pedido
        elif not m.get("media_group_id") or caption:
            pedido._send(ctx, _saved_msg(folder, credit), msg_id)
    for req, msg_id in pedidos.values():
        ok, text = pedido.add(ctx, req, "telegram")
        pedido._send(ctx, f"{text}\n\n{pedido.AYUDA}" if pedido.needs_help(text) else text, msg_id,
                     pedido._keyboard(ctx))
    return saved


def _hold(ctx: Context, m: dict[str, Any], file: dict[str, Any], pedida: str = "") -> None:
    """Foto sin pie: queda esperando la carpeta. Un álbum es UNA unidad: se pregunta una sola vez y todas sus
    fotos se guardan con la respuesta (la respuesta puede venir sobre cualquiera de ellas)."""
    pend = ctx.state.fotos_pendientes
    msg_id = str(m.get("message_id"))
    gid = str(m.get("media_group_id") or "")
    mates = [k for k, v in pend.items() if gid and v.get("group") == gid]
    if mates:   # otra foto del mismo álbum (puede llegar en otra tanda): se suma sin volver a preguntar
        files = [*pend[mates[0]].get("files", []), file]
        for k in mates:
            pend[k]["files"] = files
        pend[msg_id] = {"files": files, "group": gid, "at": iso(ctx.now)}
        return
    pend[msg_id] = {"files": [file], "file": file, "group": gid, "at": iso(ctx.now),
                    "credit": explicit_credit(str(m.get("caption") or "")), "pedida": pedida}
    if not pedida:
        pedido._send(ctx, ASK_ONE if not gid else ASK_ALBUM, m.get("message_id"))


ASK_ONE = ("📷 ¿De qué equipo o tema es esta foto? Respondé deslizando sobre la foto, con tus palabras "
           "(«Cerro Porteño, fixture Apertura 2027. Fuente: el club») o así: foto: olimpia | crédito: ABC Color")
ASK_ALBUM = ("📷 Recibí un álbum. ¿De qué equipo o tema son estas fotos? Respondé UNA vez (sobre cualquiera), con tus "
             "palabras («Cerro Porteño, fixture Apertura 2027. Fuente: el club») o así: foto: olimpia | crédito: ABC "
             "Color. Se guardan todas juntas.")
OFFICIAL_RE = re.compile(r"\b(club|cuenta oficial|perfil oficial|oficial|instagram del club)\b", re.I)
SOURCE_RE = re.compile(r"\b(?:fuente|cr[eé]dito|autor|foto de|v[ií]a)\s*[:=\-]?\s*(.+)$", re.I | re.S)


def _known_clubs(ctx: Context) -> list[str]:
    v = getattr(ctx, "visuals", None)
    if v is None:
        return []
    names = [*getattr(v, "club_colors", {}).keys(), *getattr(v, "aliases", {}).values()]
    return sorted({str(n) for n in names if n}, key=len, reverse=True)


def parse_reply(ctx: Context, text: str) -> dict[str, str]:
    """Respuesta a «¿de qué equipo o tema?». Formato corto («foto: olimpia | crédito: X») o lenguaje libre
    («Cerro porteño, fixture apertura 2027. Fuente: el club mismo lo publicó…») → {folder, credit, equipo, tema}."""
    text = (text or "").strip()
    parts = [p.strip() for p in re.split(r"[\n|]", text) if p.strip()]
    keyed = [KEY_RE.match(p) for p in parts]
    explicit = any(k and k.group(1).lower().startswith(("foto", "equipo", "carpeta")) for k in keyed)
    loose = [p for p, k in zip(parts, keyed, strict=True) if not k]
    has_credit_key = any(k and not k.group(1).lower().startswith(("foto", "equipo", "carpeta")) for k in keyed)
    if explicit or (len(parts) > 1 and not (has_credit_key or len(loose) >= 3)):
        folder, credit = parse_caption(text)   # «foto: olimpia | crédito: X» y «olimpia | ABC Color»
        return {"folder": folder, "credit": credit, "equipo": "", "tema": ""}
    if len(parts) > 1:   # «Cerro porteño | fixture 2027 | Fuente: cuenta oficial del club»: equipo | tema | fuente
        credit_raw = next((k.group(2) for k in keyed if k and not k.group(1).lower().startswith(("foto", "equipo", "carpeta"))),
                          loose[2] if len(loose) >= 3 else "")
        equipo, tema = loose[0].title(), " ".join(loose[1:2])
        credit = f"{equipo} (cuenta oficial)" if credit_raw and OFFICIAL_RE.search(credit_raw) else credit_raw[:60]
        return {"folder": pedido.slug(f"{equipo} {tema}".strip(), 60), "credit": credit, "equipo": equipo, "tema": tema[:80]}
    src = SOURCE_RE.search(text)
    head = (text[: src.start()] if src else text).strip(" .,;:-–\n")
    raw_credit = (src.group(1) if src else "").strip(" .\n")
    fold = pedido._fold
    equipo, tema = "", ""
    for club in _known_clubs(ctx):   # arranca con un club conocido: ese es el equipo, el resto es el tema
        if fold(head).startswith(fold(club)) and (len(head) == len(club) or not fold(head)[len(club)].isalnum()):
            equipo, tema = head[: len(club)].title(), head[len(club):].strip(" .,;:-–")
            break
    if not equipo:
        pieces = re.split(r"\s*[,;:]\s*|\s+-\s+", head, maxsplit=1)
        equipo = pieces[0].strip().title()
        tema = (pieces[1] if len(pieces) > 1 else "").strip(" .,;:-–")
    credit = raw_credit
    if raw_credit and equipo and OFFICIAL_RE.search(raw_credit):
        credit = f"{equipo} (cuenta oficial)"
    credit = re.sub(r"^(de|del|el|la|los|las)\s+", "", credit, flags=re.I)[:60].strip(" .")
    folder = pedido.slug(f"{equipo} {tema}".strip(), 60) if equipo or tema else ""
    return {"folder": folder, "credit": credit, "equipo": equipo, "tema": tema[:80]}


MAKE_VERB = r"(?:crea|cre[aá]|cre[aá]me|prepar[aá]|prepara|prepar[aá]me|arm[aá]|arma|arm[aá]me|hac[eé]|hace|haceme|gener[aá]|genera)"
MAKE_NOUN = r"(?:contenido|carrusel|pieza|post|publicaci[oó]n)"
MAKE_RE = re.compile(
    rf"^\s*(?:(?:por favor|porfa)\s*[,.]?\s*)?{MAKE_VERB}\s+(?:(?:el|la|un|una|los|las)\s+)?({MAKE_NOUN})\b"
    r"(?:\s*[,;:.\-–]*\s*(?:(?:el|la|un|una)\s+)?(?:contenido|carrusel|pieza|post|publicaci[oó]n)\b)*"   # «crea contenido, carrusel»
    r"\s*[,;:]?\s*(?:(?:de la|de los|de las|del|de|sobre|con)\s+(.+?))?\s*[.!]?\s*$",
    re.I)
LOTE_TTL_HOURS = 24


def is_make_command(text: str) -> bool:
    """«Crea el contenido», «prepará el carrusel del fixture de Cerro Porteño»: pedido con las fotos recién cargadas."""
    return bool(MAKE_RE.match(text or "")) and len((text or "").split()) <= 16


def prepare_album(ctx: Context, folder: str) -> list[str]:
    """Lee cada imagen del lote con Gemini visión (gratis): recorta la foto principal (sin la pantalla del celular) y
    devuelve los datos que se leen. Sin cupo o sin clave, deja las imágenes como están y devuelve []."""
    ai = pedido._transcriber(ctx)
    if ai is None or not hasattr(ai, "leer_captura"):
        return []
    from ..media.crop import extract_photo
    facts: list[str] = []
    for photo in own_photos.photos_in([root(ctx)], folder)[:4]:
        path = photo.path
        data = path.read_bytes()
        try:
            out = ai.leer_captura(data, "image/png" if data[:4] == b"\x89PNG" else "image/jpeg")
        except Exception as exc:  # noqa: BLE001 - sin cupo o salida inválida: se sigue con lo que hay
            log.warning("álbum: no se pudo leer %s (%s)", path.name, str(exc)[:100])
            continue
        facts += [str(d).strip() for d in out.datos if str(d).strip()][:3]
        crop, why = extract_photo(data, [int(v) for v in out.foto] if out.foto else None,
                                  [int(v) for v in out.logo] if out.logo else None)
        if crop is not None:
            new = path.with_suffix(".jpg")
            new.write_bytes(crop)
            if new != path:   # era PNG: la copia recortada es JPG y hereda el crédito
                if path.with_suffix(".txt").exists():
                    path.with_suffix(".txt").rename(new.with_suffix(".txt"))
                path.unlink()
        else:
            log.info("álbum: %s se usa sin recortar (%s)", path.name, why)
    return list(dict.fromkeys(facts))[:5]


def read_fixture(ctx: Context, folder: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Lee con Gemini visión los partidos de las capturas del lote. Solo entran los que se leen con certeza (los dos
    clubes y su orden); los demás se cuentan aparte para preguntarle al editor. ([partidos], [fechas dudosas])."""
    from . import fixture
    ai = pedido._transcriber(ctx)
    if ai is None or not hasattr(ai, "leer_fixture"):
        return [], []
    rows: dict[tuple[int, str, str], dict[str, Any]] = {}
    dudas: list[str] = []
    for photo in own_photos.photos_in([root(ctx)], folder)[:4]:
        data = photo.path.read_bytes()
        try:
            out = ai.leer_fixture(data, "image/png" if data[:4] == b"\x89PNG" else "image/jpeg")
        except Exception as exc:  # noqa: BLE001 - sin cupo o salida inválida: se pregunta en vez de inventar
            log.warning("fixture: no se pudo leer %s (%s)", photo.path.name, str(exc)[:100])
            continue
        for p in out.partidos if out.legible else []:
            home, away = p.izquierda.strip(), p.derecha.strip()
            if not (p.seguro and home and away):
                dudas.append(f"fecha {p.fecha_n}" if p.fecha_n else "un partido")
                continue
            fecha, hora = fixture._when(f"{p.dia} {p.hora}")
            rows.setdefault((p.fecha_n, home, away), {"n": p.fecha_n, "home": home, "away": away, "fecha": fecha,
                                                      "hora": hora})
    return sorted(rows.values(), key=lambda r: (r["n"] or 999)), list(dict.fromkeys(dudas))


FIXTURE_ASK = ("📅 No pude leer con certeza los partidos de las capturas (por ejemplo, si solo se ven escudos). No los "
               "invento: pasámelos en texto, uno por dato, así:\n\npedido: {tema} | Fecha 1: Cerro Porteño vs Libertad "
               "(dom 25/01 16:00) | Fecha 2: Olimpia vs Cerro Porteño\nformato: fixture\nequipo: {club}\n\n"
               "La fecha y la hora son opcionales; el local va primero.")


def make_request(ctx: Context, text: str) -> tuple[dict[str, str] | None, str]:
    """(pedido, aviso). Usa el último lote de fotos (24 h) como material; el tema sale de la frase o de la respuesta
    que dio el editor al guardarlas, y la fuente es la que indicó. Sin material ni datos no arma nada."""
    m = MAKE_RE.match(text or "")
    noun = (m.group(1) if m else "").lower()
    tail = (m.group(2) if m else "") or ""
    if (ctx.state.fotos_pendientes or {}) and not ctx.state.fotos_orden.get("running"):
        # llegó la orden antes de guardar las fotos (hay un álbum esperando la respuesta): se recuerda y se ejecuta
        # apenas el editor diga de qué son (handle_reply)
        ctx.state.fotos_orden = {"text": text, "at": iso(ctx.now)}
        return None, ("📝 Anotado. Apenas me digas de qué son las fotos (respondé sobre el álbum), armo el carrusel "
                      "sin que lo repitas.")
    lote = dict(ctx.state.fotos_lote or {})
    at = parse_iso(lote.get("at"))
    if lote and (at is None or ctx.now - at > timedelta(hours=LOTE_TTL_HOURS)):
        lote = {}
    equipo = str(lote.get("equipo") or "")
    tema = tail.strip(" .")
    for club in _known_clubs(ctx):   # el club que nombra la frase, bien escrito
        i = pedido._fold(tema).find(pedido._fold(club))
        if i >= 0:
            equipo = equipo or tema[i: i + len(club)].title()
            tema = tema[:i] + tema[i: i + len(club)].title() + tema[i + len(club):]
            break
    tema = (tema[:1].upper() + tema[1:]) if tema else (
        f"{lote.get('tema')} de {equipo}".strip() if lote.get("tema") and equipo else str(lote.get("tema") or ""))
    if not lote:
        return None, ("📷 No tengo fotos recientes para armarlo. Mandame las imágenes (sin pie) y respondé de qué son, "
                      "o escribí: pedido: tema | dato | dato")
    if not tema:
        return None, "¿De qué es el contenido? Decime el tema, por ejemplo: «prepará el carrusel del fixture de Cerro»."
    folder = str(lote["folder"])
    from . import alerta as alerta_mod
    from . import fixture
    if fixture.is_fixture_topic(tema):   # fixtures y calendarios: diseño de la agenda; las capturas no van de fondo
        rows, dudas = read_fixture(ctx, folder)
        if not rows:
            return None, FIXTURE_ASK.format(tema=tema, club=equipo or "Cerro Porteño")
        aviso = (f" No incluí {len(dudas)} partido(s) que no pude leer con certeza ({', '.join(dudas[:5])}): pasámelos "
                 "en texto y los sumo.") if dudas else ""
        req = {"tema": tema[:90], "texto": " | ".join(fixture.line_of(r) for r in rows), "formato": "fixture",
               "equipo": equipo, "fuente": str(lote.get("credit") or "")}
        return req, f"🛠️ Armo «{tema}» con {len(rows)} partido(s) leídos de tus capturas.{aviso}"
    facts = prepare_album(ctx, folder)
    credit = str(lote.get("credit") or "")
    if not facts:   # solo lo que dijo el editor: el tema y quién lo publicó
        facts = [f"{tema}: publicado por {credit or 'la fuente indicada'}."]
    req = {"tema": tema[:90], "texto": " | ".join(facts), "formato": "post" if noun == "post" else "carrusel",
           "equipo": equipo, "fotos": folder if alerta_mod.find_person(tema) else "", "fuente": credit}
    usa = "con las fotos que cargaste" if req["fotos"] else "usando tus capturas solo para leer los datos"
    return req, f"🛠️ Armo «{tema}» {usa} (fuente: {credit or 'sin indicar'})."


CREDIT_RE = re.compile(r"(?:cr[eé]dito|fuente|autor)\s*[:=]\s*([^\n|]+)", re.I)
CREDIT_LINE_RE = re.compile(r"(?:^|\n)\s*cr[eé]dito\s+(?:[-–—]\s*)?([^\n|]+)", re.I)


def explicit_credit(text: str) -> str:
    """Solo el crédito escrito como «crédito: X» (o fuente/autor), aunque vaya al final de una frase."""
    got = CREDIT_RE.search(text or "") or CREDIT_LINE_RE.search(text or "")
    return got.group(1).strip(" .")[:80] if got else ""


def open_requests(ctx: Context) -> list[tuple[str, dict[str, Any]]]:
    """Pedidos de foto «¿Tenés foto de X?» todavía abiertos (pieza sin cerrar), el más reciente primero. Uno por pieza."""
    seen: set[str] = set()
    out: list[tuple[str, dict[str, Any]]] = []
    for k, v in sorted((ctx.state.fotos_pedidas or {}).items(), key=lambda kv: str(kv[1].get("at") or ""), reverse=True):
        job = ctx.state.jobs.get(str(v.get("job")))
        if job is None or str(v.get("job")) in seen or not _reopenable(ctx, job):
            continue
        seen.add(str(v.get("job")))
        out.append((k, v))
    return out


def latest_request(ctx: Context) -> str | None:
    got = open_requests(ctx)
    return got[0][0] if got else None


def _code_of(ctx: Context, req: dict[str, Any]) -> str:
    job = ctx.state.jobs.get(str(req.get("job")))
    return (job.approval_token or "")[:4] if job is not None else ""


def _referenced(ctx: Context, text: str) -> str | None:
    """Pedido de foto al que se refiere el texto («para el contenido de Messi», «#46a4»); None si no nombra ninguno."""
    low = pedido._fold(text)
    for k, v in open_requests(ctx):
        code = _code_of(ctx, v)
        words = [w for w in pedido._fold(str(v["persona"])).split() if len(w) > 3]
        if (code and code in low) or any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return k
    return None


def handle_reply(ctx: Context, reply_to: Any, text: str) -> bool:
    """Respuesta a una foto (o álbum) sin pie: se guardan TODAS las fotos del álbum en una carpeta."""
    pend = ctx.state.fotos_pendientes or {}
    p = pend.get(str(reply_to))
    if p is None:
        return False
    # ¿la respuesta es para un pedido de foto abierto? (nombra a la persona/pieza, es solo un crédito, o la foto ya
    # estaba asociada al pedido): se guarda en la carpeta de esa persona y se rehace la pieza
    ref = str(p.get("pedida") or "") or _referenced(ctx, text)
    info = parse_reply(ctx, text)
    if ref is None or ref == "":
        credit_only = bool(explicit_credit(text)) and not re.match(r"\s*(fotos?|equipo|carpeta)\s*[:=]", text, re.I)
        ref = latest_request(ctx) if (credit_only or not info["folder"]) else None
    if ref and ref in ctx.state.fotos_pedidas:
        credit = explicit_credit(text) or str(p.get("credit") or "")
        if not credit:
            req0 = ctx.state.fotos_pedidas[ref]
            p["pedida"] = ref   # queda asociada: falta solo el crédito
            pedido._send(ctx, f"📷 Para la pieza #{_code_of(ctx, req0)} de {req0['persona']}: ¿con qué crédito va la foto? "
                              "Respondé, por ejemplo, «crédito: BBC».", reply_to)
            return True
        files = p.get("files") or ([p["file"]] if p.get("file") else [])
        gid = p.get("group")
        for k in [k for k, v in pend.items() if k == str(reply_to) or (gid and v.get("group") == gid)]:
            del pend[k]
        persona = str(ctx.state.fotos_pedidas[ref]["persona"])
        for f in files[1:]:   # el resto del álbum va a la misma carpeta; la primera cierra el pedido y rehace la pieza
            try:
                save(ctx, f, own_photos.slug(persona), credit)
            except Exception as exc:  # noqa: BLE001
                pedido._send(ctx, f"⚠️ No pude guardar una de las fotos: {str(exc)[:150]}.", reply_to)
        if files:
            handle_requested(ctx, {"message_id": reply_to}, files[0], f"crédito: {credit}", ref)
        return True
    folder, credit = info["folder"], info["credit"]
    if not folder:
        return False
    gid = p.get("group")
    for k in [k for k, v in pend.items() if k == str(reply_to) or (gid and v.get("group") == gid)]:
        del pend[k]
    files = p.get("files") or ([p["file"]] if p.get("file") else [])
    saved = 0
    for f in files:
        try:
            save(ctx, f, folder, credit)
            saved += 1
        except Exception as exc:  # noqa: BLE001 - una foto rota no tumba las demás
            pedido._send(ctx, f"⚠️ No pude guardar una de las fotos: {str(exc)[:150]}.", reply_to)
    if not saved:
        return True
    ctx.state.fotos_lote = {"folder": folder, "credit": credit, "equipo": info["equipo"], "tema": info["tema"],
                            "n": saved, "at": iso(ctx.now)}
    _fulfil_open(ctx, folder, reply_to)
    orden = dict(ctx.state.fotos_orden or {})
    oat = parse_iso(orden.get("at"))
    queued = bool(orden.get("text")) and oat is not None and ctx.now - oat <= timedelta(hours=LOTE_TTL_HOURS)
    ctx.state.fotos_orden = {}
    if queued:   # la orden «crea el contenido» ya estaba dada: se ejecuta ahora que las fotos están guardadas
        ctx.stats.setdefault("crear_tg", []).append(str(orden["text"]))
    tail = ("" if queued else " Decime «crea el contenido» y armo la pieza con ellas." if info["tema"] else "")
    msg = _saved_msg(folder, credit) if saved == 1 else (
        f"📷 Guardé las {saved} fotos en {folder}. " + (f"Crédito: {credit}." if credit else
                                                      f"Sin crédito: van como «{own_photos.NO_CREDIT}».")
        + " Las uso en las piezas de ese tema.")
    pedido._send(ctx, msg + tail, reply_to)
    return True


def is_pending_reply(ctx: Context, m: dict[str, Any]) -> bool:
    reply_to = (m.get("reply_to_message") or {}).get("message_id")
    return bool(reply_to) and str(reply_to) in (ctx.state.fotos_pendientes or {})


def expire(ctx: Context) -> None:
    oat = parse_iso((ctx.state.fotos_orden or {}).get("at"))
    if ctx.state.fotos_orden and (oat is None or ctx.now - oat > timedelta(hours=LOTE_TTL_HOURS)):
        ctx.state.fotos_orden = {}
    for k, p in list((ctx.state.fotos_pendientes or {}).items()):
        at = parse_iso(p.get("at"))
        if at is None or ctx.now - at > timedelta(hours=PENDING_TTL_HOURS):
            del ctx.state.fotos_pendientes[k]


# ---- pedir la foto de un protagonista ---------------------------------------------------------------------

def credit_of(text: str) -> str:
    """'crédito: ABC Color' o directamente 'ABC Color' (respuesta con la foto) → 'ABC Color'."""
    for raw in re.split(r"[\n|]", text or ""):
        km = KEY_RE.match(raw.strip())
        if km and not km.group(1).lower().startswith(("foto", "equipo", "carpeta")):
            return km.group(2)[:80]
    plain = re.sub(r"^\s*fotos?\s*:\s*", "", (text or "").split("\n")[0], flags=re.I).strip()
    return plain[:80]


def note_missing(ctx: Context, job: Job, names: list[str]) -> None:
    """Anota qué protagonistas aparecen sin foto (para el comando «fotos») y los deja en la pieza."""
    for n in names:
        if n not in job.sin_foto:
            rec = ctx.state.fotos_faltantes.setdefault(own_photos.slug(n), {"name": n, "count": 0})
            rec["count"] = int(rec.get("count", 0)) + 1
            rec["last"] = ctx.today_py
    job.sin_foto = list(names)


def ask_for_photo(ctx: Context, job: Job) -> None:
    """Ya mandada la pieza a aprobación con la ilustración: pregunta (una vez por persona) si tiene su foto."""
    names = [n for n in job.sin_foto if n not in job.fotos_preguntadas]
    if not names:
        return
    name = names[0]
    code = (job.approval_token or "")[:4]
    text = (f"📷 ¿Tenés foto de {name}? Respondé a este mensaje con la foto y el crédito (por ejemplo «crédito: ABC "
            f"Color») y rehago la pieza #{code}. NO toques ❌: cancela la pieza. Si no tenés la foto, tocá ✅ y sale con la ilustración.")
    msg = pedido._send(ctx, text, job.approval_msg_id)
    if not msg:
        return
    job.fotos_preguntadas.append(name)
    entry = {"job": job.dedupe_key, "persona": name, "at": iso(ctx.now)}
    ctx.state.fotos_pedidas[str(msg)] = entry
    if job.approval_msg_id:   # también vale responder con la foto a la vista previa de la pieza
        ctx.state.fotos_pedidas.setdefault(str(job.approval_msg_id), entry)


def _rejected_by_user(ctx: Context, job: Job) -> bool:
    """Pieza que el editor rechazó con ❌ hace poco (sin saber que esperaba la foto): con la foto se puede rearmar."""
    at = parse_iso(job.approval_decided_at)
    return bool(job.state == JobState.FAILED and job.approval == "REJECTED" and at is not None
                and ctx.now - at <= timedelta(hours=PEDIDA_TTL_HOURS))


def _reopenable(ctx: Context, job: Job) -> bool:
    if _rejected_by_user(ctx, job):
        return True
    if job.state not in TERMINAL:
        return job.approval in ("", "PENDING")
    return bool(ctx.settings.dry_run and job.state == JobState.DONE and job.ig_status == "SKIPPED")


def rejected_note(ctx: Context, job: Job) -> None:
    """❌ sobre una pieza que esperaba una foto: se avisa que no hace falta rechazar y que todavía se puede rearmar."""
    for v in (ctx.state.fotos_pedidas or {}).values():
        if v.get("job") == job.dedupe_key:
            pedido._send(ctx, f"ℹ️ Rechazaste la pieza #{(job.approval_token or '')[:4]} mientras esperaba la foto de "
                              f"{v['persona']}. Quedó cancelada. Si igual la querés, mandame esa foto con el crédito "
                              "(«crédito: …») y la rearmo.", job.approval_msg_id)
            return


def reopen(ctx: Context, job: Job) -> None:
    """Vuelve la pieza a «redactada»: se re-renderiza con la foto nueva y se manda otra vez para ✅/❌."""
    from ..notify import approvals
    old = job.approval_msg_id
    job.state = JobState.WRITTEN
    job.approval, job.approval_msg_id, job.last_error, job.approval_decided_at = "", None, "", None
    job.media_urls, job.local_files, job.render_attempts = [], [], 0
    job.ig_status = job.fb_status = "PENDING"
    job.caption_ig = re.sub(r"\n\n📷 [^\n]*$", "", job.caption_ig)
    job.caption_fb = re.sub(r"\n\n📷 [^\n]*$", "", job.caption_fb)
    approvals._edit_status(ctx, old, "REPLACED")


def handle_requested(ctx: Context, m: dict[str, Any], file: dict[str, Any], caption: str, reply_to: str) -> int:
    """Foto respondiendo a «¿Tenés foto de X?»: se guarda en fotos/<x>/ con su crédito y se rehace la pieza."""
    req = ctx.state.fotos_pedidas[reply_to]
    persona, msg_id = str(req["persona"]), m.get("message_id")
    credit = credit_of(caption)
    try:
        save(ctx, file, own_photos.slug(persona), credit)
    except Exception as exc:  # noqa: BLE001
        pedido._send(ctx, f"⚠️ No pude guardar la foto: {str(exc)[:150]}.", msg_id)
        return 0
    for k in [k for k, v in ctx.state.fotos_pedidas.items() if v.get("job") == req.get("job")]:
        del ctx.state.fotos_pedidas[k]
    shown = credit or f"{own_photos.NO_CREDIT} (si es de otro, mandala de nuevo con «crédito: …»)"
    job = ctx.state.jobs.get(str(req.get("job")))
    if job is not None and _reopenable(ctx, job):
        reopen(ctx, job)
        pedido._send(ctx, f"📷 Guardada para {persona}. Crédito: {shown}. Rehago la pieza con esa foto y te la mando "
                          "de nuevo para ✅/❌ en la próxima corrida (≈10 min).", msg_id,
                     pedido._keyboard(ctx))
    else:
        pedido._send(ctx, f"📷 Guardada para {persona}. Crédito: {shown}. La pieza ya se cerró: la uso en las próximas "
                          "que nombren a esa persona.", msg_id, pedido._keyboard(ctx))
    return 1


def _fulfil_open(ctx: Context, folder: str, msg_id: Any) -> None:
    """Se guardó una foto en la carpeta de una persona: si había un pedido de foto abierto para ella, se rehace la pieza."""
    for _k, v in open_requests(ctx):
        if own_photos.slug(str(v["persona"])) != folder:
            continue
        for kk in [kk for kk, vv in ctx.state.fotos_pedidas.items() if vv.get("job") == v.get("job")]:
            del ctx.state.fotos_pedidas[kk]
        job = ctx.state.jobs.get(str(v.get("job")))
        if job is not None and _reopenable(ctx, job):
            reopen(ctx, job)
            pedido._send(ctx, f"📷 Con esa foto rehago la pieza #{_code_of(ctx, v) or (job.approval_token or '')[:4]} de "
                              f"{v['persona']} y te la mando de nuevo para ✅/❌ en la próxima corrida (≈10 min).", msg_id)


def expire_requests(ctx: Context) -> None:
    for k, p in list((ctx.state.fotos_pedidas or {}).items()):
        at = parse_iso(p.get("at"))
        if at is None or ctx.now - at > timedelta(hours=PEDIDA_TTL_HOURS):
            del ctx.state.fotos_pedidas[k]


# ---- comando «fotos» ---------------------------------------------------------------------------------------

def is_list_command(text: str) -> bool:
    return text.lower().strip(" /.!¡¿?") in ("fotos", "mis fotos", "fotos cargadas", "que fotos tengo", "qué fotos tengo", "que falta",
                                                    "qué falta", "faltan", "faltan fotos")


def _pretty(folder: str) -> str:
    return folder.replace("-", " ").title()


def inventory_message(ctx: Context) -> str:
    roots = list(ctx.visuals.own_roots) if ctx.visuals is not None else [root(ctx)]
    inv = own_photos.inventory(roots)
    clubs: set[str] = set()
    if ctx.visuals is not None:
        clubs = {own_photos.slug(k) for k in ctx.visuals.club_colors} | {own_photos.slug(v) for v in ctx.visuals.aliases.values()}
    teams = {k: v for k, v in inv.items() if k in clubs}
    people = {k: v for k, v in inv.items() if k not in clubs}

    def fmt(d: dict[str, int]) -> str:
        return ", ".join(f"{_pretty(k)} ({v})" for k, v in d.items()) or "ninguno todavía"

    lines = ["📷 Fotos cargadas", f"Jugadores y personas: {fmt(people)}", f"Clubes y selecciones: {fmt(teams)}"]
    cutoff = (ctx.clock.today_local() - timedelta(days=FALTANTES_DAYS)).isoformat()
    miss = [r for k, r in ctx.state.fotos_faltantes.items()
            if k not in inv and str(r.get("last", "")) >= cutoff]
    miss.sort(key=lambda r: -int(r.get("count", 0)))
    if miss:
        lines += ["", f"Aparecen en las piezas sin foto (últimos {FALTANTES_DAYS} días), para cargar primero:"]
        lines += [f"• {r['name']} ({r['count']} {'vez' if r['count'] == 1 else 'veces'})" for r in miss[:10]]
    else:
        lines += ["", "Todavía no apareció nadie sin foto."]
    lines += ["", "Cómo cargar: mandá la foto con el pie «foto: Gustavo Gómez | crédito: ABC Color» (persona o club). "
                  "El nombre tiene que ser exacto: así lo reconozco en las piezas."]
    return "\n".join(lines)
