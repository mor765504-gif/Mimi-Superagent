"""Read-only GC snapshot port. No database, real calendar, or week arithmetic."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date as Date, datetime
from typing import Protocol, runtime_checkable

from .time_tools import _parse_date, _zone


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


def _array(value, name: str):
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError(name + " must be an array")
    return value


def _ranges(values: Sequence[Mapping], *, teaching: bool) -> list[tuple]:
    ranges = []
    for entry in values:
        if not isinstance(entry, Mapping) or not {"start", "end"} <= entry.keys():
            raise ValueError("calendar intervals require start/end ISO dates")
        start, end = _parse_date(entry["start"]), _parse_date(entry["end"])
        if start > end:
            raise ValueError("calendar interval end precedes start")
        week = entry.get("week") if teaching else None
        if teaching and (type(week) is not int or week < 1):
            raise ValueError("teaching interval week must be a positive integer")
        ranges.append((start, end, week))
    return ranges


def week_for(date: Date | str, calendar: TeachingCalendarPort | Mapping) -> dict:
    """Look up an inclusive explicit interval and return GC's unchanged revision."""
    if isinstance(date, datetime):
        raise ValueError("week_for requires a date, not a datetime")
    day = date if isinstance(date, Date) else _parse_date(date)
    fields = {name: _field(calendar, name) for name in (
        "period", "timezone", "revision", "weeks", "explicit_breaks", "evidence_refs")}
    for name in ("period", "timezone", "revision"):
        if not isinstance(fields[name], str) or not fields[name].strip():
            raise ValueError("TeachingCalendar " + name + " must be nonblank text")
    if _zone(fields["timezone"]) is None:
        raise ValueError("TeachingCalendar timezone must be an explicit IANA name")
    _array(fields["evidence_refs"], "evidence_refs")
    weeks = _ranges(_array(fields["weeks"], "weeks"), teaching=True)
    breaks = _ranges(_array(fields["explicit_breaks"], "explicit_breaks"), teaching=False)
    # Conflicts are invalid input, never resolved by order or inferred precedence.
    combined = sorted(weeks + breaks, key=lambda interval: (interval[0], interval[1]))
    for previous, current in zip(combined, combined[1:]):
        if current[0] <= previous[1]:
            raise ValueError("TeachingCalendar contains overlapping intervals")
    result = {"week": None, "reason": "unknown", "calendar_revision": fields["revision"]}
    for start, end, week in combined:
        if start <= day <= end:
            return {**result, "week": week, "reason": "teaching" if week is not None else "break"}
    return result
