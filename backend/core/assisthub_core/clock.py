"""Controllable business clock abstraction for deterministic scheduling and endurance testing (L01).

Production callers use ``SystemClock`` (real UTC wall clock + IANA ``ZoneInfo``).
Endurance and fault-injection harnesses inject ``VirtualClock`` without ever
mutating the host OS wall clock, external OAuth provider clocks, or production ledgers.
Real ``time.monotonic()`` remains separate on all clocks for duration, timeout,
and resource-sampling telemetry.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Protocol, runtime_checkable
from zoneinfo import ZoneInfo


@runtime_checkable
class BusinessClock(Protocol):
    """Protocol for injectable business wall clocks."""

    def now(self) -> datetime:
        """Return current timezone-aware UTC datetime."""
        ...

    def timestamp(self) -> float:
        """Return current UTC POSIX timestamp in seconds."""
        ...

    def local_now(self) -> datetime:
        """Return current timezone-aware datetime in ``timezone_name()``."""
        ...

    def timezone_name(self) -> str:
        """Return active IANA timezone name."""
        ...


def _require_aware_utc(value: datetime | float | int) -> datetime:
    """Coerce an aware datetime or numeric POSIX timestamp to UTC."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('timezone-aware datetime required')
        return value.astimezone(timezone.utc)
    raise TypeError(f'expected aware datetime or numeric timestamp, got {type(value).__name__}')


class SystemClock:
    """Production default business clock backed by real UTC wall time and ZoneInfo."""

    def __init__(self, tz_name: str = 'UTC') -> None:
        self._tz_name = str(tz_name)
        self._tz = ZoneInfo(self._tz_name)

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def timestamp(self) -> float:
        return self.now().timestamp()

    def local_now(self) -> datetime:
        return self.now().astimezone(self._tz)

    def timezone_name(self) -> str:
        return self._tz_name

    def monotonic(self) -> float:
        """Return real monotonic time for duration and timeout measurements."""
        return time.monotonic()

    def __call__(self) -> datetime:
        return self.now()


class VirtualClock:
    """Deterministic, thread-safe controllable business clock (never mutates OS time)."""

    def __init__(
        self,
        initial: datetime | float | int | None = None,
        tz_name: str = 'UTC',
    ) -> None:
        self._lock = threading.RLock()
        if initial is None:
            self._initial = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        else:
            self._initial = _require_aware_utc(initial)
        self._now = self._initial
        self._tz_name = str(tz_name)
        self._tz = ZoneInfo(self._tz_name)
        self._wall_jumps: list[dict[str, float | str]] = []

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def timestamp(self) -> float:
        with self._lock:
            return self._now.timestamp()

    def local_now(self) -> datetime:
        with self._lock:
            return self._now.astimezone(self._tz)

    def timezone_name(self) -> str:
        with self._lock:
            return self._tz_name

    def monotonic(self) -> float:
        """Return real OS monotonic time, intentionally decoupled from virtual jumps."""
        return time.monotonic()

    def virtual_elapsed(self) -> float:
        """Return virtual seconds elapsed since initial timestamp (may be negative after rollback)."""
        with self._lock:
            return (self._now - self._initial).total_seconds()

    def wall_jumps(self) -> tuple[dict[str, float | str], ...]:
        """Return recorded wall-clock jump telemetry for auditability."""
        with self._lock:
            return tuple(dict(entry) for entry in self._wall_jumps)

    def advance(self, seconds: float | int | timedelta) -> datetime:
        """Advance virtual UTC time monotonically forward by ``seconds`` (>= 0)."""
        delta_seconds = seconds.total_seconds() if isinstance(seconds, timedelta) else float(seconds)
        if delta_seconds < 0:
            raise ValueError('advance requires non-negative delta; use jump_wall for rollback')
        with self._lock:
            self._now = self._now + timedelta(seconds=delta_seconds)
            return self._now

    def advance_to(self, dt: datetime | float | int) -> datetime:
        """Advance virtual UTC time forward to exact instant ``dt``."""
        target = _require_aware_utc(dt)
        with self._lock:
            if target < self._now:
                raise ValueError('advance_to cannot move backward; use jump_wall for rollback')
            self._now = target
            return self._now

    def jump_wall(self, delta: float | int | timedelta) -> datetime:
        """Apply a signed wall-clock jump (forward or rollback) without affecting OS or monotonic clocks."""
        delta_seconds = delta.total_seconds() if isinstance(delta, timedelta) else float(delta)
        with self._lock:
            before = self._now
            self._now = before + timedelta(seconds=delta_seconds)
            self._wall_jumps.append({
                'before': before.isoformat(),
                'after': self._now.isoformat(),
                'delta_seconds': delta_seconds,
            })
            return self._now

    def set_timezone(self, tz_name: str) -> str:
        """Switch active local IANA timezone without altering UTC instant."""
        clean = str(tz_name)
        tz = ZoneInfo(clean)
        with self._lock:
            self._tz_name = clean
            self._tz = tz
            return self._tz_name

    def __call__(self) -> datetime:
        return self.now()


def coerce_business_clock(clock: BusinessClock | None = None) -> BusinessClock:
    """Return ``clock`` if provided or a production ``SystemClock``."""
    if clock is None:
        return SystemClock()
    if not isinstance(clock, BusinessClock):
        raise TypeError('clock must implement BusinessClock protocol')
    return clock


__all__ = [
    'BusinessClock',
    'SystemClock',
    'VirtualClock',
    'coerce_business_clock',
]
