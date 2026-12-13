"""Contexto compartido de una ejecución (inyección de dependencias simple)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .clock import Clock
from .config import Settings
from .notify.telegram import Notifier
from .state.models import State
from .state.store import StateStore

if TYPE_CHECKING:
    from .ai.client import Classifier, Writer
    from .media.base import MediaHost
    from .media.photos import Visuals
    from .publish.facebook import FacebookPublisher
    from .publish.instagram import InstagramPublisher
    from .render.renderer import Renderer
    from .sources.provider import SportsProvider
    from .sources.rss import RSSReader


@dataclass
class Context:
    settings: Settings
    clock: Clock
    store: StateStore
    state: State
    notifier: Notifier
    run_started: datetime
    api: SportsProvider | None = None
    rss: RSSReader | None = None
    writer: Writer | None = None
    classifier: Classifier | None = None
    renderer: Renderer | None = None
    visuals: Visuals | None = None
    media: MediaHost | None = None
    ig: InstagramPublisher | None = None
    fb: FacebookPublisher | None = None
    artifacts_dir: Any = None
    needs_browser: bool = False
    publish_blocked: bool = False
    published_this_run: int = 0
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def now(self) -> datetime:
        return self.clock.now()

    @property
    def today_py(self) -> str:
        return self.clock.today_local().isoformat()

    def discard(self, key: str, reason: str) -> None:
        self.state.daily.discarded.append({"key": key, "reason": reason[:200]})
        self.state.daily.discarded = self.state.daily.discarded[-100:]

    def ai_budget_ok(self) -> bool:
        budget = float(self.settings.get("ai", "daily_budget_usd", 1.0))
        return self.state.daily.anthropic_cost_usd < budget

    def api_budget_ok(self, high: bool = False, paraguayo: bool = False) -> bool:
        """Reparto de las consultas diarias de API-Football (plan Free: 100/día).

        paraguayo: hasta la reserva mínima · high: mientras queden min_remaining_high · normal: min_remaining_for_all.
        """
        rem = self.state.daily.apifootball_remaining
        if rem is None:
            return True
        cfg = self.settings.section("apifootball")
        if paraguayo:
            return rem >= int(cfg.get("reserve", 3))
        if high:
            return rem >= int(cfg.get("min_remaining_high", 15))
        return rem >= int(cfg.get("min_remaining_for_all", 40))
