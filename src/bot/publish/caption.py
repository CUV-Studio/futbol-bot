"""Caption de Instagram/Facebook: hashtags con tildes y ñ, UNA sola línea de créditos de fotos y tope de largo.

Prioridad cuando no entra en 2200 caracteres: texto principal, fuente y créditos (todos los autores: las licencias CC
lo exigen) > hashtags (se recortan de atrás). Los créditos se reemplazan en cada render (antes se sumaban una vez por render y se repetían 8 veces).
"""

from __future__ import annotations

import re
import unicodedata

CAPTION_MAX = 2200
CREDIT_RE = re.compile(r"\n*📷 [^\n]*")
SOURCE_RE = re.compile(r"\n\n📰 Fuente: [^\n]*$")
WORD_RE = re.compile(r"[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]*|[a-záéíóúüñ]+|\d+")
NIE = re.compile(r"((?<![A-Za-zñÑ])[Ee]spa|Espa)n(a|ol|ola|oles|olas)(?![a-zñ])")
# Palabras de fútbol que la IA suele escribir sin tilde en los hashtags
ACCENTED = {w: w for w in ("fútbol", "inglés", "español", "alemán", "francés", "selección", "clásico", "campeón",
                           "líder", "méxico", "perú", "panamá", "bélgica", "japón", "ídolo", "árbitro", "técnico",
                           "mundial")}


def fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def accent_map(*texts: str) -> dict[str, str]:
    """{sin tilde: con tilde} con lo que ya está bien escrito en el texto de la pieza y las palabras de fútbol."""
    out = {fold(w): w for w in ACCENTED}
    for text in texts:
        for w in re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", text or ""):
            if fold(w) != w.lower():   # tiene tilde o diéresis (la ñ se conserva sola)
                out[fold(w)] = w.lower()
    return out


def clean_tag(tag: str, vocab: dict[str, str] | None = None) -> str:
    """'#FutbolIngles' → 'FútbolInglés'; sin '#' ni espacios, con ñ (#España) y las tildes que muestra el texto."""
    t = tag.lstrip("#").replace(" ", "")
    t = NIE.sub(lambda m: m.group(1) + "ñ" + m.group(2), t)
    vocab = vocab if vocab is not None else accent_map()
    words = []
    for w in WORD_RE.findall(t):
        good = vocab.get(fold(w)) if fold(w) == w.lower() else None
        words.append((good[0].upper() + good[1:] if w[0].isupper() else good) if good else w)
    return "".join(words) if "".join(WORD_RE.findall(t)) == t else t


# ---- créditos de fotos ---------------------------------------------------------------------------------------

Item = tuple[str, str, bool]   # (autor, licencia, viene de Wikimedia Commons)


def credit_items(chunks: list[str]) -> list[Item]:
    """['Autor (CC BY 2.0, Wikimedia Commons)', 'ABC Color'] → [('Autor', 'CC BY 2.0', True), ('ABC Color', '', False)],
    sin autores repetidos."""
    seen: dict[str, Item] = {}
    for chunk in chunks:
        for m in re.finditer(r"\s*([^,(]+?)(?:\s*\(([^)]*)\))?\s*(?:,|$)", chunk):
            author, raw = m.group(1).strip(), m.group(2) or ""
            if author and fold(author) not in {fold(a) for a in seen}:
                seen[author] = (author, raw.replace("Wikimedia Commons", "").strip(" ,"), "Wikimedia Commons" in raw)
    return list(seen.values())


def credit_line(items: list[Item]) -> str:
    """'Fotos (editadas): A, B (CC BY 2.0); C (CC0) · Wikimedia Commons'. Nombra SIEMPRE a todos los autores (CC BY y
    CC BY-SA lo exigen), una vez cada uno y con las licencias agrupadas. Si todas son de Commons se dice una vez al
    final; si hay propias mezcladas, cada grupo lleva su fuente."""
    if not items:
        return ""
    head = "Foto (editada): " if len(items) == 1 else "Fotos (editadas): "
    all_commons = all(c for _, _, c in items)
    groups: dict[str, list[str]] = {}
    for author, lic, commons in items:
        label = ", ".join(x for x in (lic, "Wikimedia Commons" if commons and not all_commons else "") if x)
        groups.setdefault(label, []).append(author)
    parts = [f"{', '.join(names)} ({label})" if label else ", ".join(names) for label, names in groups.items()]
    return head + "; ".join(parts) + (" · Wikimedia Commons" if all_commons else "")


# ---- armado con tope de largo ----------------------------------------------------------------------------------

def split_caption(caption: str) -> tuple[str, list[str]]:
    """(texto con CTA y fuente, hashtags): sin la línea de créditos."""
    base = CREDIT_RE.sub("", caption).rstrip()
    head, _, last = base.rpartition("\n\n")
    if last.startswith("#"):
        return head, last.split()
    return base, []


def compose(head: str, tags: list[str], credits: str = "", limit: int = CAPTION_MAX) -> str:
    """Si no entra: primero se recortan hashtags (de atrás), después el texto principal; los créditos y la fuente se
    conservan siempre (las licencias CC exigen nombrar al autor)."""
    def join(h: str, t: list[str]) -> str:
        return "\n\n".join(p for p in (h, " ".join(t), f"📷 {credits}" if credits else "") if p)

    tags = list(tags)
    while len(join(head, tags)) > limit and tags:
        tags.pop()
    over = len(join(head, tags)) - limit
    if over > 0:   # recorta el texto principal, nunca la línea de fuente
        m = SOURCE_RE.search(head)
        tail = m.group(0) if m else ""
        main = head[:m.start()] if m else head
        head = main[:max(0, len(main) - over - 1)].rstrip() + "…" + tail
    return join(head, tags)[:limit]


def with_credits(caption: str, items: list[Item], limit: int = CAPTION_MAX) -> str:
    """Pone UNA línea de créditos en la caption (reemplazando la anterior, si había)."""
    head, tags = split_caption(caption)
    return compose(head, tags, credit_line(items), limit)


def normalize_caption(caption: str, limit: int = CAPTION_MAX) -> str:
    """Arregla una caption ya armada: junta todas las líneas 📷 repetidas en una sola, sin autores repetidos."""
    lines = re.findall(r"📷 ([^\n]*)", caption)
    chunks = []
    for ln in lines:
        body = re.sub(r"^Fotos?(?: \(editadas?\))?:\s*", "", ln)
        body = re.sub(r"\s*·\s*editadas?$", "", body)   # formato viejo: «… · Wikimedia Commons · editadas»
        if body.endswith(" · Wikimedia Commons"):   # formato nuevo: cada autor lleva «(Wikimedia Commons)»
            body = re.sub(r"\)(,|$)", r", Wikimedia Commons)\1", body.removesuffix(" · Wikimedia Commons"))
        chunks.append(body)
    head, tags = split_caption(caption)
    vocab = accent_map(head)
    tags = [f"#{t}" for t in dict.fromkeys(clean_tag(x, vocab) for x in tags) if t]
    items = credit_items(chunks)
    return compose(head, tags, credit_line(items), limit)
