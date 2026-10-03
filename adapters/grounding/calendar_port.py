"""Read-only GC snapshot port. No database, real calendar, or week arithmetic."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date as Date, datetime
from typing import Protocol, runtime_checkable

from adapters.moodle_gateway.contract import validate_teaching_calendar

from .time_tools import _parse_date


@runtime_checkable
class TeachingCalendarPort(Protocol):
    """Structural read-only view of GC's six-field TeachingCalendar snapshot."""

    @property
    def period(self) -> str: ...
    @property
    def timezone(self) -> str: ...
    @property
    def revision(self) -> str: ...
    @property
    def weeks(self) -> Sequence[Mapping]: ...
    @property
    def explicit_breaks(self) -> Sequence[Mapping]: ...
    @property
    def evidence_refs(self) -> Sequence: ...


@dataclass(frozen=True)
class FakeTeachingCalendar:
    """Caller-supplied synthetic snapshot for tests; contains no default data."""

    period: str
    timezone: str
    revision: str
    weeks: Sequence[Mapping]
    explicit_breaks: Sequence[Mapping]
    evidence_refs: Sequence


def _field(calendar: TeachingCalendarPort | Mapping, name: str):
    try:
        return calendar[name] if isinstance(calendar, Mapping) else getattr(calendar, name)
    except (KeyError, AttributeError) as exc:
        raise ValueError("TeachingCalendar missing " + name) from exc


def week_for(date: Date | str, calendar: TeachingCalendarPort | Mapping) -> dict:
    """Validate G0's snapshot, then look up an inclusive explicit interval."""
    if isinstance(date, datetime):
        raise ValueError("week_for requires a date, not a datetime")
    day = date if isinstance(date, Date) else _parse_date(date)
    payload = dict(calendar) if isinstance(calendar, Mapping) else {
        name: _field(calendar, name) for name in (
        "period", "timezone", "revision", "weeks", "explicit_breaks", "evidence_refs")}
    fields = validate_teaching_calendar(payload)
    result = {"week": None, "reason": "unknown", "calendar_revision": fields["revision"]}
    for entry in fields["weeks"] + fields["explicit_breaks"]:
        start, end = _parse_date(entry["start_date"]), _parse_date(entry["end_date"])
        if start <= day <= end:
            week = entry.get("week")
            return {**result, "week": week, "reason": "teaching" if week is not None else "break"}
    return result
