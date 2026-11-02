"""Moodle assignments as the collector stored them, with the course each belongs to.

Read-only: one SELECT over the collector's ``assignments`` and ``courses`` tables. The
caller opens the connection READ ONLY. ``instructions`` is returned as stored; the
collector does not fill it yet, so it is usually null.
"""
import re

COURSE_CODE = re.compile(r"^([A-Z]{3}\d{4})\b")

SQL = """
SELECT a.external_assignment_id, c.external_course_id, c.name AS course_name, a.title,
       a.due_at, a.raw_json->>'dueText' AS due_text, a.submission_status, a.instructions,
       a.raw_json->>'url' AS url, a.updated_at
  FROM assignments a JOIN courses c ON c.id = a.course_id
 ORDER BY a.due_at NULLS LAST, a.external_assignment_id
"""


def course_code(name):
    match = COURSE_CODE.match((name or "").strip())
    return match.group(1) if match else None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def read_moodle_assignments(conn):
    rows = conn.execute(SQL).fetchall()
    items = [{"assignment_id": str(r["external_assignment_id"]),
              "course_external_id": str(r["external_course_id"]),
              "course_code": course_code(r["course_name"]),
              "course_name": r["course_name"],
              "title": r["title"],
              "due_at": _iso(r["due_at"]),
              "due_text": r["due_text"],
              "submission_status": r["submission_status"],
              "description": r["instructions"],
              "url": r["url"],
              "updated_at": _iso(r["updated_at"])} for r in rows]
    latest = max((i["updated_at"] for i in items if i["updated_at"]), default=None)
    return {"assignments": items, "updated_at": latest}
