"""Stdlib time grounding; no inferred timezone, transport, or registration."""

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from adapters.capability_contracts import CapabilityResult

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
    r"(?:Z|[+-]\d{2}:\d{2}(?::\d{2})?)?"
)
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _result(data: dict, *, gap: str | None = None) -> CapabilityResult:
    return CapabilityResult("unknown" if gap else "ok", data, (),
                            (gap,) if gap else (), (), None)


def _zone(tz: str | None) -> ZoneInfo | None:
    # localtime/posixrules are host configuration files, not explicit IANA names.
    if not isinstance(tz, str) or not tz.strip() or tz in ("localtime", "posixrules"):
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _timezone_gap(tz: str | None, parameter: str) -> CapabilityResult:
    return _result({"reason": "needs_clarification", "parameter": parameter,
                    "timezone": tz}, gap="timezone_unspecified")


def _parse_date(value: str) -> date:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError("date must be YYYY-MM-DD, without time or timezone")
    return date.fromisoformat(value)


def _offset(value: timedelta) -> str:
    seconds = int(value.total_seconds())
    sign = "+" if seconds >= 0 else "-"
    hours, remainder = divmod(abs(seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{sign}{hours:02d}:{minutes:02d}" + (f":{seconds:02d}" if seconds else "")


def _instant(value: datetime, tz: str) -> dict:
    return {"iso": value.isoformat(), "date": value.date().isoformat(), "timezone": tz,
            "utc_offset": _offset(value.utcoffset()),
            "is_dst": value.dst() != timedelta(0), "fold": value.fold}


def _day_change(source: date, target: date) -> dict:
    delta = (target - source).days
    return {"day_delta": delta, "crosses_day": delta != 0}


def _date_value(value: date, tz: str | None = None) -> dict:
    # A date is not an instant. Offset and DST cannot be assigned to it.
    return {"iso": value.isoformat(), "timezone": tz, "utc_offset": None, "is_dst": None}


def _system_clock() -> datetime:
    return datetime.now(timezone.utc)


def now(tz: str | None, *, clock: Callable[[], datetime] | None = None) -> CapabilityResult:
    """Read an aware clock once and render it in the explicitly supplied IANA zone."""
    zone = _zone(tz)
    if zone is None:
        return _timezone_gap(tz, "tz")
    current = (clock if clock is not None else _system_clock)()
    if not isinstance(current, datetime) or current.utcoffset() is None:
        raise ValueError("clock must return a timezone-aware datetime")
    local = current.astimezone(zone)
    return _result({"kind": "datetime", **_instant(local, tz),
                    **_day_change(current.astimezone(timezone.utc).date(), local.date())})


def weekday(date_str: str) -> CapabilityResult:
    """Return the ISO weekday (Monday=1) of a calendar date, without inventing a time."""
    value = _parse_date(date_str)
    return _result({"kind": "date", **_date_value(value), "weekday": value.isoweekday(),
                    "weekday_name": _WEEKDAYS[value.weekday()],
                    "day_delta": 0, "crosses_day": False})


def _local_candidates(wall: datetime, zone: ZoneInfo) -> list[datetime]:
    """Round-trip through UTC to detect gaps and deduplicate ordinary folds."""
    by_utc = {}
    for fold in (0, 1):
        candidate = wall.replace(tzinfo=zone, fold=fold)
        utc = candidate.astimezone(timezone.utc)
        recovered = utc.astimezone(zone)
        if recovered.replace(tzinfo=None) == wall:
            by_utc.setdefault(utc, recovered)
    return [by_utc[key] for key in sorted(by_utc)]


def _conversion(source: datetime, target_zone: ZoneInfo, from_tz: str, to_tz: str) -> dict:
    target = source.astimezone(target_zone)
    return {"kind": "datetime", "source": _instant(source, from_tz),
            "target": _instant(target, to_tz), **_day_change(source.date(), target.date())}


def convert(datetime_str: str, from_tz: str | None, to_tz: str | None) -> CapabilityResult:
    """Convert an ISO wall time; return both fold candidates or an explicit gap."""
    source_zone, target_zone = _zone(from_tz), _zone(to_tz)
    if source_zone is None:
        return _timezone_gap(from_tz, "from_tz")
    if target_zone is None:
        return _timezone_gap(to_tz, "to_tz")
    if isinstance(datetime_str, str) and _DATE.fullmatch(datetime_str):
        value = _parse_date(datetime_str)
        return _result({"kind": "date", "source": _date_value(value, from_tz),
                        "target": _date_value(value, to_tz), "day_delta": 0, "crosses_day": False})
    if not isinstance(datetime_str, str) or not _DATETIME.fullmatch(datetime_str):
        raise ValueError("datetime must be ISO YYYY-MM-DDTHH:MM[:SS[.ffffff]][offset], or a date")
    parsed = datetime.fromisoformat(datetime_str.replace("Z", "+00:00"))
    candidates = _local_candidates(parsed.replace(tzinfo=None), source_zone)
    if not candidates:
        return _result({"reason": "nonexistent", "input": datetime_str,
                        "from_tz": from_tz, "to_tz": to_tz, "candidates": []},
                       gap="nonexistent_local_time")
    if parsed.utcoffset() is not None:
        candidates = [c for c in candidates if c.utcoffset() == parsed.utcoffset()]
        if not candidates:
            raise ValueError("input UTC offset does not match from_tz at this local time")
    if len(candidates) == 2:
        return _result({"reason": "ambiguous", "input": datetime_str,
                        "from_tz": from_tz, "to_tz": to_tz,
                        "candidates": [_conversion(c, target_zone, from_tz, to_tz) for c in candidates]},
                       gap="ambiguous_local_time")
    return _result(_conversion(candidates[0], target_zone, from_tz, to_tz))


# Capability descriptions only; I0 owns native discovery/MCP registration.
TOOL_SCHEMAS = [
    {"name": "now", "description": "Read the current time in an explicit IANA timezone, with UTC offset, DST and UTC date change.",
     "inputSchema": {"type": "object", "properties": {"tz": {"type": "string", "minLength": 1,
                       "description": "Explicit IANA timezone name."}},
                     "required": ["tz"], "additionalProperties": False}},
    {"name": "weekday", "description": "Calculate the ISO weekday of a calendar date while preserving date-only semantics.",
     "inputSchema": {"type": "object", "properties": {"date_str": {"type": "string", "format": "date"}},
                     "required": ["date_str"], "additionalProperties": False}},
    {"name": "convert", "description": "Convert ISO dates or local datetimes between explicit IANA zones, including offsets, DST and date changes; report repeated or nonexistent local times.",
     "inputSchema": {"type": "object", "properties": {
         "datetime_str": {"type": "string", "description": "ISO date or datetime; an explicit offset may select a repeated time."},
         "from_tz": {"type": "string", "minLength": 1}, "to_tz": {"type": "string", "minLength": 1}},
                     "required": ["datetime_str", "from_tz", "to_tz"], "additionalProperties": False}},
]
