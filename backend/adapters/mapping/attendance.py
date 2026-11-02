"""attendance code record -> ingest envelope.

Field assumptions come from the params bound in the READ-ONLY reference
repo's ``extractor/attendance/pipeline.py`` (``write_codes()``) against
``db/migrations/012_attendance_codes.sql``'s ``attendance_codes`` table::

    INSERT INTO attendance_codes(
       teaching_period, course_code, week, activity_type, tutorial_group,
       tutorial_group_raw, class_date, class_time, attendance_code,
       confidence, status, source_kind, source_post_url, source_asset_url,
       source_asset_id, source_asset_sha256, source_modified_at,
       raw_extraction_json, validation_notes, previous_code)

``attendance_codes`` has
``UNIQUE (teaching_period, course_code, week, activity_type, tutorial_group)``
-- that is exactly the natural key of one attendance code, so
``source_event_id`` is those five fields colon-joined, matching the DB's own
notion of "the same record". ``source_asset_id`` is a Postgres-local foreign
key (into ``attendance_assets``) and is dropped; ``source_asset_sha256`` is
kept since it is a durable, source-independent identity for the asset the
code was read from. ``source_modified_at`` (when the Moodle post/asset was
last edited) becomes ``occurred_at``; it is null until the extractor can
determine it, in which case ``occurred_at`` stays null rather than being
backfilled from ``observed_at``.
"""
from assisthub_core import contracts


def map_attendance_code(row, observed_at, occurred_at=None):
    """row: {teaching_period, course_code, week, activity_type,
    tutorial_group, tutorial_group_raw, class_date, class_time,
    attendance_code, confidence, status, source_kind, source_post_url,
    source_asset_url, source_asset_sha256, source_modified_at}. Extra keys
    are ignored."""
    source_event_id = ":".join(str(row[k]) for k in (
        "teaching_period", "course_code", "week", "activity_type", "tutorial_group",
    ))
    payload = {
        "tutorial_group_raw": row.get("tutorial_group_raw"),
        "class_date": row.get("class_date"),
        "class_time": row.get("class_time"),
        "attendance_code": row.get("attendance_code"),
        "confidence": row.get("confidence"),
        "status": row.get("status"),
        "source_kind": row.get("source_kind"),
        "source_post_url": row.get("source_post_url"),
        "source_asset_url": row.get("source_asset_url"),
        "source_asset_sha256": row.get("source_asset_sha256"),
    }
    if occurred_at is None:
        occurred_at = row.get("source_modified_at")  # null when unknown; never substitute observed_at
    return contracts.make_envelope(
        "attendance", source_event_id, "attendance_code", payload, observed_at,
        occurred_at=occurred_at,
    )
