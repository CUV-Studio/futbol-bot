"""Fotos por Telegram: rotación y pertinencia, fotos por jugador, «¿tenés foto de X?», comando «fotos» y capturas."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import respx
from PIL import Image

from bot import app
from bot.ai.schemas import CapturaNoticia
from bot.context import Context
from bot.media import own_photos
from bot.media.photos import PhotoFinder, Visuals
from bot.notify import approvals
from bot.pillars import fotos_tg, pedido
from bot.publish.jobs import JobRunner, new_job
from bot.state.models import JobState

from .test_approvals import TG, _setup
from .test_jobs import PIECE, cand
from .test_pedidos import _mock_file, _photo_msg


def _img(w: int = 60, h: int = 80, fmt: str = "JPEG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 120, 40)).save(buf, fmt)
    return buf.getvalue()


def _put(root: Path, folder: str, name: str, credit: str = "ABC Color") -> None:
    d = root / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(_img())
    (d / name).with_suffix(".txt").write_text(credit, encoding="utf-8")


def _visuals(tmp_path: Path, roots: list[Path]) -> Visuals:
    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", offline=True)
    return Visuals(pf, None, own_roots=roots, club_colors={"Cerro Porteño": ["#1E3A8A", "#B91C1C"], "Olimpia": ["#FFFFFF", "#111111"]})


def test_pertinencia_y_rotacion(tmp_path: Path) -> None:
    root = tmp_path / "fotos"
    for n in ("a.jpg", "b.jpg"):
        _put(root, "gustavo-gomez", n)
    _put(root, "olimpia", "c.jpg")
    used: dict[str, str] = {}
    # la persona va antes que el equipo, y rota: a, b, a…
    seq = []
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        got = own_photos.choose([root], [["gustavo-gomez"], ["olimpia"]], used, 1)[0]
        used[got.key] = day
        seq.append(got.path.name)
    assert seq == ["b.jpg", "a.jpg", "b.jpg"]   # nunca usadas: la más nueva primero; después, la más vieja
    assert [p.folder for p in own_photos.choose([root], [["gustavo-gomez"], ["olimpia"]], {}, 3)] == [
        "gustavo-gomez", "gustavo-gomez", "olimpia"]
    assert own_photos.slug("Gustavo Gómez") == "gustavo-gomez" and own_photos.inventory([root])["olimpia"] == 1


def test_portada_con_foto_del_jugador_rota_y_muestra_credito(tmp_path: Path) -> None:
    root = tmp_path / "fotos"
    _put(root, "gustavo-gomez", "a.jpg", "Foto: Ana")
    _put(root, "gustavo-gomez", "b.jpg", "Luis")
    v = _visuals(tmp_path, [root])
    used: dict[str, str] = {}
    data = {"entidades": ["Gustavo Gómez", "Olimpia"]}
    first = v.resolve("NOTICIA", data, used, "2026-12-14")
    second = v.resolve("NOTICIA", data, used, "2026-12-15")
    assert first["visual_source"] == "propia" and first["photo"]["credit"].startswith("Foto: ")
    assert first["photo"]["file"] != second["photo"]["file"]
    assert "sin_foto" not in first
    # otra persona con nombre parecido no usa esa foto (coincidencia exacta)
    other = v.resolve("NOTICIA", {"entidades": ["Gustavo Gomes"]}, {}, "2026-12-14")
    assert other.get("visual_source") != "propia"


def test_protagonista_sin_foto_se_detecta(tmp_path: Path) -> None:
    v = _visuals(tmp_path, [tmp_path / "fotos"])
    got = v.resolve("NOTICIA", {"entidades": ["Edu Nascimento", "Cerro Porteño", "Liga Paraguaya", "Olimpia"]},
                    {}, "2026-12-14")
    assert got["sin_foto"] == ["Edu Nascimento"]


def _opened(ctx: Context, tmp_path: Path) -> tuple[dict[str, Any], Any]:
    r = _setup(ctx, tmp_path)
    c = cand(ctx, n=2)
    job = new_job(ctx, c, PIECE)
    job.sin_foto = ["Edu Nascimento"]
    runner = JobRunner(ctx)
    runner.advance(job, c)
    return r, job


@respx.mock
def test_pide_la_foto_y_rehace_la_pieza(ctx: Context, tmp_path: Path) -> None:
    r, job = _opened(ctx, tmp_path)
    texts = [json.loads(c.request.content).get("text", "") for c in r["msg"].calls]
    assert any("¿Tenés foto de Edu Nascimento?" in t for t in texts) and job.approval == "PENDING"
    assert ctx.state.fotos_pedidas
    _mock_file(_img())
    reply = _photo_msg(60, "crédito: ABC Color")
    reply["reply_to_message"] = {"message_id": 501}
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": 70, "message": reply}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    saved = list((ctx.store.root / "fotos" / "edu-nascimento").glob("*.jpg"))
    assert len(saved) == 1 and saved[0].with_suffix(".txt").read_text() == "ABC Color"
    assert job.state == JobState.WRITTEN and job.approval == "" and not ctx.state.fotos_pedidas
    # una segunda respuesta ya no rehace nada (la pidió una sola vez)
    assert "Edu Nascimento" in job.fotos_preguntadas


@respx.mock
def test_comando_fotos_lista_cargadas_y_faltantes(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.visuals = _visuals(tmp_path, [ctx.store.root / "fotos"])
    _put(ctx.store.root / "fotos", "olimpia", "a.jpg")
    _put(ctx.store.root / "fotos", "gustavo-gomez", "a.jpg")
    ctx.state.fotos_faltantes["edu-nascimento"] = {"name": "Edu Nascimento", "count": 3, "last": ctx.today_py}
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 71, "message": {"message_id": 61, "chat": {"id": 4242}, "text": "fotos"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    text = json.loads(r["msg"].calls.last.request.content)["text"]
    assert "Gustavo Gomez (1)" in text and "Olimpia (1)" not in text.split("Jugadores")[1].split("Clubes")[0]
    assert "Edu Nascimento (3 veces)" in text


class _FakeVision:
    def __init__(self, out: CapturaNoticia, fixture: Any = None) -> None:
        self.out = out
        self.fixture = fixture

    def leer_fixture(self, image: bytes, mime: str) -> Any:
        if self.fixture is None:
            raise RuntimeError("sin cupo")
        return self.fixture

    def leer_captura(self, image: bytes, mime: str) -> CapturaNoticia:
        return self.out

    def transcribe_pedido(self, audio: bytes, mime: str = "") -> Any:  # pragma: no cover
        raise AssertionError


def _captura(foto: list[int], medio: str = "ABC Color", **extra: Any) -> CapturaNoticia:
    fields: dict[str, Any] = {"protagonistas": [], "personas": [], "datos": ["Cerro Porteño cerró a un delantero",
                                                                          "Firmó por dos temporadas"]}
    fields.update(extra)
    return CapturaNoticia(legible=True, medio=medio, fecha="14/12/2026", titular="Cerro refuerza su ataque",
                          equipo="Cerro Porteño", foto=foto, logo=[],
                          titulos=["Delantero: acuerdo", "Contrato por dos años"], **fields)


@respx.mock
def test_captura_arma_pedido_con_la_foto_recortada(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.writer = _FakeVision(_captura([274, 34, 509, 966]))   # type: ignore[assignment]
    _mock_file(_captura_sintetica())
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": 72, "message": _photo_msg(62)}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    text = json.loads(r["msg"].calls.last.request.content)["text"]
    assert "Entendí esta noticia de tu captura" in text and "Recorté la foto" in text and "Fuente: ABC Color" in text
    assert not ctx.state.fotos_pendientes
    code, entry = next(iter(ctx.state.pedidos_voz.items()))
    crop = Image.open(ctx.store.root / "fotos" / entry["carpeta"] / "captura.jpg")
    assert 1050 < crop.size[0] < 1100 and 570 < crop.size[1] < 600   # solo la zona de la foto, sin los bordes
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 73, "message": {"message_id": 63, "chat": {"id": 4242}, "text": f"✅ pedido #{code}"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    q = pedido.queued(ctx)
    assert len(q) == 1 and q[0].candidate["data"]["carpeta_fotos"] == entry["carpeta"]
    assert q[0].candidate["data"]["fuente"] == "ABC Color (14/12/2026)"   # la fecha va en la fuente, no es un dato
    credit = (ctx.store.root / "fotos" / entry["carpeta"] / "captura.txt").read_text()
    assert credit == "ABC Color"


@respx.mock
def test_captura_sin_foto_clara_o_sin_medio(ctx: Context, tmp_path: Path) -> None:
    r = _setup(ctx, tmp_path)
    ctx.writer = _FakeVision(_captura([200, 0, 500, 1000], medio=""))   # type: ignore[assignment]
    _mock_file(_img(400, 800, "PNG"))
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": 74, "message": _photo_msg(64)}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    text = json.loads(r["msg"].calls.last.request.content)["text"]
    assert "No usé la foto de la captura" in text and "pixelada" in text and "No pude identificar el medio" in text
    code, entry = next(iter(ctx.state.pedidos_voz.items()))
    assert "carpeta" not in entry and entry["falta_fuente"]
    # aclara el medio respondiendo, y recién ahí se puede dar el ✅
    sent = entry["msg_id"]
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 75, "message": {"message_id": 65, "chat": {"id": 4242}, "text": "Última Hora",
                                      "reply_to_message": {"message_id": sent}}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    assert ctx.state.pedidos_voz[code]["req"]["fuente"] == "Última Hora" and "falta_fuente" not in ctx.state.pedidos_voz[code]


def _captura_sintetica(w: int = 1179, h: int = 2556, dark: bool = False, photo: tuple[int, int, int, int] = (40, 700, 1139, 1300)) -> bytes:
    """Captura de un post: fondo, líneas de texto y UNA foto con ruido (x0, y0, x1, y1)."""
    import random

    bg = (18, 18, 18) if dark else (255, 255, 255)
    ink = (235, 235, 235) if dark else (20, 20, 20)
    img = Image.new("RGB", (w, h), bg)
    px = img.load()
    assert px is not None
    rnd = random.Random(7)
    for y in range(photo[1], photo[3]):
        for x in range(photo[0], photo[2]):
            px[x, y] = (rnd.randrange(60, 230), rnd.randrange(40, 200), rnd.randrange(20, 160))
    for row in range(8):   # renglones de texto: delgados y con mucho fondo
        y0 = 1400 + row * 60
        for y in range(y0, y0 + 24):
            for x in range(40, 40 + rnd.randrange(500, 1000)):
                px[x, y] = ink
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_recorte_con_la_caja_de_gemini() -> None:
    from bot.media.crop import extract_photo

    jpg, why = extract_photo(_captura_sintetica(), [274, 34, 509, 966])
    assert jpg and not why
    size = Image.open(io.BytesIO(jpg)).size
    assert 1050 < size[0] < 1100 and 570 < size[1] < 600


def test_recorte_sin_caja_detecta_la_foto_en_claro_y_oscuro() -> None:
    from bot.media.crop import extract_photo

    for dark in (False, True):
        jpg, why = extract_photo(_captura_sintetica(dark=dark), None)
        assert jpg and not why, why
        w, h = Image.open(io.BytesIO(jpg)).size
        assert w > 1000 and 540 < h < 620   # la franja de la foto, no el texto ni el fondo


def test_motivos_concretos_cuando_no_se_usa_la_foto() -> None:
    from bot.media.crop import extract_photo

    jpg, why = extract_photo(_img(400, 800, "PNG"), [200, 0, 500, 1000])
    assert jpg is None and "384×" in why and "pixelada" in why
    text_only = Image.new("RGB", (1179, 2556), (255, 255, 255))
    buf = io.BytesIO()
    text_only.save(buf, "PNG")
    jpg, why = extract_photo(buf.getvalue(), [])
    assert jpg is None and "no distinguí una foto" in why
    jpg, why = extract_photo(_captura_sintetica(), [0, 0, 100, 100])   # caja minúscula: busca por la imagen
    assert jpg is not None
    jpg, why = extract_photo(b"basura", [1, 2, 3, 4])
    assert jpg is None and "abrir" in why


def test_credit_of() -> None:
    assert fotos_tg.credit_of("crédito: ABC Color") == "ABC Color"
    assert fotos_tg.credit_of("ABC Color") == "ABC Color" and fotos_tg.credit_of("") == ""


def test_fit_title_nunca_corta_palabras_ni_nombres() -> None:
    long = "Acuerdo cerrado de Cerro Porteño con Óscar Romero, Ángel Romero y Alan Benítez"
    t = pedido.fit_title(long, 60)
    assert len(t) <= 60 and long.startswith(t) and not t.endswith((" de", " con", ",")) and t.split()[-1] != "Rom"
    assert t == "Acuerdo cerrado de Cerro Porteño con Óscar Romero"
    assert pedido.fit_title("Cerro suma a Óscar Romero, Ángel Romero y Alan Benítez", 60) == \
        "Cerro suma a Óscar Romero, Ángel Romero y Alan Benítez"
    assert pedido.fit_title("Palabrotamuylargasinespacios" * 4, 20) == ("Palabrotamuylargasinespacios" * 4)[:20]


def test_captura_arma_un_slide_por_dato_con_cierre(ctx: Context) -> None:
    from bot.ai.client import TemplateWriter, expected_slides
    from bot.ai.validators import validate_piece

    req = {"tema": "Cerro suma a Óscar Romero, Ángel Romero y Alan Benítez", "formato": "carrusel",
           "texto": "Cerro Porteño llegó a un acuerdo con Óscar Romero | El club acordó la incorporación de Ángel Romero"
                    " | Alan Benítez acordó su llegada a la institución",
           "titulos": "Óscar Romero: acuerdo | Ángel Romero: incorporación | Alan Benítez: llegada",
           "equipo": "Cerro Porteño", "fuente": "abcdeportespy (14/12/2026)"}
    c = pedido.build_candidate(ctx, req, "captura")
    assert c.n_slides == 5 and c.title == req["tema"] and len(c.data["facts"]) == 3   # ningún dato se descarta
    piece = TemplateWriter().write(c)
    assert [s.titulo for s in piece.slides] == [req["tema"], "Óscar Romero: acuerdo", "Ángel Romero: incorporación",
                                                "Alan Benítez: llegada", "¿Qué te parece?"]
    validate_piece(piece, expected_slides=expected_slides(c), data=c.data, cfg={"max_title_chars": 60})
    # un pedido escrito a mano sigue descartando datos que solo repiten el título
    c2 = pedido.build_candidate(ctx, {**req, "texto": "Cerro suma a Óscar Romero | Fichó en 2026"}, "telegram")
    assert len(c2.data["facts"]) == 1


def test_recorte_saca_el_logo_del_medio() -> None:
    from bot.media.crop import extract_photo

    shot = _captura_sintetica()   # foto en y 700-1300, x 40-1139 de 1179×2556
    logo = [274, 880, 320, 966]   # «abc» arriba a la derecha de la foto
    jpg, why = extract_photo(shot, [274, 34, 509, 966], logo)
    assert jpg, why
    with_logo, _ = extract_photo(shot, [274, 34, 509, 966], None)
    w1, h1 = Image.open(io.BytesIO(jpg)).size
    w2, h2 = Image.open(io.BytesIO(with_logo)).size   # type: ignore[arg-type]
    assert w1 * h1 < w2 * h2 and (w1 < w2 or h1 < h2)   # se recortó por el lado que menos foto pierde
    from bot.media.crop import avoid_logo
    assert avoid_logo((274, 34, 509, 966), [0, 0, 10, 10]) == (274, 34, 509, 966)   # logo afuera: no toca nada


@respx.mock
def test_captura_recorta_personas_identificadas_y_las_pone_en_su_slide(ctx: Context, tmp_path: Path) -> None:
    from bot.ai.schemas import PersonaCaja
    _setup(ctx, tmp_path)
    out = _captura([274, 34, 509, 966], protagonistas=["Ángel Romero", "Alan Benítez"],
                   personas=[PersonaCaja(nombre="Ángel Romero", caja=[300, 100, 480, 300]),
                             PersonaCaja(nombre="Pedro", caja=[300, 400, 480, 600])])   # sin apellido: no se usa
    ctx.writer = _FakeVision(out)   # type: ignore[assignment]
    _mock_file(_captura_sintetica())
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": 72, "message": _photo_msg(62)}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    code, entry = next(iter(ctx.state.pedidos_voz.items()))
    folder = ctx.store.root / "fotos" / entry["carpeta"]
    assert [p.name for p in (folder / "personas").glob("*.jpg")] == ["angel-romero.jpg"]
    assert entry["personas"] == ["Ángel Romero"]
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 73, "message": {"message_id": 63, "chat": {"id": 4242}, "text": f"✅ pedido #{code}"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    assert (folder / "personas" / "angel-romero.txt").read_text() == "ABC Color"   # crédito = el medio
    d = pedido.queued(ctx)[0].candidate["data"]
    assert d["protagonistas"] == ["Ángel Romero", "Alan Benítez"] and d["origen"] == "captura"
    # los recortes de personas no entran como fondos generales de la pieza
    from bot.media import own_photos
    assert [p.path.name for p in own_photos.photos_in([ctx.store.root / "fotos"], entry["carpeta"])] == ["captura.jpg"]


def test_captura_carga_recortes_y_pregunta_solo_por_quien_no_tiene_foto(tmp_path: Path) -> None:
    root = tmp_path / "fotos"
    _put(root, "captura-ab12", "captura.jpg", "ABC Color")
    _put(root / "captura-ab12", "personas", "angel-romero.jpg", "ABC Color")
    v = _visuals(tmp_path, [root])
    data = {"origen": "captura", "carpeta_fotos": "captura-ab12", "equipo": "Cerro Porteño",
            "protagonistas": ["Ángel Romero", "Alan Benítez"]}
    got = v.resolve("HISTORIA_DATO", data, {}, "2026-12-14")
    assert got["captura"]["general"]["uri"] and set(got["captura"]["personas"]) == {"angel-romero"}
    assert got["captura"]["personas"]["angel-romero"]["credit"] == "Foto: ABC Color"
    assert got["sin_foto"] == ["Alan Benítez"]   # Ángel ya tiene su recorte; de Alan se le pide foto al editor


# ---- álbum = una sola unidad, respuesta en lenguaje libre y «crea el contenido» -----------------------------

def test_respuesta_libre_separa_equipo_tema_y_fuente(ctx: Context, tmp_path: Path) -> None:
    ctx.visuals = _visuals(tmp_path, [ctx.store.root / "fotos"])
    got = fotos_tg.parse_reply(ctx, "Cerro porteño, fixture apertura 2027. Fuente: el club mismo lo publicó en la cuenta oficial")
    assert got == {"folder": "cerro-porteno-fixture-apertura-2027", "credit": "Cerro Porteño (cuenta oficial)",
                   "equipo": "Cerro Porteño", "tema": "fixture apertura 2027"}
    # el formato corto de siempre sigue andando
    assert fotos_tg.parse_reply(ctx, "foto: olimpia | crédito: ABC Color")["folder"] == "olimpia"
    # sin club conocido: el primer tramo es el tema/equipo
    libre = fotos_tg.parse_reply(ctx, "Final en Asunción, goles del partido. Crédito: Tigo Sports")
    assert libre["folder"] == "final-en-asuncion-goles-del-partido" and libre["credit"] == "Tigo Sports"


def test_frases_de_crear_contenido() -> None:
    for t in ("Crea el contenido", "Prepara el carrusel del fixture de cerro porteño", "armá el carrusel",
              "hacé un post sobre el fixture", "Creá la pieza", "Crea contenido, carrusel",
              "Crea el contenido, el carrusel del fixture"):
        assert fotos_tg.is_make_command(t), t
    for t in ("fotos", "pedido: algo", "Cerro porteño, fixture apertura 2027", "hola, cómo andás"):
        assert not fotos_tg.is_make_command(t), t


def _fixture_leido() -> Any:
    from bot.ai.schemas import FixtureImagen, PartidoLeido
    return FixtureImagen(legible=True, club="Cerro Porteño", torneo="Apertura 2027", partidos=[
        PartidoLeido(fecha_n=1, izquierda="Cerro Porteño", derecha="Libertad", dia="dom 25/01", hora="16:00", seguro=True),
        PartidoLeido(fecha_n=2, izquierda="Olimpia", derecha="Cerro Porteño", dia="", hora="", seguro=True),
        PartidoLeido(fecha_n=3, izquierda="Cerro Porteño", derecha="", dia="", hora="", seguro=False)])


@respx.mock
def test_album_pregunta_una_vez_guarda_todas_y_crea_el_contenido(ctx: Context, tmp_path: Path) -> None:
    ctx.writer = _FakeVision(_captura([]), _fixture_leido())   # type: ignore[assignment]
    r = _setup(ctx, tmp_path)
    ctx.visuals = _visuals(tmp_path, [ctx.store.root / "fotos"])
    _mock_file()
    msgs = [{"update_id": 80 + i, "message": _photo_msg(70 + i, group="alb")} for i in range(3)]
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": msgs})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    asks = [c for c in r["msg"].calls if "álbum" in json.loads(c.request.content)["text"]]
    assert len(asks) == 1   # una sola pregunta por álbum
    assert set(ctx.state.fotos_pendientes) == {"70", "71", "72"}
    # responde (con sus palabras) sobre la tercera foto
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 90, "message": {"message_id": 80, "chat": {"id": 4242}, "reply_to_message": {"message_id": 72},
                                      "text": "Cerro porteño, fixture apertura 2027. Fuente: el club mismo lo publicó en la cuenta oficial"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    folder = ctx.store.root / "fotos" / "cerro-porteno-fixture-apertura-2027"
    assert not ctx.state.fotos_pendientes and len(list(folder.glob("*.jpg"))) == 3
    assert {p.read_text() for p in folder.glob("*.txt")} == {"Cerro Porteño (cuenta oficial)"}
    # «crea el contenido» arma el pedido con esas fotos (sin Gemini: el dato sale de lo que dijo el editor)
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 91, "message": {"message_id": 81, "chat": {"id": 4242}, "text": "Prepara el carrusel del fixture de cerro porteño"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    q = pedido.queued(ctx)
    assert len(q) == 1
    d = q[0].candidate["data"]
    assert d["carpeta_fotos"] == "" and d["equipo"] == "Cerro Porteño"   # un fixture no lleva fotos de fondo
    assert d["tema"] == "Fixture de Cerro Porteño" and d["fuente"] == "Cerro Porteño (cuenta oficial)"
    assert d["formato_pedido"] == "fixture" and len(d["fixtures"]) == 2
    assert d["fixtures"][0]["home"]["name"] == "Cerro Porteño" and d["fixtures"][0]["hora_py"] == "16:00"
    assert d["fixtures"][1]["hora_py"] == "VS"   # sin hora en la captura: no se inventa


def test_crear_contenido_sin_fotos_recientes_explica_que_falta(ctx: Context) -> None:
    req, msg = fotos_tg.make_request(ctx, "Crea el contenido")
    assert req is None and "No tengo fotos recientes" in msg


def test_prepara_album_lee_datos_de_cada_imagen_y_los_junta(ctx: Context, tmp_path: Path) -> None:
    root = ctx.store.root / "fotos"
    for n in ("a.jpg", "b.jpg"):
        _put(root, "cerro-fixture", n)
    ctx.writer = _FakeVision(_captura([], datos=["Debuta ante Libertad en la fecha 1", "Cierra en casa"]))   # type: ignore[assignment]
    facts = fotos_tg.prepare_album(ctx, "cerro-fixture")
    assert facts == ["Debuta ante Libertad en la fecha 1", "Cierra en casa"]   # mismos datos en 2 imágenes: una vez
    assert len(list((root / "cerro-fixture").glob("*.jpg"))) == 2   # foto muy chica: queda sin recortar


@respx.mock
def test_orden_antes_de_guardar_las_fotos_se_recuerda_y_se_ejecuta(ctx: Context, tmp_path: Path) -> None:
    ctx.writer = _FakeVision(_captura([]), _fixture_leido())   # type: ignore[assignment]
    r = _setup(ctx, tmp_path)
    ctx.visuals = _visuals(tmp_path, [ctx.store.root / "fotos"])
    _mock_file()
    updates = [{"update_id": 100 + i, "message": _photo_msg(90 + i, group="alb2")} for i in range(3)]
    updates.append({"update_id": 110, "message": {"message_id": 99, "chat": {"id": 4242}, "text": "Crea contenido, carrusel"}})
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": updates})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    texts = [json.loads(c.request.content)["text"] for c in r["msg"].calls]
    assert any("Anotado" in t for t in texts) and not pedido.queued(ctx)
    assert ctx.state.fotos_orden["text"] == "Crea contenido, carrusel"
    # al responder de qué son las fotos, se guardan y el pedido se arma solo (sin repetir la orden)
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [
        {"update_id": 111, "message": {"message_id": 100, "chat": {"id": 4242}, "reply_to_message": {"message_id": 91},
                                       "text": "Cerro porteño | fixture 2027 | Fuente: cuenta oficial de Instagram del club Cerro Porteño"}}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)
    folder = ctx.store.root / "fotos" / "cerro-porteno-fixture-2027"
    assert len(list(folder.glob("*.jpg"))) == 3 and not ctx.state.fotos_orden
    q = pedido.queued(ctx)
    assert len(q) == 1 and q[0].candidate["data"]["fuente"] == "Cerro Porteño (cuenta oficial)"
    assert q[0].candidate["data"]["formato_pedido"] == "fixture"


def _poll(ctx: Context, uid: int, msg: dict[str, Any]) -> None:
    respx.get(f"{TG}/getUpdates").respond(json={"ok": True, "result": [{"update_id": uid, "message": msg}]})
    approvals.poll(ctx)
    app.take_pedidos(ctx)


@respx.mock
def test_foto_suelta_con_credito_va_al_pedido_abierto(ctx: Context, tmp_path: Path) -> None:
    _r, job = _opened(ctx, tmp_path)
    _mock_file(_img())
    _poll(ctx, 80, _photo_msg(62, "Crédito: BBC"))   # sin responder al mensaje del bot
    saved = list((ctx.store.root / "fotos" / "edu-nascimento").glob("*.jpg"))
    assert len(saved) == 1 and saved[0].with_suffix(".txt").read_text() == "BBC"
    assert job.state == JobState.WRITTEN and not ctx.state.fotos_pedidas and not ctx.state.fotos_pendientes


@respx.mock
def test_foto_suelta_sin_credito_pregunta_y_el_credito_cierra_el_pedido(ctx: Context, tmp_path: Path) -> None:
    r, job = _opened(ctx, tmp_path)
    _mock_file(_img())
    _poll(ctx, 81, _photo_msg(63, ""))
    texts = [json.loads(c.request.content).get("text", "") for c in r["msg"].calls]
    assert any("¿Es para la pieza #" in t and "Edu Nascimento" in t for t in texts)
    assert not any("¿De qué equipo o tema" in t for t in texts)
    assert ctx.state.fotos_pendientes and ctx.state.fotos_pedidas
    # texto que nombra la pieza y trae el crédito, respondiendo a la foto
    _poll(ctx, 82, {"message_id": 64, "chat": {"id": 4242}, "reply_to_message": {"message_id": 63},
                    "text": "Me pediste la foto para el contenido de Edu Nascimento. Crédito: BBC"})
    saved = list((ctx.store.root / "fotos" / "edu-nascimento").glob("*.jpg"))
    assert len(saved) == 1 and saved[0].with_suffix(".txt").read_text() == "BBC"
    assert job.state == JobState.WRITTEN and not ctx.state.fotos_pedidas and not ctx.state.fotos_pendientes


@respx.mock
def test_solo_credito_respondiendo_a_la_foto_toma_el_ultimo_pedido(ctx: Context, tmp_path: Path) -> None:
    _r, job = _opened(ctx, tmp_path)
    _mock_file(_img())
    _poll(ctx, 83, _photo_msg(65, ""))
    _poll(ctx, 84, {"message_id": 66, "chat": {"id": 4242}, "reply_to_message": {"message_id": 65}, "text": "Crédito: BBC"})
    assert len(list((ctx.store.root / "fotos" / "edu-nascimento").glob("*.jpg"))) == 1
    assert job.state == JobState.WRITTEN and not ctx.state.fotos_pedidas


@respx.mock
def test_foto_suelta_con_carpeta_explicita_no_se_asocia(ctx: Context, tmp_path: Path) -> None:
    _opened(ctx, tmp_path)
    _mock_file(_img())
    _poll(ctx, 85, _photo_msg(67, "foto: olimpia | crédito: X"))
    assert list((ctx.store.root / "fotos" / "olimpia").glob("*.jpg")) and ctx.state.fotos_pedidas


def test_no_pide_foto_de_un_club(tmp_path: Path) -> None:
    v = _visuals(tmp_path, [tmp_path / "fotos"])
    assert v.missing_people(["Mamelodi Sundowns", "Boca Juniors", "Edu Nascimento"], {}) == ["Edu Nascimento"]


@respx.mock
def test_rechazar_una_pieza_que_espera_foto_avisa_y_la_foto_la_rearma(ctx: Context, tmp_path: Path) -> None:
    r, job = _opened(ctx, tmp_path)
    texts = [json.loads(c.request.content).get("text", "") for c in r["msg"].calls]
    assert any("NO toques ❌" in t for t in texts)
    # ❌ por texto sobre la pieza: se cancela, pero el bot avisa que con la foto se rearma
    _poll(ctx, 90, {"message_id": 70, "chat": {"id": 4242}, "text": "No"})
    assert job.approval == "REJECTED"
    JobRunner(ctx).advance(job, cand(ctx, n=2))
    assert job.state == JobState.FAILED
    texts = [json.loads(c.request.content).get("text", "") for c in r["msg"].calls]
    assert any("Quedó cancelada" in t for t in texts)
    # la foto con crédito llega después: rehace la pieza rechazada
    _mock_file(_img())
    _poll(ctx, 91, _photo_msg(71, "Crédito: BBC"))
    assert job.state == JobState.WRITTEN and job.approval == "" and not ctx.state.fotos_pedidas
    assert len(list((ctx.store.root / "fotos" / "edu-nascimento").glob("*.jpg"))) == 1


def test_credito_sin_dos_puntos_no_es_una_carpeta() -> None:
    for txt in ("Crédito AFP", "crédito: AFP", "Credito AFP", "Crédito=AFP", "credito - AFP", "CRÉDITO AFP", "Crédito – AFP"):
        assert fotos_tg.parse_caption(txt) == ("", "AFP"), txt
        assert fotos_tg.explicit_credit(txt) == "AFP", txt
    assert fotos_tg.parse_caption("olimpia | Crédito AFP") == ("olimpia", "AFP")
    assert fotos_tg.parse_caption("foto: olimpia\nCrédito AFP") == ("olimpia", "AFP")
    assert fotos_tg.parse_caption("Créditos AFP") == ("", "AFP")
