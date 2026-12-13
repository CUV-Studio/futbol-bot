"""Reloj inyectable. Todo se guarda en UTC; America/Asuncion solo para reglas editoriales y textos."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

PY_TZ = ZoneInfo("America/Asuncion")


class Clock:
    def __init__(self, tz: str = "America/Asuncion") -> None:
        self.tz = ZoneInfo(tz)

    def now(self) -> datetime:
        return datetime.now(UTC)

    def now_local(self) -> datetime:
        return self.now().astimezone(self.tz)

    def today_local(self) -> date:
        return self.now_local().date()

    def local_at(self, day: date, hhmm: str) -> datetime:
        """Instante UTC correspondiente a `hhmm` hora local del día `day`."""
        h, m = (int(x) for x in hhmm.split(":"))
        return datetime.combine(day, time(h, m), tzinfo=self.tz).astimezone(UTC)

    def to_local(self, dt: datetime) -> datetime:
        return dt.astimezone(self.tz)


class FixedClock(Clock):
    """Reloj para tests: se puede fijar y avanzar."""

    def __init__(self, at: datetime, tz: str = "America/Asuncion") -> None:
        super().__init__(tz)
        if at.tzinfo is None:
            raise ValueError("FixedClock necesita un datetime con zona horaria")
        self._now = at.astimezone(UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)

    def set(self, at: datetime) -> None:
        self._now = at.astimezone(UTC)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    v = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def fmt_hour_py(dt: datetime, tz: ZoneInfo = PY_TZ) -> str:
    return dt.astimezone(tz).strftime("%H:%M") + " hs PY"
