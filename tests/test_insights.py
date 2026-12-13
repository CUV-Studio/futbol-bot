from __future__ import annotations

from typing import Any

from bot.clock import iso
from bot.context import Context
from bot.insights import format_report, sample_report, weekly_report
from bot.publish.errors import MetaError


class FakeGraph:
    def __init__(self, scopes: list[str], ig_ok: bool = True) -> None:
        self.scopes = scopes
        self.ig_ok = ig_ok
        self.calls: list[str] = []

    def get(self, path: str, params: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        self.calls.append(path)
        p = params or {}
        if path == "debug_token":
            return {"data": {"scopes": self.scopes}}
        if path == "17841":
            return {"followers_count": 1200}
        if path == "555":
            return {"followers_count": 800, "fan_count": 790}
        if path.endswith("/insights") and p.get("metric", "").startswith("reach"):
            if not self.ig_ok:
                raise MetaError(403, {"error": {"code": 10, "message": "permission"}}, "ig.insights")
            n = int(path.split("/")[0][-1])
            return {"data": [{"name": "reach", "values": [{"value": 1000 * n}]},
                             {"name": "shares", "total_value": {"value": 10 * n * n}},
                             {"name": "saved", "values": [{"value": 5}]}]}
        if path.endswith("/insights"):
            raise MetaError(400, {"error": {"code": 100, "message": "invalid metric"}}, "fb.insights")
        if path.startswith("fb"):
            return {"shares": {"count": 2}, "reactions": {"summary": {"total_count": 9}}}
        raise AssertionError(path)


def _publish(ctx: Context, n: int) -> None:
    for i in range(1, n + 1):
        ctx.store.append_published({"dedupe_key": f"k{i}", "pillar": "NOTICIA" if i % 2 else "HISTORIA_DATO",
                                    "published_at": iso(ctx.now), "ig_media_id": f"m{i}",
                                    "fb_post_id": f"fb{i}", "title": f"Pieza {i}"})


def test_report_with_permissions(ctx: Context) -> None:
    _publish(ctx, 7)
    ctx.state.weekly_followers = {"ig": 1000, "fb": 800}
    g = FakeGraph(["instagram_basic", "instagram_manage_insights", "pages_read_engagement", "read_insights"])
    text = weekly_report(ctx, graph=g)
    assert "IG 1.200 (+200 en la semana)" in text
    assert "FB 800 (+0 en la semana)" in text
    assert "Mejores 3" in text and "Peores 3" in text
    top = text.split("Mejores 3")[1].split("Peores 3")[0]
    assert "1. Pieza 7" in top
    assert "Falta permiso" not in text
    assert "Para esta semana" in text
    assert ctx.state.weekly_followers["ig"] == 1200
    # la métrica de alcance FB que falla no se reintenta en cada post
    assert sum(1 for c in g.calls if c.startswith("fb") and c.endswith("/insights")) == 2


def test_report_missing_insights_permission(ctx: Context) -> None:
    _publish(ctx, 3)
    g = FakeGraph(["instagram_basic", "pages_read_engagement"], ig_ok=False)
    text = weekly_report(ctx, graph=g)
    assert "instagram_manage_insights" in text and "meta-setup" in text
    # tras el primer error de permisos no se insiste con IG
    assert sum(1 for c in g.calls if c.startswith("m")) == 1


def test_report_without_posts(ctx: Context) -> None:
    text = weekly_report(ctx, graph=FakeGraph(["instagram_basic", "instagram_manage_insights", "read_insights"]))
    assert "Publicaciones: 0" in text and "no hubo publicaciones" in text


def test_sample_fits_telegram(ctx: Context) -> None:
    text = sample_report(ctx.now)
    assert len(text) < 4000 and "Mejores 3" in text
    assert format_report  # import usado
