"""Plantillas Jinja2 por pilar: arma el HTML de cada slide (sin navegador, testeable)."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

from jinja2 import ChainableUndefined, Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from ..ai.hooks import cover_hook
from ..media.own_photos import slug as slugify

PILL = {
    "NOTICIA": "Último momento",
    "PREVIA": "Matchday",
    "POST_PARTIDO": "Final",
    "HISTORIA_DATO": "Historia",
    "AGENDA": "Agenda",
    "JORNADA": "Resultados",
    "LEGIONARIOS": "Legionarios",
}


class SlideBuilder:
    def __init__(self, templates_dir: Path, render_cfg: dict[str, Any]) -> None:
        self.dir = templates_dir
        self.cfg = render_cfg
        self.env = Environment(
            loader=FileSystemLoader(str(templates_dir)),
            autoescape=select_autoescape(["html"]),
            undefined=ChainableUndefined,  # tolera campos opcionales ausentes sin romper el render
        )
        self.env.filters["hl"] = highlight_last
        self.env.filters["hlkey"] = highlight_key
        fonts = templates_dir / "assets" / "fonts"
        self.fonts = {
            "oswald": self._font_uri(fonts / "Oswald-latin.woff2"),
            "inter": self._font_uri(fonts / "Inter-latin.woff2"),
        }

    @staticmethod
    def _font_uri(path: Path) -> str:
        if not path.exists():
            return ""
        return "data:font/woff2;base64," + base64.b64encode(path.read_bytes()).decode()

    def _theme(self, key: str) -> dict[str, Any]:
        themes = self.cfg.get("themes") or []
        if not themes or not key:
            return dict(self.cfg.get("colors", {}), pattern="stripes")
        import hashlib
        return dict(themes[int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(themes)])

    def _cta(self, key: str, pillar: str = "") -> str:
        ctas = self.cfg.get(f"ctas_{pillar.lower()}") or self.cfg.get("ctas") or []
        if not ctas:
            return ""
        import hashlib
        return str(ctas[int(hashlib.sha1((key + "cta").encode()).hexdigest(), 16) % len(ctas)].get("slide", ""))

    def _brand(self) -> dict[str, Any]:
        name = str(self.cfg.get("brand_name", "FÚTBOL AL DÍA"))
        parts = name.split(" ", 1)
        name_html = parts[0] + (f" <span>{parts[1]}</span>" if len(parts) > 1 else "")
        return {
            "name": name,
            "name_html": name_html,
            "monogram": "".join(w[0] for w in name.split()[:2]).upper(),
            "handle": self.cfg.get("brand_handle", ""),
            "colors": self.cfg.get("colors", {}),
        }

    def pages(self, pillar: str, piece: dict[str, Any], data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        """Lista de (template, contexto extra) en el orden del carrusel."""
        slides = piece.get("slides", [])
        if pillar == "POST_PARTIDO":
            from ..pillars.match_facts import SLIDES_ORDEN
            names = list(data.get("plan") or SLIDES_ORDEN)[: len(slides)]
            return [(f"post_partido/slide_{SLIDES_ORDEN.index(n) + 1}.html", {"slide": slides[i]})
                    for i, n in enumerate(names)]
        if pillar == "PREVIA":
            return [("previa/slide_1.html", {"slide": slides[0]})]
        if pillar == "HISTORIA_DATO" and data.get("formato") == "relato":
            return [("historia/relato.html", {"slide": s}) for s in slides]
        if pillar == "HISTORIA_DATO" and data.get("fixtures"):   # fixture: mismo diseño que la agenda de partidos
            items = list(data["fixtures"])
            fx_pages: list[tuple[str, dict[str, Any]]] = [("agenda/slide_1.html", {"slide": slides[0]})]
            for i in range(0, len(items), 4):
                fx_pages.append(("agenda/slide_list.html", {"slide": slides[0], "page_items": items[i : i + 4]}))
            return fx_pages[:20]
        if pillar == "HISTORIA_DATO" and data.get("alerta"):
            return [("historia/alerta.html", {"slide": slides[0]})]
        if pillar in ("NOTICIA", "HISTORIA_DATO"):
            folder = "noticia" if pillar == "NOTICIA" else "historia"
            return [(f"{folder}/slide.html", {"slide": s}) for s in slides]
        if pillar in ("AGENDA", "JORNADA"):
            folder = pillar.lower()
            items = list(data.get("fixtures", []))
            out: list[tuple[str, dict[str, Any]]] = [(f"{folder}/slide_1.html", {"slide": slides[0]})]
            for i in range(0, len(items), 4):
                out.append((f"{folder}/slide_list.html", {"slide": slides[0], "page_items": items[i : i + 4]}))
            return out[:20]  # IG: máximo 20 ítems por carrusel
        if pillar == "LEGIONARIOS":
            items = list(data.get("players", []))
            out = [("legionarios/slide_1.html", {"slide": slides[0]})]
            for i in range(0, len(items), 4):
                out.append(("legionarios/slide_list.html", {"slide": slides[0], "page_items": items[i : i + 4]}))
            return out[:20]
        raise ValueError(f"pilar sin plantilla: {pillar}")

    HERO_POS = ("50% 22%", "18% 22%", "82% 22%", "50% 55%")

    def _hero(self, data: dict[str, Any], idx: int, total: int) -> dict[str, Any]:
        """Parte alta de los slides interiores de una captura: la persona del dato (recorte de la nota con su pie, o
        foto libre/guardada de esa persona exacta), si no la foto general de la nota (sin nombrar a nadie) y si no
        la silueta "Ilustración conceptual" con los colores del club. Nunca queda vacío."""
        if data.get("origen") != "captura" or idx == 1 or total < 3:
            return {}
        cap = data.get("captura") or {}
        general = cap.get("general") or {}
        if idx == total:   # cierre: la foto de la nota si hay
            return {"kind": "general", "uri": general["uri"], "credit": general.get("credit", ""),
                    "pos": self.HERO_POS[0], "n": ""} if general.get("uri") else {}
        names = data.get("protagonistas") or []
        name = str(names[idx - 2]) if idx - 2 < len(names) else ""
        n = f"{idx - 1:02d}"
        crop = (cap.get("personas") or {}).get(slugify(name)) if name else None
        if crop and crop.get("uri"):
            return {"kind": "persona", "uri": crop["uri"], "credit": crop.get("credit", ""), "name": name, "n": n,
                    "pos": "50% 30%"}
        sp = (data.get("slide_photos") or {}).get(str(idx)) or {}
        if name and sp.get("uri"):
            return {"kind": "persona", "uri": sp["uri"], "credit": sp.get("credit", ""), "name": name, "n": n,
                    "pos": "50% 18%"}
        if general.get("uri"):
            return {"kind": "general", "uri": general["uri"], "credit": general.get("credit", ""), "n": n,
                    "pos": self.HERO_POS[(idx - 2) % len(self.HERO_POS)]}
        return {"kind": "silueta", "name": name, "n": n, "credit": ""}

    def build(self, pillar: str, piece: dict[str, Any], data: dict[str, Any], key: str = "") -> list[str]:
        pages = self.pages(pillar, piece, data)
        total = len(pages)
        brand = self._brand()
        theme = self._theme(key)
        brand["colors"] = {k: theme.get(k, v) for k, v in brand["colors"].items()} if brand["colors"] else theme
        cta = self._cta(key, pillar)
        html = []
        # una foto distinta por slide: la principal (persona o club) en la portada y los fondos en el resto.
        # Sin repetir: los slides que se quedan sin foto llevan la ilustración propia del tema (arte.html).
        photos = ([data["photo"]] if (data.get("photo") or {}).get("uri") else []) + list(data.get("backgrounds") or [])
        if data.get("fixtures"):
            photos = []   # el fixture no lleva fotos de fondo
        for idx, (tpl, extra) in enumerate(pages, 1):
            page_data = {**data, "photo": photos[idx - 1] if idx - 1 < len(photos) else {}}
            sp = (data.get("slide_photos") or {}).get(str(idx))
            if sp is not None:   # slide de un protagonista: su foto en el círculo, o ninguna cara (nunca otra)
                page_data["photo"] = {"credit": sp.get("credit", "")}
                page_data["portrait"] = sp if sp.get("uri") else {}
            if tpl == "historia/alerta.html":   # el crédito es el de la foto del protagonista (si hay)
                page_data["photo"] = {"credit": (data.get("alerta_hero") or {}).get("credit", "")}
                page_data["portrait"] = {}
            hero = self._hero(data, idx, total) if tpl == "historia/slide.html" else {}
            if hero:   # arriba va el protagonista (o la ilustración): sin círculo y con el crédito de esa imagen
                page_data["hero"] = hero
                page_data["portrait"] = {}
                page_data["photo"] = {"credit": hero.get("credit", "")}
            ctx = {
                "data": page_data,
                "piece": piece,
                "index": idx,
                "total": total,
                "pill": PILL.get(pillar, ""),
                "brand": brand,
                "pattern": theme.get("pattern", "stripes"),
                "cta": cta if idx == total else "",
                "hook": cover_hook(piece["slides"][0], pillar) if idx == 1 and piece.get("slides") else {},
                "fonts": self.fonts,
                "width": int(self.cfg.get("width", 1080)),
                "height": int(self.cfg.get("height", 1350)),
                **extra,
            }
            html.append(self.env.get_template(tpl).render(**ctx))
        return html


_SCORE_NW = re.compile(r"(\d{1,2}\s*[-–]\s*\d{1,2})")


def _nowrap_scores(escaped: str) -> str:
    """Los marcadores ('3-0') no se parten entre dos renglones del titular."""
    return _SCORE_NW.sub(lambda m: f'<span class="nw">{m.group(1)}</span>', escaped)


def highlight_key(text: object, key: object = "") -> Markup:
    """Pinta en color de acento la palabra clave del titular (si no está, la última palabra)."""
    words = str(text or "").split()
    k = str(key or "").lower()
    idx = next((i for i, w in enumerate(words) if w.strip(".,:;¡!¿?«»\"").lower() == k), -1) if k else -1
    if idx < 0:
        return highlight_last(text)
    out = [str(escape(w)) for w in words]
    out[idx] = f'<span class="hl">{out[idx]}</span>'
    return Markup(_nowrap_scores(" ".join(out)))


def highlight_last(text: object, words: int = 1) -> Markup:
    """Pinta en color de acento la(s) última(s) palabra(s) de un titular (estilo portada deportiva)."""
    parts = str(text or "").split()
    if len(parts) < 3:
        return Markup(_nowrap_scores(str(escape(" ".join(parts)))))
    head, tail = parts[:-words], parts[-words:]
    return Markup(_nowrap_scores(f"{escape(' '.join(head))} <span class=\"hl\">{escape(' '.join(tail))}</span>"))
