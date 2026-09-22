"""moodle assignment item -> ingest envelope.

Field assumptions come from the ``item`` objects built by the Moodle
collector's ``scrape()`` (see the READ-ONLY reference repo,
``moodle/collector.mjs``) right before ``saveSnapshot()``'s INSERT::

    INSERT INTO assignments(
       source_id, course_id, external_assignment_id, title, due_at,
       submission_status, content_hash, raw_json)

``source_id``/``course_id`` are again collector-local Postgres foreign keys.
``item.externalId`` is parsed from the Moodle course-module URL
(``/mod/assign/view.php?id=<externalId>``), which is unique per Moodle site,
so it is used directly as ``source_event_id`` -- no course prefix needed.
``item.dueAt`` is already an ISO-8601 string (or null when Moodle's "Due
date" text could not be parsed) by the time it reaches this function; it
becomes ``occurred_at`` because it is the domain-meaningful event time, while
``observed_at`` is when the collector scraped the page.
"""
from assisthub_core import contracts


def map_moodle_assignment(item, observed_at, occurred_at=None):
    """item: {externalId, courseExternalId, title, url, dueAt, dueText,
    submissionStatus}. Extra keys are ignored."""
    source_event_id = str(item["externalId"])
    payload = {
        "course_external_id": item.get("courseExternalId"),
        "title": item.get("title"),
        "url": item.get("url"),
        "due_text": item.get("dueText"),
        "submission_status": item.get("submissionStatus"),
    }
    if occurred_at is None:
        occurred_at = item.get("dueAt")  # null when unparsed; never substitute observed_at
    return contracts.make_envelope(
        "moodle", source_event_id, "assignment", payload, observed_at, occurred_at=occurred_at
    )
