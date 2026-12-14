"""Caption de la pieza de Diego Gómez (14-dic): créditos repetidos 8 veces y hashtags sin tildes."""

from __future__ import annotations

from bot.publish.caption import (
    CAPTION_MAX,
    compose,
    credit_items,
    credit_line,
    normalize_caption,
    with_credits,
)
from bot.publish.jobs import build_captions, photo_credits

BASE = ("Diego Gómez brilló con dos asistencias en el 2-1 de Brighton ante Everton.\n\n💬 ¿Vos qué decís? Te leemos.\n\n"
        "📰 Fuente: La Nación\n\n#DiegoGomez #Brighton #Everton #PremierLeague #FutbolIngles")


def _data(n: int) -> dict[str, object]:
    return {"backgrounds": [{"credit": f"Foto: Autor{i % 3} / CC BY 2.0 · Wikimedia Commons · editada"}
                            for i in range(n)],
            "photo": {"credit": "Foto: James Boyes from UK / CC BY 2.0 · Wikimedia Commons · editada"}}


def test_creditos_en_una_sola_linea_sin_repetir_autores() -> None:
    line = photo_credits(_data(8))
    assert line.count("James Boyes") == 1 and line.count("Autor1") == 1 and "\n" not in line
    assert line == "Fotos (editadas): James Boyes from UK, Autor0, Autor1, Autor2 (CC BY 2.0) · Wikimedia Commons"


def test_re_render_reemplaza_la_linea_en_vez_de_sumar() -> None:
    cap = BASE
    for n in range(8):   # cada corrida elige otros fondos: antes se agregaba una línea nueva por render
        items = credit_items([f"Autor{n} (CC BY 2.0)", "James Boyes from UK (CC BY 2.0)"])
        cap = with_credits(cap, items)
    assert cap.count("📷") == 1 and cap.count("James Boyes") == 1
    assert cap.startswith("Diego Gómez brilló") and "📰 Fuente: La Nación" in cap


def test_nombra_a_todos_los_autores_con_licencias_agrupadas() -> None:
    items = [(f"Autor{i}", "CC BY 2.0" if i % 2 else "CC0", True) for i in range(7)]
    line = credit_line(items)
    assert all(f"Autor{i}" in line for i in range(7)) and "más" not in line
    assert line == ("Fotos (editadas): Autor0, Autor2, Autor4, Autor6 (CC0); Autor1, Autor3, Autor5 (CC BY 2.0) "
                    "· Wikimedia Commons")
    mixed = credit_line([("Ana", "CC0", True), ("ABC Color", "", False)])
    assert mixed == "Fotos (editadas): Ana (CC0, Wikimedia Commons); ABC Color"


def test_tope_de_largo_recorta_hashtags_antes_que_creditos() -> None:
    items = [(f"Autor {i}", "CC BY-SA 4.0", True) for i in range(6)]
    head = "x" * 2080 + "\n\n📰 Fuente: La Nación"
    out = with_credits(head + "\n\n#A #B #C #D #E #F", items)
    assert len(out) <= CAPTION_MAX and "Autor 5" in out and "📰 Fuente: La Nación" in out and "#A" not in out
    long_head = "y" * 2500 + "\n\n📰 Fuente: ABC"
    cut = compose(long_head, ["#A", "#B"], "Foto: X")
    assert len(cut) <= CAPTION_MAX and "📰 Fuente: ABC" in cut and "…" in cut and "📷 Foto: X" in cut


def test_hashtags_con_tildes_segun_el_texto() -> None:
    piece = {"caption": "Diego Gómez brilló en el fútbol inglés.", "hashtags": ["DiegoGomez", "FutbolIngles", "Brighton"]}
    ig, _ = build_captions(piece, "X", [], 3)
    assert "#DiegoGómez" in ig and "#FútbolInglés" in ig and "#DiegoGomez" not in ig


def test_normalizar_caption_publicada_con_creditos_repetidos() -> None:
    bad = BASE
    for i in range(8):
        bad += f"\n\n📷 Fotos (editadas): James Boyes from UK (CC BY 2.0, Wikimedia Commons), Autor{i % 2} (CC0, Wikimedia Commons)"
    assert bad.count("📷") == 8
    fixed = normalize_caption(bad)
    assert fixed.count("📷") == 1 and fixed.count("James Boyes") == 1 and "Autor1 (CC0)" in fixed
    assert "#FútbolInglés" in fixed and "#DiegoGómez" in fixed and len(fixed) < len(bad) // 2


def test_nunca_repite_creditos_en_la_caption_final() -> None:
    cap = BASE
    for _ in range(5):
        cap = with_credits(cap, credit_items(["A (CC0)", "A (CC0)", "B (CC BY 2.0)"]))
    lines = [ln for ln in cap.split("\n") if ln.startswith("📷")]
    assert len(lines) == 1 and lines[0].count("A (") == 1


def test_normaliza_el_formato_viejo_de_creditos() -> None:
    old = ("Texto\n\n#a #b #c\n\n📷 Fotos: Ana (CC BY 2.0), Luis (CC0) · Wikimedia Commons · editadas\n\n"
           "📷 Fotos: Pedro (CC BY-SA 2.0), Luis (CC0) · Wikimedia Commons · editadas")
    out = normalize_caption(old)
    assert out.count("📷") == 1 and out.count("Luis") == 1
    assert out.endswith("Fotos (editadas): Ana (CC BY 2.0); Luis (CC0); Pedro (CC BY-SA 2.0) · Wikimedia Commons")
