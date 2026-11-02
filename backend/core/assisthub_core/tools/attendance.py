"""get_attendance: provider interface over the reference query in the read-only
assisthub-attendance repo (api/attendance_api.py GET /v1/attendance ->
extractor/attendance/query.py:get_my_attendance_codes).

Two backends:
  LegacyAttendanceAPI -- HTTP GET to the existing assisthub-api /v1/attendance endpoint
                          (transition source). Base URL + bearer token come from the caller
                          (normally env); the HTTP call itself is injected so tests run with
                          fakes and never touch a socket.
  CoreAttendance       -- stub for the future migrated Core tables. Not implemented yet, so
                          it always reports 'not_migrated' -- get_attendance turns that into
                          status='unknown' with an explicit coverage gap, never 'empty'.

Both backends expose the same provider contract: fetch(week=None) -> (status, payload, error)
  status: 'ok' | 'network_error' | 'http_error' | 'not_migrated'
  payload: the raw /v1/attendance JSON body (only when status == 'ok')
  error: a short string (only when status in ('network_error', 'http_error'))
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from ..contracts import make_tool_response

# The reference query is a deterministic lookup meant to be refreshed continuously
# (zero model calls); data older than this can no longer be trusted as "current".
STALE_AFTER_S = 3600


class LegacyAttendanceAPI:
    """HTTP GET <base_url>/v1/attendance?week=N -- the transition source.

    ``http_get`` is injected: (url, headers, timeout_s) -> (status_code, body_bytes_or_str).
    It must raise on a network failure (DNS, refused connection, timeout, ...); a non-2xx
    HTTP status must come back as a normal return value, not an exception.
    """

    def __init__(self, base_url, token, http_get, timeout_s=10):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.http_get = http_get
        self.timeout_s = timeout_s

    def fetch(self, week=None):
        url = "%s/v1/attendance" % self.base_url
        if week is not None:
            url += "?week=%d" % week
        headers = {"Authorization": "Bearer %s" % self.token} if self.token else {}
        try:
            status_code, body = self.http_get(url, headers, self.timeout_s)
        except Exception as exc:  # noqa: BLE001 - any transport failure is 'network_error'
            return "network_error", None, str(exc) or type(exc).__name__
        if status_code != 200:
            return "http_error", None, "http_%s" % status_code
        try:
            return "ok", json.loads(body), None
        except (TypeError, ValueError) as exc:
            return "http_error", None, "bad_json:%s" % exc


class CoreAttendance:
    """Stub reading the future migrated Core attendance tables. Always 'not_migrated' until
    that migration lands -- callers must never read this as a healthy 'nothing to report'."""

    def fetch(self, week=None):
        return "not_migrated", None, None


def _course_summary(courses):
    keys = ("course_code", "state", "attendance_code", "my_class", "needs_group_mapping")
    summary = []
    for course in courses or []:
        entry = {k: course.get(k) for k in keys}
        detail = course.get("detail") or {}  # present when the code is verified
        entry["class_date"], entry["class_time"] = detail.get("class_date"), detail.get("class_time")
        summary.append(entry)
    return summary


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def get_attendance(provider, now=None, week=None):
    """Maps a provider's fetch() result onto the get_attendance NAMED_TOOLS envelope."""
    now = now or datetime.now(timezone.utc)
    as_of = now.isoformat()
    status, payload, error = provider.fetch(week)

    if status == "not_migrated":
        return make_tool_response("get_attendance", "unknown", as_of,
                                  coverage_gaps=["core attendance not migrated"])
    if status == "network_error":
        return make_tool_response("get_attendance", "unavailable", as_of, error=error or "network_error")
    if status == "http_error":
        return make_tool_response("get_attendance", "unavailable", as_of, error=error or "http_error")

    # status == 'ok'
    if not payload or payload.get("error") == "week_not_in_calendar":
        return make_tool_response("get_attendance", "unknown", as_of,
                                  coverage_gaps=["week not in teaching calendar"])

    generated_at = _parse_iso(payload.get("generated_at"))
    freshness_s = (now - generated_at).total_seconds() if generated_at else None
    courses = payload.get("courses") or []
    data = {"week": payload.get("week"), "courses": _course_summary(courses)}

    if freshness_s is not None and freshness_s > STALE_AFTER_S:
        return make_tool_response("get_attendance", "unknown", as_of, data=data, freshness_s=freshness_s,
                                  coverage_gaps=["attendance data stale"])
    if not courses:
        return make_tool_response("get_attendance", "empty", as_of, data=data, freshness_s=freshness_s)
    return make_tool_response("get_attendance", "ok", as_of, data=data, freshness_s=freshness_s)
