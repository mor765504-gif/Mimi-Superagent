"""get_source_health: map ops probe observations to a green/yellow/grey/red colour per
AssistHub source.

Reuses the shape of ops/assisthub_ops (checks.py's Health vocabulary, store.py's
``ops_health`` view / ``ops_health_current`` rows) without importing that package directly
-- ``reader`` is injected: () -> iterable of dict rows with at least component_id, health,
reason_code, summary, observed_at. In production that reader is wired to a snapshot of
store.PgStore(conn).health_view() (or ops_health_current); this module never opens a
connection itself.

Colour rule:
  healthy        -> green (downgraded to yellow if the observation itself is stale --
                     a stale probe must never render as green)
  degraded       -> yellow
  failed         -> red   (a confirmed failure is known, not uncertain)
  unknown        -> yellow (missing/expired observation per assisthub_ops.checks -- never green)
  not_applicable -> grey  (component intentionally in maintenance/disabled)
  no observation at all for a known source -> grey, with a coverage gap
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..contracts import make_tool_response

_COLOR_FROM_OPS_HEALTH = {
    "healthy": "green", "degraded": "yellow", "failed": "red",
    "unknown": "yellow", "not_applicable": "grey",
}
_SEVERITY = {"green": 0, "yellow": 1, "grey": 2, "red": 3}

# ops probe runs every minute; assisthub_ops.checks.VALID_SECONDS = 180 (three missed runs).
STALE_AFTER_S = 180

# ops component_id -> AssistHub contract source name (contracts.SOURCES). Components with no
# source mapping (secretary-api, shadow-workers, host, ra-monitor, ...) are infra signals,
# not a per-source read, and this tool does not surface them.
COMPONENT_TO_SOURCE = {
    "whatsapp-collector": "whatsapp",
    "moodle-full-sync": "moodle",
    "attendance-watcher": "attendance",
    "attendance-extractor": "attendance",
}
KNOWN_SOURCES = tuple(sorted(set(COMPONENT_TO_SOURCE.values())))


def _parse_dt(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _row_color_and_age(row, now):
    color = _COLOR_FROM_OPS_HEALTH.get(row.get("health"), "grey")
    observed_at = _parse_dt(row.get("observed_at"))
    age_s = (now - observed_at).total_seconds() if observed_at else None
    if color == "green" and (age_s is None or age_s > STALE_AFTER_S):
        color = "yellow"  # stale/missing observation must never read as green
    return color, age_s, observed_at


def resolve_source(row):
    """A row's source: explicit `source` column when set (schema v2, component_health);
    otherwise COMPONENT_TO_SOURCE for a known legacy ops component_id; otherwise None
    (an infra component -- host, core, drain -- not a per-source signal)."""
    source = row.get("source")
    if source is not None:
        return source
    return COMPONENT_TO_SOURCE.get(row.get("component_id"))


def build_source_health(reader, now=None):
    now = now or datetime.now(timezone.utc)
    as_of = now.isoformat()
    try:
        rows = list(reader())
    except Exception as exc:  # noqa: BLE001 - backing store failure, never silent "nothing"
        return make_tool_response("get_source_health", "unavailable", as_of, error=str(exc) or type(exc).__name__)

    sources = {name: {"color": "grey", "freshness_s": None, "last_verified": None,
                      "reason_code": "no_probe_component", "components": []}
              for name in KNOWN_SOURCES}

    for entry_row in rows:
        name = resolve_source(entry_row)
        if name is None:
            continue  # infra component, not a per-source signal
        if name not in sources:
            sources[name] = {"color": "grey", "freshness_s": None, "last_verified": None,
                             "reason_code": "no_probe_component", "components": []}
        color, age_s, observed_at = _row_color_and_age(entry_row, now)
        entry = sources[name]
        entry["components"].append({
            "component_id": entry_row.get("component_id"), "color": color,
            "reason_code": entry_row.get("reason_code"), "summary": entry_row.get("summary"),
            "freshness_s": age_s,
        })
        if entry["reason_code"] == "no_probe_component" or _SEVERITY[color] >= _SEVERITY[entry["color"]]:
            entry["color"], entry["reason_code"] = color, entry_row.get("reason_code")
        if age_s is not None and (entry["freshness_s"] is None or age_s < entry["freshness_s"]):
            entry["freshness_s"] = age_s
            entry["last_verified"] = observed_at.isoformat() if observed_at else None

    gaps = [f"{name}: {entry['color']} ({entry['reason_code']})"
            for name, entry in sources.items() if entry["color"] in ("grey", "yellow")]
    status = "ok" if not gaps else "unknown"
    return make_tool_response("get_source_health", status, as_of, data={"sources": sources},
                              coverage_gaps=gaps)
