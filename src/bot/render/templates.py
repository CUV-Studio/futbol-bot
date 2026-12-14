"""Plantillas Jinja2 por pilar: arma el HTML de cada slide (sin navegador, testeable)."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

from jinja2 import ChainableUndefined, Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from ..ai.hooks import cover_hook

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
        for idx, (tpl, extra) in enumerate(pages, 1):
            page_data = {**data, "photo": photos[idx - 1] if idx - 1 < len(photos) else {}}
            sp = (data.get("slide_photos") or {}).get(str(idx))
            if sp is not None:   # slide de un protagonista: su foto en el círculo, o ninguna cara (nunca otra)
                page_data["photo"] = {"credit": sp.get("credit", "")}
                page_data["portrait"] = sp if sp.get("uri") else {}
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


def highlight_last(text: object, words: int = 1) -> Markup:
    """Pinta en color de acento la(s) última(s) palabra(s) de un titular (estilo portada deportiva)."""
    parts = str(text or "").split()
    if len(parts) < 3:
        return Markup(_nowrap_scores(str(escape(" ".join(parts)))))
    head, tail = parts[:-words], parts[-words:]
    return Markup(_nowrap_scores(f"{escape(' '.join(head))} <span class=\"hl\">{escape(' '.join(tail))}</span>"))
