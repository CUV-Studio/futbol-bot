"""Caption de resultados (captura del 13-dic: genérica, doble CTA, '#Espana', 'ref EFEA') y teclado que se esconde."""

from __future__ import annotations

from bot.ai.client import _score_hook, _table_line
from bot.notify.approvals import keyboard
from bot.publish.jobs import build_captions, clean_tag, has_cta

CTA = "💬 ¿Quién fue la figura del partido? Te leemos."


def test_hashtags_con_tildes_y_enie() -> None:
    assert clean_tag("Espana") == "España"
    assert clean_tag("#FútbolEspañol") == "FútbolEspañol"
    assert clean_tag("FutbolEspanol") == "FútbolEspañol"
    assert clean_tag("FutbolIngles") == "FútbolInglés"
    assert clean_tag("Espanyol") == "Espanyol"   # el club no se toca
    assert clean_tag("Atlético Madrid") == "AtléticoMadrid"


def test_caption_sin_ref_y_un_solo_cta() -> None:
    piece = {"caption": "Goleada del Real Madrid: 5-0 a Osasuna.\n\n¿Qué te pareció el rendimiento del equipo?",
             "hashtags": ["RealMadrid", "Espana", "#España", "LaLiga"]}
    ig, fb = build_captions(piece, "EFEA", [], 3, cta=CTA)
    assert "ref" not in ig and "EFEA" not in ig
    assert CTA not in ig                       # ya cerraba con pregunta: no se suma otro CTA
    assert ig.endswith("#RealMadrid #España #LaLiga")
    ig2, _ = build_captions({"caption": "Goleada del Real Madrid: 5-0 a Osasuna.", "hashtags": ["LaLiga"]}, "X", [],
                            3, cta=CTA)
    assert ig2.count("?") == 1 and CTA in ig2
    assert has_cta("Texto\n\n¿Lo viste? 👇") and not has_cta("Final 5-0. ¿Sorpresa? No: lo esperado.\n\nMás datos.")


def test_gancho_con_marcador_y_tabla_real() -> None:
    assert _score_hook("Real Madrid", "Osasuna", {"home": 5, "away": 0}) == "🔚 Goleada de Real Madrid: 5-0 a Osasuna"
    assert _score_hook("A", "B", {"home": 0, "away": 1}) == "🔚 Triunfo de B: 1-0 de visitante a A"
    assert _score_hook("A", "B", {"home": 2, "away": 2}) == "🔚 Empate 2-2 entre A y B"
    rows = [{"team": "Real Madrid", "rank": 2, "points": 37}, {"team": "Osasuna", "rank": 14, "points": 18}]
    assert _table_line(rows, ("Real Madrid", "Osasuna")) == \
        "\n📊 Así quedan: Real Madrid, 2° con 37 puntos · Osasuna, 14° con 18 puntos"
    assert _table_line([], ("A", "B")) == ""


def test_teclado_no_se_esconde_al_tocar() -> None:
    from types import SimpleNamespace
    job = SimpleNamespace(approval_token="efea1234", title="Real Madrid 5-0 Osasuna", dedupe_key="k")
    kb = keyboard([job])  # type: ignore[list-item]
    assert "one_time_keyboard" not in kb and kb["is_persistent"] is True
    job2 = SimpleNamespace(approval_token="abcd1234", title="Otra pieza", dedupe_key="k2")
    kb2 = keyboard([job, job2])  # type: ignore[list-item]
    texts = [b["text"] for row in kb2["keyboard"] for b in row]  # type: ignore[union-attr]
    assert "❌ #efea" in texts and "❌ #abcd" in texts
    # al resolver una, el teclado nuevo conserva solo las que quedan
    kb3 = keyboard([job2])  # type: ignore[list-item]
    texts3 = [b["text"] for row in kb3["keyboard"] for b in row]  # type: ignore[union-attr]
    assert "❌ #abcd" in texts3 and "❌ #efea" not in texts3
    kb = keyboard([])
    assert kb["keyboard"] == [[{"text": "🗓️ calendario de posteo"}]] and kb["is_persistent"]
