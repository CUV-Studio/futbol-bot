"""Fotos libres (Wikidata + Commons) y escudos: sin red real."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from bot.media.photos import CrestFinder, PhotoFinder, Visuals


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 80), (200, 120, 40)).save(buf, "JPEG")
    return buf.getvalue()


def _human(qid: str, label: str, occupation: str = "Q937857", image: str | None = "Foto.jpg") -> dict[str, Any]:
    claims: dict[str, Any] = {
        "P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5"}}}}],
        "P106": [{"mainsnak": {"datavalue": {"value": {"id": occupation}}}}],
    }
    if image:
        claims["P18"] = [{"mainsnak": {"datavalue": {"value": image}}}]
    return {"labels": {"es": {"value": label}}, "aliases": {}, "claims": claims}


def _handler(license_name: str = "CC BY-SA 4.0", calls: list[str] | None = None) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(req.url))
        p = req.url.params
        if req.url.host == "www.wikidata.org" and p.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q1"}, {"id": "Q2"}, {"id": "Q3"}]})
        if req.url.host == "www.wikidata.org":
            return httpx.Response(200, json={"entities": {
                "Q1": _human("Q1", "Miguel Almirón", occupation="Q33999"),         # actor homónimo: no
                "Q2": _human("Q2", "Pablo Almirón"),                               # otro nombre: no
                "Q3": _human("Q3", "Miguel Almirón"),
            }})
        if req.url.host == "commons.wikimedia.org":
            return httpx.Response(200, json={"query": {"pages": {"1": {"imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/x/Foto.jpg", "mime": "image/jpeg",
                "extmetadata": {"LicenseShortName": {"value": license_name},
                                "Artist": {"value": '<a href="u">Fotógrafo Ejemplo</a>'}}}]}}}})
        if req.url.host == "upload.wikimedia.org":
            return httpx.Response(200, content=_jpeg(), headers={"content-type": "image/jpeg"})
        if req.url.host == "www.thesportsdb.com" and "lookup_all_teams" in req.url.path:
            return httpx.Response(200, json={"teams": []})
        if req.url.host == "www.thesportsdb.com":
            return httpx.Response(200, json={"teams": [
                {"strTeam": "Olimpia", "strSport": "Basketball", "strBadge": "https://x/basket.png"},
                {"strTeam": "CD Olimpia", "strSport": "Soccer", "strCountry": "Honduras",
                 "strBadge": "https://x/honduras.png"},
                {"strTeam": "Club Olimpia", "strTeamAlternate": "Olimpia", "strSport": "Soccer",
                 "strCountry": "Paraguay", "strBadge": "https://x/olimpia.png"}]})
        return httpx.Response(404)
    return httpx.MockTransport(handle)


def test_busca_futbolista_con_licencia_libre_y_aplica_duotono(tmp_path: Path) -> None:
    calls: list[str] = []
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=_handler(calls=calls)))
    photo = pf.find("Miguel Almirón")
    assert photo is not None and photo.file == "Foto.jpg"
    assert photo.credit == "Foto: Fotógrafo Ejemplo / CC BY-SA 4.0 · Wikimedia Commons"
    uri = pf.duotone_uri(photo)
    assert uri and uri.startswith("data:image/jpeg;base64,")
    n = len(calls)
    assert pf.find("Miguel Almirón") is not None and len(calls) == n   # caché


def test_rechaza_licencias_no_libres(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img",
                     client=httpx.Client(transport=_handler("CC BY-NC-SA 4.0")))
    assert pf.find("Miguel Almirón") is None


def test_escudo_solo_de_futbol(tmp_path: Path) -> None:
    cf = CrestFinder(tmp_path / "c.json", client=httpx.Client(transport=_handler()))
    assert cf.find("Olimpia") == "https://x/olimpia.png"


def test_visuals_noticia_foto_y_escudo(tmp_path: Path) -> None:
    client = httpx.Client(transport=_handler())
    v = Visuals(PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=client),
                CrestFinder(tmp_path / "c.json", client=client))
    extra = v.resolve("NOTICIA", {"entidades": ["Miguel Almirón", "Olimpia"]})
    assert extra["photo"]["credit"].startswith("Foto: Fotógrafo Ejemplo")
    assert extra["crest_logo"] == "https://x/olimpia.png"
    assert Visuals(None, None).resolve("NOTICIA", {"entidades": ["X"]}) == {"tema_visual": "estadio", "visual_source": "bosquejo"}   # sin foto: ilustración propia


def test_escudo_desde_partidos_conocidos(tmp_path: Path) -> None:
    cf = CrestFinder(tmp_path / "c.json", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    cf.learn({"Club Olimpia": "https://r2.thesportsdb.com/olimpia.png", "Cerro Porteño": "https://r2/cerro.png"})
    assert cf.find("Olimpia") == "https://r2.thesportsdb.com/olimpia.png"
    assert cf.find("Cerro Porteño") == "https://r2/cerro.png"


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (500, 500), (0, 0, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def test_club_escudo_y_foto_libres_de_wikidata(tmp_path: Path) -> None:
    def club(label: str, country: str) -> dict[str, Any]:
        v = lambda x: [{"mainsnak": {"datavalue": {"value": x}}}]  # noqa: E731
        return {"labels": {"es": {"value": label}}, "aliases": {}, "claims": {
            "P31": v({"id": "Q476028"}), "P641": v({"id": "Q2736"}), "P17": v({"id": country}),
            "P154": v(f"Escudo {label}.svg"), "P18": v(f"Foto {label}.jpg")}}

    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if p.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q10"}, {"id": "Q11"}]})
        if req.url.host == "www.wikidata.org":
            return httpx.Response(200, json={"entities": {"Q10": club("Club Olimpia", "Q790"),     # Honduras
                                                          "Q11": club("Club Olimpia", "Q733")}})   # Paraguay
        if req.url.host == "commons.wikimedia.org":
            title = p.get("titles", "")
            return httpx.Response(200, json={"query": {"pages": {"1": {"imageinfo": [{
                "thumburl": f"https://upload.wikimedia.org/{'logo.png' if 'Escudo' in title else 'foto.jpg'}",
                "mime": "image/png", "extmetadata": {"LicenseShortName": {"value": "Public domain"},
                                                     "Artist": {"value": "Autor"}}}]}}}})
        if req.url.path.endswith("logo.png"):
            return httpx.Response(200, content=_png())
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    got = Visuals(pf, None).resolve("HISTORIA_DATO", {"equipo": "Olimpia"})
    assert got["crest_logo"].startswith("data:image/png;base64,")
    assert got["photo"]["uri"].startswith("data:image/jpeg") and "Public domain" in got["photo"]["credit"]
    # entidad sin "equipo": se deduce del entity
    assert Visuals(pf, None).subjects("HISTORIA_DATO", {"entity": "seleccion-paraguay"})[1] == ["Paraguay"]


def test_fondos_distintos_por_slide_y_rotacion(tmp_path: Path) -> None:
    from bot.render.templates import SlideBuilder  # noqa: F401  (la rotación por slide se prueba abajo)

    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "commons.wikimedia.org" and p.get("generator") == "search":
            q = p.get("gsrsearch", "").split(" filetype")[0]
            pages = {}
            for i in range(3):
                title = f"File:{q} {i}.jpg" if i else f"File:{q} logo.png"   # el logo se descarta
                pages[str(i)] = {"index": i, "title": title, "imageinfo": [{
                    "thumburl": f"https://upload.wikimedia.org/{q.replace(' ', '_')}_{i}.jpg", "mime": "image/jpeg",
                    "width": 1600, "height": 1000,
                    "extmetadata": {"LicenseShortName": {"value": "CC BY 2.0" if i != 2 else "CC BY-NC 2.0"},
                                    "Artist": {"value": "Autor"}}}]}
            return httpx.Response(200, json={"query": {"pages": pages}})
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    v = Visuals(pf, None, generic=["estadio lleno", "hinchada"])
    used: dict[str, str] = {}
    got = v.backgrounds("HISTORIA_DATO", {"fondos": ["Maracaná 1950"]}, 3, used, "2026-12-13")
    assert [g["subject"] for g in got] == ["Maracaná 1950", "estadio lleno", "hinchada"]
    assert all("NC" not in g["credit"] and g["credit"].endswith("editada") for g in got)
    assert len({g["file"] for g in got}) == 3 and len(used) == 3
    # al día siguiente no repite los mismos archivos: no quedan libres (solo había 1 válido por búsqueda)
    again = v.backgrounds("HISTORIA_DATO", {"fondos": ["Maracaná 1950"]}, 3, used, "2026-12-14")
    assert again == []


def test_creditos_en_el_caption() -> None:
    from bot.publish.jobs import photo_credits

    data = {"photo": {"credit": "Foto: Ana / CC BY-SA 4.0 · Wikimedia Commons · editada"},
            "backgrounds": [{"credit": "Foto: Luis / CC BY 2.0 · Wikimedia Commons · editada"},
                            {"credit": "Foto: Ana / CC BY-SA 4.0 · Wikimedia Commons · editada"}]}
    data["backgrounds"].append({"credit": "Foto: ABC Color"})
    assert photo_credits(data) == ("Fotos (editadas): Ana (CC BY-SA 4.0, Wikimedia Commons); Luis (CC BY 2.0, "
                                   "Wikimedia Commons); ABC Color")
    assert photo_credits({}) == ""


def test_pertinencia_y_tema_visual() -> None:
    from bot.media.photos import Photo, is_relevant, visual_theme

    ph = Photo("q", "Hinchada Olimpia 27-3-2011.jpg", "u", "a", "CC BY-SA 4.0", tags="hinchada olimpia 27 3 2011 jpg club olimpia")
    assert is_relevant(ph, ["Olimpia"]) and not is_relevant(ph, ["Cerro Porteño"])
    assert not is_relevant(ph, ["Club Estadio"])   # palabras genéricas no cuentan
    viejo = Photo("q", "Estadio Defensores del Chaco.jpg", "u", "a", "CC0")   # caché sin tags: usa el nombre
    assert is_relevant(viejo, ["Defensores del Chaco"])
    assert visual_theme("NOTICIA", {"categoria": "fichaje_oficial"}) == "fichaje"
    assert visual_theme("NOTICIA", {"categoria": "otro", "entidades": ["Paraguay"]}) == "hinchada"
    assert visual_theme("NOTICIA", {"categoria": "rumor", "entidades": ["Boca"]}) == "estadio"
    assert visual_theme("LEGIONARIOS", {}) == "legionarios"
    assert visual_theme("NOTICIA", {"tema_visual": "gol"}) == "gol"


def test_noticia_sin_banco_generico_y_solo_fotos_que_nombran_al_club(tmp_path: Path) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "commons.wikimedia.org" and p.get("generator") == "search":
            q = p.get("gsrsearch", "").split(" filetype")[0]
            title = "File:Tribuna llena 2019.jpg" if "Olimpia" in q else f"File:{q} 1.jpg"
            pages = {"1": {"index": 1, "title": title, "categories": [{"title": "Category:Stadiums"}],
                           "imageinfo": [{"thumburl": f"https://upload.wikimedia.org/{abs(hash(q))}.jpg",
                                          "mime": "image/jpeg", "width": 1600, "height": 1000,
                                          "extmetadata": {"LicenseShortName": {"value": "CC BY 2.0"},
                                                          "Artist": {"value": "Autor"}}}]}}
            return httpx.Response(200, json={"query": {"pages": pages}})
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    v = Visuals(pf, None, generic=["estadio lleno"])
    # la búsqueda "Olimpia estadio" trae una tribuna que no nombra a Olimpia: no se usa; y no hay banco genérico
    assert v.backgrounds("NOTICIA", {"entidades": ["Olimpia"]}, 2, {}, "2026-12-13") == []
    # en historias el banco genérico sigue disponible
    got = v.backgrounds("HISTORIA_DATO", {"equipo": "Olimpia"}, 1, {}, "2026-12-13")
    assert [g["subject"] for g in got] == ["estadio lleno"]


def test_slides_sin_foto_llevan_ilustracion_y_no_repiten_foto() -> None:
    from bot.config import load_settings
    from bot.render.templates import SlideBuilder

    root = Path(__file__).resolve().parents[1]
    b = SlideBuilder(root / "templates", load_settings({}).section("render"))
    slides = [{"titulo": f"Título número {i}", "cuerpo": "Texto", "dato_destacado": None} for i in range(3)]
    data = {"categoria": "fichaje_oficial", "entidades": ["Olimpia"], "tema_visual": "fichaje",
            "photo": {"uri": "data:image/jpeg;base64,FOTOUNICA", "credit": "Foto: Ana"}}
    html = b.build("NOTICIA", {"slides": slides}, data, key="k")
    assert "has-photo" in html[0] and "ill-fichaje" not in html[0]
    assert "has-ill" in html[1] and "ill-fichaje" in html[1] and "FOTOUNICA" not in html[1]
    assert "ill-estadio" in html[2]
    for tema in ("fichaje", "lesion", "gol", "declaracion", "hinchada", "estadio", "pizarra", "legionarios", "otro"):
        out = b.build("NOTICIA", {"slides": slides[:1]}, {"tema_visual": tema}, key=tema)
        assert "<svg class=\"ill" in out[0]


def test_filtros_bosquejo_y_historieta() -> None:
    import io

    from PIL import Image

    from bot.media.photos import sketch_effect

    img = Image.open(io.BytesIO(_jpeg())).convert("L").resize((120, 80))
    for style in ("lapiz", "comic"):
        out = sketch_effect(img, style)
        assert out.mode == "RGB" and out.size == img.size
    assert Visuals(None, None, styles=["lapiz", "nada"]).styles == ["lapiz"]
    assert Visuals(None, None, styles=[]).styles == list(PhotoFinder.STYLES)


def test_alias_lleva_al_escudo_de_la_seleccion(tmp_path: Path, monkeypatch: Any) -> None:
    import bot.media.photos as ph

    monkeypatch.setattr(ph, "CREST_DIR", tmp_path)
    (tmp_path / "paraguay.png").write_bytes(_jpeg())   # escudo cargado a mano
    v = Visuals(None, None, aliases={"Gustavo Alfaro": "Paraguay", "Decano": "Olimpia"})
    people, teams = v.subjects("NOTICIA", {"entidades": ["Gustavo Alfaro"]})
    assert people == ["Gustavo Alfaro"] and teams == ["Paraguay"]
    assert v.subjects("NOTICIA", {"entidades": ["Decano", "Cerro Porteño"]})[1] == ["Olimpia", "Cerro Porteño"]
    got = v.resolve("NOTICIA", {"categoria": "declaracion", "entidades": ["Gustavo Alfaro"]})
    assert got["crest_logo"].startswith("data:image/png;base64,") and got["crest_team"] == "Paraguay"
    assert got["tema_visual"] == "declaracion"


def test_grade_natural_mantiene_el_color() -> None:
    from bot.media.photos import natural_grade

    img = Image.new("RGB", (1600, 900), "#C83C28")
    out = natural_grade(img, 1080)
    assert out.size == (1080, 607) and out.mode == "RGB"
    r, g, b = out.resize((1, 1)).getpixel((0, 0))
    assert r > g + 40 and r > b + 40   # sigue siendo rojo: no es un duotono


def test_escudos_en_agenda_y_resultados(tmp_path: Path, monkeypatch: Any) -> None:
    import bot.media.photos as ph
    from bot.config import load_settings
    from bot.render.templates import SlideBuilder

    monkeypatch.setattr(ph, "CREST_DIR", tmp_path)
    (tmp_path / "olimpia.png").write_bytes(_jpeg())

    class Crests:
        def find(self, name: str) -> str | None:
            return "https://x/cerro.png" if name == "Cerro Porteño" else None

    v = Visuals(None, Crests(), aliases={"Decano": "Olimpia"})  # type: ignore[arg-type]
    data = {"fixtures": [{"home": {"name": "Decano", "logo": "https://api/olimpia-viejo.png"},
                          "away": {"name": "Cerro Porteño", "logo": None}},
                         {"home": {"name": "Ameliano", "logo": None}, "away": {"name": "Trinidense", "logo": "u"}}]}
    got = v.fill_logos(data)
    f0, f1 = got["fixtures"]
    assert f0["home"]["logo"].startswith("data:image/png;base64,")   # el cargado a mano gana
    assert f0["away"]["logo"] == "https://x/cerro.png"
    assert f1["home"]["logo"] is None and f1["away"]["logo"] == "u"
    root = Path(__file__).resolve().parents[1]
    b = SlideBuilder(root / "templates", load_settings({}).section("render"))
    html = b.build("AGENDA", {"slides": [{"titulo": "Partidos de hoy", "cuerpo": "x", "dato_destacado": None}]},
                   {**got, "fecha_py": "sáb 14/03"}, key="a")
    assert html[0].count("<div class=\"crest-strip\">") == 1 and "https://x/cerro.png" in html[0]


def test_portada_de_resultado_con_foto_del_partido(tmp_path: Path, monkeypatch: Any) -> None:
    import bot.media.photos as ph

    monkeypatch.setattr(ph, "OWN_DIR", tmp_path / "fotos")
    d = tmp_path / "fotos" / "atletico-madrid"
    d.mkdir(parents=True)
    (d / "festejo.jpg").write_bytes(_jpeg())
    (d / "festejo.txt").write_text("Foto: Juan Pérez, con permiso", encoding="utf-8")
    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", offline=True)
    v = Visuals(pf, None)
    data = {"home": {"name": "Atlético Madrid", "logo": None}, "away": {"name": "Valencia", "logo": None},
            "goals": {"home": 2, "away": 2}}
    assert v.subjects("POST_PARTIDO", data)[1] == ["Atlético Madrid", "Valencia"]
    got = v.resolve("POST_PARTIDO", data)
    assert got["photo"]["uri"].startswith("data:image/jpeg") and got["photo"]["credit"] == "Foto: Juan Pérez, con permiso"
    # si la foto ya viene cargada, no se pisa
    assert "photo" not in v.resolve("POST_PARTIDO", {**data, "photo": {"uri": "data:x"}})


def test_fotos_por_categoria_de_commons_y_escudo_de_api_football(tmp_path: Path) -> None:
    seen: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "commons.wikimedia.org" and p.get("generator") == "categorymembers":
            seen.append(p.get("gcmtitle", ""))
            pages = {"1": {"title": "File:Albirroja festejo 2026.jpg", "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/a.jpg", "mime": "image/jpeg", "width": 1600, "height": 1000,
                "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "Artist": {"value": "Ana"}}}]}}
            return httpx.Response(200, json={"query": {"pages": pages}})
        if req.url.host == "commons.wikimedia.org":
            return httpx.Response(200, json={"query": {"pages": {}}})
        if req.url.host == "v3.football.api-sports.io":
            return httpx.Response(200, json={"response": [
                {"team": {"name": "Olimpia", "country": "Honduras", "logo": "https://h/olimpia-hn.png"}},
                {"team": {"name": "Olimpia", "country": "Paraguay", "logo": "https://h/olimpia-py.png"}}]})
        if "thesportsdb" in req.url.host:
            return httpx.Response(200, json={"teams": None})
        return httpx.Response(200, content=_jpeg())

    client = httpx.Client(transport=httpx.MockTransport(handle))
    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=client)
    pf.index["club:paraguay"] = {"logo": None, "image": None, "category": "Paraguay national football team"}
    v = Visuals(pf, None)
    got = v.backgrounds("NOTICIA", {"entidades": ["Paraguay"]}, 1, {}, "2026-12-13")
    assert seen == ["Category:Paraguay national football team"] and got[0]["subject"].startswith("cat:")
    cf = CrestFinder(tmp_path / "c.json", client=client, apifootball_key="k")
    assert cf.find("Olimpia") == "https://h/olimpia-py.png"


# --- pieza #3267: nunca la cara de otra persona ---------------------------------------------------------------

def test_foto_de_politico_de_la_categoria_del_club_no_es_fondo() -> None:
    from bot.media.photos import Photo, looks_like_person
    pettengill = Photo("Club Cerro Porteño", "Luis pettengill.png", "u", "a", "CC0",
                       tags="luis pettengill pettengill surname politicians of paraguay")
    estadio = Photo("Club Cerro Porteño", "Panorámica La Nueva Olla.jpg", "u", "a", "CC BY-SA 4.0",
                    tags="panoramica la nueva olla estadio general pablo rojas")
    assert looks_like_person(pettengill)
    assert not looks_like_person(estadio)


def _homonimos(team_of_q3: str = "") -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "www.wikidata.org" and p.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q1"}, {"id": "Q3"}]})
        if req.url.host == "www.wikidata.org":
            q1 = _human("Q1", "Miguel Almirón", image="Otro.jpg")
            q3 = _human("Q3", "Miguel Almirón")
            if team_of_q3:
                q3["claims"]["P54"] = [{"mainsnak": {"datavalue": {"value": {"id": team_of_q3}}}}]
            return httpx.Response(200, json={"entities": {"Q1": q1, "Q3": q3}})
        return _handler().handle_request(req)
    return httpx.MockTransport(handle)


def test_dos_futbolistas_homonimos_sin_club_no_da_foto(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=_homonimos()))
    assert pf.find("Miguel Almirón") is None


def test_homonimos_elige_el_que_jugo_en_el_club(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=_homonimos("Q999")))
    photo = pf.find("Miguel Almirón", team_qid="Q999")
    assert photo is not None and photo.file == "Foto.jpg"


def test_slide_photos_sin_foto_segura_deja_el_slide_sin_cara(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", offline=True)
    pf.index["edu nascimento"] = None
    v = Visuals(pf, None)
    out = v.slide_photos({"protagonistas": ["Edu Nascimento", ""]}, ["Cerro Porteño"], {})
    assert out == {"2": {"uri": "", "credit": "", "subject": "Edu Nascimento"}}


def _ov_result(i: int, title: str, lic: str = "by", creator: str = "Ana Pérez", w: int = 1600, tags: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"id": f"id{i}", "title": title, "license": lic, "license_version": "2.0", "creator": creator,
            "width": w, "height": 1000, "url": f"https://live.staticflickr.com/{i}.jpg", "source": "flickr",
            "tags": [{"name": t} for t in tags]}


def _ov_finder(tmp_path: Path, results: list[dict[str, Any]]) -> PhotoFinder:
    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.openverse.org":
            return httpx.Response(200, json={"results": results})
        return httpx.Response(404)
    return PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))


def test_openverse_solo_licencias_libres_con_autor_y_credito_de_flickr(tmp_path: Path) -> None:
    pf = _ov_finder(tmp_path, [
        _ov_result(1, "Hinchada de Cerro Porteño"),
        _ov_result(2, "Cerro Porteño NC", lic="by-nc"),
        _ov_result(3, "Cerro Porteño ND", lic="by-nd"),
        _ov_result(4, "Cerro Porteño sin autor", creator=""),
        _ov_result(5, "Cerro Porteño chica", w=400),
        _ov_result(6, "Cerro Porteño CC0", lic="cc0", creator=""),
    ])
    got = pf.openverse("Cerro Porteño")
    assert [p.file for p in got] == ["ov:id1", "ov:id6"]
    assert got[0].credit == "Foto: Ana Pérez / CC BY 2.0 · Flickr"
    assert got[1].license == "CC0"


def test_fondos_suma_openverse_cuando_commons_no_alcanza(tmp_path: Path) -> None:
    pf = _ov_finder(tmp_path, [_ov_result(1, "Cerro Porteño vs Olimpia clásico")])
    out = pf.search_backgrounds("Cerro Porteño Olimpia")
    assert [p.source for p in out] == ["Flickr"] and "olimpia" in out[0].tags


def test_foto_de_persona_en_openverse_exige_nombre_completo_y_futbol(tmp_path: Path) -> None:
    pf = _ov_finder(tmp_path, [
        _ov_result(1, "Gustavo Gómez", tags=("selfie",)),
        _ov_result(2, "Gustavo Gómez - Palmeiras football match", tags=("futebol",)),
    ])
    ph = pf.person_photo_openverse("Gustavo Gómez")
    assert ph is not None and ph.file == "ov:id2"
    assert _ov_finder(tmp_path / "x", [_ov_result(1, "Gómez en el parque")]).person_photo_openverse("Gustavo Gómez") is None
    assert pf.person_photo_openverse("Gómez") is None   # un solo apellido: nunca


def test_cobertura_cuenta_piezas_que_ganan_foto(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from bot.cobertura_fotos import medir

    pf_results = [_ov_result(1, "Cerro Porteño hinchada")]
    job = SimpleNamespace(created_at="2026-12-13", data={"entidades": ["Cerro Porteño"]}, visual_source="bosquejo",
                          pillar="NOTICIA", title="Cerro ficha")
    ctx = SimpleNamespace(state=SimpleNamespace(jobs={"a": job}), store=SimpleNamespace(root=tmp_path))
    import bot.cobertura_fotos as cf
    orig = cf.PhotoFinder
    cf.PhotoFinder = lambda i, d: _ov_finder(tmp_path, pf_results)  # type: ignore[assignment,misc]
    try:
        out = medir(ctx)  # type: ignore[arg-type]
    finally:
        cf.PhotoFinder = orig  # type: ignore[misc]
    assert "ganan foto: 1" in out[1]


def test_ilustracion_conceptual_con_colores_del_club_y_sin_foto() -> None:
    from bot.config import load_settings
    from bot.render.templates import SlideBuilder

    root = Path(__file__).resolve().parents[1]
    b = SlideBuilder(root / "templates", load_settings({}).section("render"))
    v = Visuals(None, None, club_colors={"Cerro Porteño": ["#1E3A8A", "#B91C1C"]})
    extra = v.resolve("NOTICIA", {"entidades": ["Cerro Porteño"], "tema_visual": "fichaje"})
    assert extra["visual_source"] == "bosquejo" and extra["colores_club"] == ["#1E3A8A", "#B91C1C"]
    html = b.build("NOTICIA", {"slides": [{"titulo": "Cerro ficha", "cuerpo": "x", "dato_destacado": None}]},
                   {"tema_visual": "fichaje", **extra}, key="k")
    assert "ill-protagonista" in html[0] and "ILUSTRACIÓN CONCEPTUAL" in html[0] and "#1E3A8A" in html[0]


def _homonimos_ronaldo(sitelinks_hijo: int) -> httpx.MockTransport:
    base = _handler()

    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "www.wikidata.org" and p.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q1"}, {"id": "Q2"}]})
        if req.url.host == "www.wikidata.org":
            padre, hijo = _human("Q1", "Cristiano Ronaldo"), _human("Q2", "Cristiano Ronaldo")
            padre["sitelinks"] = {f"w{i}": {} for i in range(150)}
            hijo["sitelinks"] = {f"w{i}": {} for i in range(sitelinks_hijo)}
            return httpx.Response(200, json={"entities": {"Q1": padre, "Q2": hijo}})
        return base.handler(req)
    return httpx.MockTransport(handle)


def test_homonimos_ronaldo_elige_al_claramente_mas_conocido(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=_homonimos_ronaldo(3)))
    assert pf.find("Cristiano Ronaldo") is not None


def test_homonimos_ronaldo_parejos_sigue_sin_foto(tmp_path: Path) -> None:
    pf = PhotoFinder(tmp_path / "i.json", tmp_path / "img", client=httpx.Client(transport=_homonimos_ronaldo(120)))
    assert pf.find("Cristiano Ronaldo") is None


def test_historia_con_dos_clubes_resuelve_los_dos_escudos(tmp_path: Path, monkeypatch: Any) -> None:
    import bot.media.photos as ph

    monkeypatch.setattr(ph, "CREST_DIR", tmp_path)
    (tmp_path / "ajax.png").write_bytes(_jpeg())
    (tmp_path / "milan.png").write_bytes(_jpeg())
    v = Visuals(None, None)
    data = {"tema": "Ajax 6, Milan 0", "equipo": "Ajax", "equipos": ["Ajax", "Milan"], "facts": ["x"]}
    assert v.subjects("HISTORIA_DATO", data)[1] == ["Ajax", "Milan"]
    got = v.resolve("HISTORIA_DATO", data)
    assert [c["name"] for c in got["crest_logos"]] == ["Ajax", "Milan"]
    assert got["crest_logo"] == got["crest_logos"][0]["uri"]
    # si falta el escudo de uno, se usa el que haya (nunca un hueco)
    (tmp_path / "milan.png").unlink()
    got = v.resolve("HISTORIA_DATO", data)
    assert [c["name"] for c in got["crest_logos"]] == ["Ajax"]


def test_plantilla_historia_muestra_los_dos_escudos() -> None:
    templates = Path(__file__).resolve().parents[1] / "templates"
    for name in ("slide.html", "relato.html"):
        src = (templates / "historia" / name).read_text()
        assert "crest_logos" in src and "crest-badges" in src and "crest-hero duo" in src


def test_fondos_descartan_futbol_americano_y_otros_deportes(tmp_path: Path) -> None:
    from bot.media.photos import Photo, is_soccer

    assert not is_soccer(Photo("q", "a.jpg", "u", "A", "CC BY", tags="graz giants american football austria helmets"),
                         "Germany national football team 2014")
    assert not is_soccer(Photo("q", "b.jpg", "u", "A", "CC BY", tags="autobus de la seleccion football"), "Mineirao")
    assert not is_soccer(Photo("q", "c.jpg", "u", "A", "CC BY", tags="paisaje sin relacion"), "Mineirao 2014")
    assert is_soccer(Photo("q", "d.jpg", "u", "A", "CC BY", tags="brasil alemania world cup 2014 semi final"), "x")
    assert is_soccer(Photo("q", "e.jpg", "u", "A", "CC BY", tags="olimpia"), "cat:Club Olimpia")

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.host == "commons.wikimedia.org":
            pages = {}
            for i, title in enumerate(["Austria Giants american football helmets.jpg", "Mineirao 2014 world cup.jpg"]):
                pages[str(i)] = {"index": i, "title": f"File:{title}", "imageinfo": [{
                    "thumburl": f"https://upload.wikimedia.org/{i}.jpg", "mime": "image/jpeg", "width": 1600,
                    "height": 1000, "extmetadata": {"LicenseShortName": {"value": "CC BY 2.0"},
                                                    "Artist": {"value": "Autor"}}}]}
            return httpx.Response(200, json={"query": {"pages": pages}})
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    out = pf.search_backgrounds("Mineirão 2014 football")
    assert [p.file for p in out] == ["Mineirao 2014 world cup.jpg"]
    assert out[0].credit.startswith("Foto: Autor / CC BY 2.0")


def test_fotos_commons_fijas_de_la_historia_mandan_y_sin_foto_confiable_no_hay_fondo(tmp_path: Path) -> None:
    def handle(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.host == "commons.wikimedia.org" and p.get("titles"):
            return httpx.Response(200, json={"query": {"pages": {"1": {"imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/fija.jpg", "mime": "image/jpeg",
                "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}, "Artist": {"value": "Fotógrafa"}}}]}}}})
        if req.url.host in ("commons.wikimedia.org", "api.openverse.org", "www.wikidata.org"):
            return httpx.Response(200, json={})
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    v = Visuals(pf, None)
    got = v.backgrounds("HISTORIA_DATO", {"fotos_commons": ["File:Fija.jpg"], "fondos": ["x y"]}, 3, {}, "2026-12-30")
    assert [g["subject"] for g in got] == ["Fija.jpg"]
    assert "Fotógrafa" in got[0]["credit"] and "Wikimedia Commons" in got[0]["credit"]
    assert v.backgrounds("HISTORIA_DATO", {"fondos": ["x y"]}, 3, {}, "2026-12-30") == []   # neutro, no foto errónea


def test_foto_web_con_credito_y_enlace_solo_si_es_de_futbol(tmp_path: Path) -> None:
    page = ('<html><head><meta property="og:title" content="Brasil vs Alemania, semifinal del Mundial 2014">'
            '<meta property="og:site_name" content="Wikipedia"><meta property="og:image" content="/img/partido.jpg">'
            '</head></html>')
    nfl = '<meta property="og:title" content="NFL quarterback"><meta property="og:image" content="https://x.com/a.jpg">'

    def handle(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/wiki/ok":
            return httpx.Response(200, text=page)
        if req.url.path == "/wiki/nfl":
            return httpx.Response(200, text=nfl)
        return httpx.Response(200, content=_jpeg())

    pf = PhotoFinder(tmp_path / "p.json", tmp_path / "img", client=httpx.Client(transport=httpx.MockTransport(handle)))
    ph = pf.web_photo("https://es.example.org/wiki/ok")
    assert ph is not None and ph.url == "https://es.example.org/img/partido.jpg"
    assert ph.credit == "Foto: Wikipedia (es.example.org)" and ph.link.endswith("/wiki/ok")
    assert pf.web_photo("https://es.example.org/wiki/nfl") is None
    assert pf.web_photo("http://insegura.example.org/x") is None
    got = Visuals(pf, None).backgrounds("HISTORIA_DATO", {"paginas_web": ["https://es.example.org/wiki/ok"]}, 2, {},
                                         "2026-12-30")
    assert got[0]["link"].endswith("/wiki/ok") and got[0]["credit"].startswith("Foto: Wikipedia")
    from bot.publish.jobs import credit_chunks, photo_links
    assert credit_chunks({"backgrounds": got}) == ["Wikipedia (es.example.org)"]
    assert photo_links({"backgrounds": got}) == ["https://es.example.org/wiki/ok"]
