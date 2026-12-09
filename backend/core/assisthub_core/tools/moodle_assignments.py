"""get_moodle_assignments: Moodle assignments with their course, due time and submission
state, read through the legacy API (``GET /v1/moodle/assignments``) from the collector's
database. Read-only; nothing here submits or changes anything on Moodle.
"""
from __future__ import annotations

import json
from urllib.parse import urljoin

from ..contracts import make_tool_response

NOT_SUBMITTED = ("no submissions", "nothing has been submitted", "no attempt")
SUBMITTED = ("submitted for grading", "submitted for marking")


def submitted(status):
    text = (status or "").lower()
    if text.startswith("draft"):
        return "draft"
    if any(s in text for s in NOT_SUBMITTED):
        return "no"
    if any(s in text for s in SUBMITTED):
        return "yes"
    return "unknown"


def _matches(item, ids, course):
    if ids and item["assignment_id"] not in ids:
        return False
    if course:
        haystack = " ".join(str(item.get(k) or "") for k in ("course_code", "course_name", "course_external_id"))
        return course.lower() in haystack.lower()
    return True


def get_moodle_assignments(args, base_url, token, http_get, now):
    args = args or {}
    as_of = now.isoformat()
    if not base_url:
        return make_tool_response("get_moodle_assignments", "unavailable", as_of, error="not_configured")
    url = urljoin(base_url.rstrip("/") + "/", "v1/moodle/assignments")
    try:
        status, raw = http_get(url, {"Authorization": "Bearer " + token}, 15.0)
    except ConnectionError:
        return make_tool_response("get_moodle_assignments", "unavailable", as_of, error="network_error")
    if status != 200:
        return make_tool_response("get_moodle_assignments", "unavailable", as_of, error="http_%d" % status)
    body = json.loads(raw or b"{}")
    ids = {str(i).strip() for i in (args.get("assignment_ids") or []) if str(i).strip()}
    course = (args.get("course") or "").strip()
    items = [dict(item, submitted=submitted(item.get("submission_status")))
             for item in body.get("assignments") or [] if _matches(item, ids, course)]
    gaps = []
    if any(not i.get("description") for i in items):
        gaps.append("description/rubric not captured by the Moodle collector yet")
    missing = sorted(ids - {i["assignment_id"] for i in items})
    if missing:
        gaps.append("not found: %s" % ", ".join(missing))
    return make_tool_response("get_moodle_assignments", "ok" if items else ("unknown" if missing else "empty"), as_of,
                              data={"assignments": items, "collector_updated_at": body.get("updated_at")},
                              coverage_gaps=gaps)
