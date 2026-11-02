"""Pure mapping: one legacy ops probe row -> one contracts health observation.

A row has the shape of one record from ``ops/assisthub_ops/store.py``'s
``PgStore.health_view()`` (the ``ops_health`` view: ``component_id``,
``display_name``, ``kind``, ``desired_state``, ``desired_reason``,
``health``, ``reason_code``, ``summary``, ``user_action``, ``since``,
``observed_at``, ``valid_until``, ``open_incident_id``, ``incident_severity``,
``incident_opened_at``) -- but this module only reads ``component_id``,
``health``, ``reason_code``, ``summary``, ``observed_at`` and ignores every
other key, so any dict-like row with at least those keys works (that is what
the tests pass).

Component -> source: only the four adapter-backed components carry a
``contracts.SOURCES`` name; every other legacy component (host, secretary-api,
shadow workers, ra-monitor, ...) is an infra component with ``source`` None.
"""
from datetime import datetime, timezone

from assisthub_core import contracts

COMPONENT_SOURCE_MAP = {
    "whatsapp-collector": "whatsapp",
    "moodle-full-sync": "moodle",
    "attendance-watcher": "attendance",
    "attendance-extractor": "attendance",
}


def source_for_component(component_id):
    return COMPONENT_SOURCE_MAP.get(component_id)


def _coerce_observed_at(value):
    """Naive datetimes are assumed UTC (ops_health's columns are timestamptz,
    but a plain sqlite/dict fixture may hand back naive values); aware
    datetimes and ISO strings are converted to UTC. Anything unparseable, or
    missing entirely, is None -- callers skip and count those rows."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def map_row(row):
    """Returns a validated contracts health observation, or None if the row
    has no usable ``observed_at`` (skip, do not report a fabricated time)."""
    observed_at = _coerce_observed_at(row.get("observed_at"))
    if observed_at is None:
        return None
    component_id = row.get("component_id")
    health = row.get("health")
    if health not in contracts.HEALTH_VALUES:
        health = "unknown"
    obs = {
        "component_id": component_id,
        "source": source_for_component(component_id),
        "health": health,
        "reason_code": row.get("reason_code"),
        "summary": row.get("summary"),
        "observed_at": observed_at,
    }
    return contracts.validate_health_observation(obs)


def map_rows(rows):
    """Maps every row; returns ``(observations, skipped_missing_observed_at)``."""
    observations = []
    skipped = 0
    for row in rows:
        obs = map_row(row)
        if obs is None:
            skipped += 1
        else:
            observations.append(obs)
    return observations, skipped
