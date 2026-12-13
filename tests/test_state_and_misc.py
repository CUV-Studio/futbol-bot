from __future__ import annotations

import json
from pathlib import Path

import pytest

from bot.clock import iso
from bot.logging_setup import SecretMasker
from bot.notify.telegram import Notifier
from bot.publish.errors import ErrorKind, classify
from bot.render.templates import SlideBuilder
from bot.sources.apifootball import extract_events, extract_stats, normalize_fixture
from bot.sources.rss import canonical_url
from bot.state.models import State
from bot.state.store import FileStateStore, StateCorruptError

from .conftest import PY, py


def test_estado_roundtrip_y_corrupto(tmp_path: Path) -> None:
    store = FileStateStore(tmp_path)
    st = State()
    st.topics["x"] = "2026-12-01"
    store.save(st)
    assert store.load().topics == {"x": "2026-12-01"}
    (tmp_path / "state.json").write_text("{no json")
    with pytest.raises(StateCorruptError):
        store.load()


def test_poda_archiva(tmp_path: Path) -> None:
    store = FileStateStore(tmp_path)
    store.append_published({"dedupe_key": "A", "published_at": "2026-01-01T00:00:00Z"})
    store.append_published({"dedupe_key": "B", "published_at": "2026-12-10T00:00:00Z"})
    assert store.prune(py(2026, 12, 13, 12), 90) == 1
    assert store.published_keys() == {"A", "B"}   # el archivo sigue contando para dedupe
    assert (tmp_path / "archive" / "2026-01.jsonl").exists()


def test_antispam_y_mascara() -> None:
    n = Notifier("", "")
    st = State()
    now = py(2026, 12, 13, 12)
    assert n.send("WARN", "a", state=st, alert_key="k", now=now) is False   # sin token no envía, pero registra
    n.send("WARN", "a", state=st, alert_key="k", now=now)
    assert len(n.sent) == 1
    m = SecretMasker(["supersecreto"])
    assert m.mask("x supersecreto https://g?access_token=abc&y=1") == "x *** https://g?access_token=***&y=1"


def test_clasificacion_errores_meta() -> None:
    assert classify(400, 190, None, "", False) == ErrorKind.TOKEN
    assert classify(400, 4, None, "", False) == ErrorKind.RATE_LIMIT
    assert classify(400, 9007, 2207027, "", False) == ErrorKind.NOT_READY
    assert classify(400, 36003, None, "", False) == ErrorKind.BAD_MEDIA
    assert classify(500, None, None, "", False) == ErrorKind.TRANSIENT
    assert classify(400, 100, None, "Invalid collaborators", False) == ErrorKind.COLLABORATOR


def test_normalizacion_api_football() -> None:
    from bot.demo import fixture
    raw = fixture(1, 250, "Apertura", 1, 2, py(2026, 12, 13, 20), "FT", (2, 1), with_detail=True)
    d = normalize_fixture(raw, PY)
    assert d["hora_py"] == "20:00" and d["fecha_py"] == "domingo 13/12"
    ev = extract_events(raw)
    assert [e["type"] for e in ev] == ["goal", "penalty", "red", "goal"] and ev[1]["minute"] == "45+2"
    assert extract_stats(raw)[0] == {"label": "Posesión", "home": "58%", "away": "42%", "home_num": 58.0,
                                     "away_num": 42.0}


def test_url_canonica() -> None:
    assert canonical_url("https://A.com/x/?utm_source=f&id=3") == "https://a.com/x?id=3"


def test_plantillas_de_todos_los_pilares() -> None:
    from bot.config import TEMPLATES_DIR, load_settings
    from bot.demo import fixture
    s = load_settings({})
    b = SlideBuilder(TEMPLATES_DIR, s.section("render"))
    raw = fixture(1, 250, "Apertura", 1, 2, py(2026, 12, 13, 20), "FT", (2, 1), with_detail=True)
    data = normalize_fixture(raw, PY) | {"events": extract_events(raw), "stats": extract_stats(raw),
                                         "standings": [], "next": None}
    sl = {"titulo": "Título", "cuerpo": "Cuerpo", "dato_destacado": None}
    cases = {"NOTICIA": 3, "PREVIA": 1, "POST_PARTIDO": 4, "HISTORIA_DATO": 5}
    for pillar, n in cases.items():
        assert len(b.build(pillar, {"slides": [sl] * n}, data)) == n
    agenda = b.build("AGENDA", {"slides": [sl]}, {"fecha_py": "x", "fixtures": [data] * 6})
    assert len(agenda) == 3   # portada + 2 páginas de 4
    assert "2-1" in b.build("POST_PARTIDO", {"slides": [sl] * 4}, data)[0]
    assert json.dumps(iso(py(2026, 12, 13, 21)))
