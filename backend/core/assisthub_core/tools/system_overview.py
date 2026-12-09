"""get_system_overview: aggregate source health + tool availability + pending counts into
one parent-level response.

Dependency tiers (CORE/IMPORTANT/OPTIONAL) are a Lane B placeholder over
source_health.KNOWN_SOURCES pending a controller-owned dependency registry -- see
core/README.md. Rule: the worst CORE source colour sets the parent colour outright; any
IMPORTANT/OPTIONAL trouble can only push the parent as far as yellow, never past what CORE
already decided (attendance and moodle are the two sources the secretary cannot function
without; whatsapp degrades the experience but the secretary still runs without it).
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..contracts import make_tool_response
from . import EXPOSED_TOOLS
from .source_health import _row_color_and_age, build_source_health, resolve_source

CORE = frozenset({"moodle", "attendance"})
IMPORTANT = frozenset({"whatsapp"})
# every other source in source_health.KNOWN_SOURCES (currently none) is OPTIONAL by default

_SEVERITY = {"green": 0, "yellow": 1, "grey": 2, "red": 3}
_COLOR_BY_SEVERITY = {v: k for k, v in _SEVERITY.items()}


def _tier_of(source_name):
    if source_name in CORE:
        return "CORE"
    if source_name in IMPORTANT:
        return "IMPORTANT"
    return "OPTIONAL"


def _parent_color(sources):
    core_worst = max((_SEVERITY[s["color"]] for name, s in sources.items() if _tier_of(name) == "CORE"), default=0)
    other_worst = max((_SEVERITY[s["color"]] for name, s in sources.items() if _tier_of(name) != "CORE"), default=0)
    worst = max(core_worst, min(other_worst, _SEVERITY["yellow"]))
    return _COLOR_BY_SEVERITY[worst]


def _engineering_components(reader, now):
    """Infra components (source is NULL and not a known legacy ops component, e.g.
    "core", "drain", "host") are not a per-source signal; they surface here instead,
    keyed by component_id, so an infra failure is never silently dropped."""
    try:
        rows = list(reader())
    except Exception:  # noqa: BLE001 - build_source_health already turns this into "unavailable"
        return {}
    engineering = {}
    for entry_row in rows:
        if resolve_source(entry_row) is not None:
            continue  # per-source component, already covered by sources
        color, age_s, observed_at = _row_color_and_age(entry_row, now)
        engineering[entry_row.get("component_id")] = {
            "color": color, "reason_code": entry_row.get("reason_code"),
            "summary": entry_row.get("summary"), "freshness_s": age_s,
        }
    return engineering


def get_system_overview(reader, available_tools, pending_counts=None, now=None, data_times=None):
    """``data_times``: source -> ISO time Core last stored new/changed data for it
    (latest source_events.ingested_at). Reported as ``data_updated_at`` beside
    ``last_verified`` (the probe's check time): a fresh check is not fresh data."""
    now = now or datetime.now(timezone.utc)
    as_of = now.isoformat()
    pending_counts = dict(pending_counts or {})

    health = build_source_health(reader, now=now)
    if health["status"] == "unavailable":
        return make_tool_response("get_system_overview", "unavailable", as_of, error=health["error"])

    sources = health["data"]["sources"]
    data_times = data_times or {}
    for name, entry in sources.items():
        entry["data_updated_at"] = data_times.get(name)
    engineering = _engineering_components(reader, now)
    available = set(available_tools)
    missing = sorted(set(EXPOSED_TOOLS) - available)

    gaps = list(health["coverage_gaps"])
    if missing:
        gaps.append("tools unavailable: %s" % ", ".join(missing))

    parent_color = _parent_color(sources)
    total_pending = sum(pending_counts.values())
    status = "ok" if not gaps else "unknown"

    # tools shown: the fixed Hermes-exposed P0 set plus whatever the registry
    # actually implements (which may be a larger set, e.g. get_ai_cost).
    tool_names = sorted(set(EXPOSED_TOOLS) | available)
    data = {
        "parent_color": parent_color,
        "sources": sources,
        "engineering": engineering,
        "tools": {name: (name in available) for name in tool_names},
        "pending_counts": pending_counts,
    }
    return make_tool_response("get_system_overview", status, as_of, data=data,
                              coverage_gaps=gaps, pending_count=total_pending)
