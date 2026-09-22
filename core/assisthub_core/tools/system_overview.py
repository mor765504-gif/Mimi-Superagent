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
from .source_health import build_source_health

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


def get_system_overview(reader, available_tools, pending_counts=None, now=None):
    now = now or datetime.now(timezone.utc)
    as_of = now.isoformat()
    pending_counts = dict(pending_counts or {})

    health = build_source_health(reader, now=now)
    if health["status"] == "unavailable":
        return make_tool_response("get_system_overview", "unavailable", as_of, error=health["error"])

    sources = health["data"]["sources"]
    available = set(available_tools)
    missing = sorted(set(EXPOSED_TOOLS) - available)

    gaps = list(health["coverage_gaps"])
    if missing:
        gaps.append("tools unavailable: %s" % ", ".join(missing))

    parent_color = _parent_color(sources)
    total_pending = sum(pending_counts.values())
    status = "ok" if not gaps else "unknown"

    data = {
        "parent_color": parent_color,
        "sources": sources,
        "tools": {name: (name in available) for name in EXPOSED_TOOLS},
        "pending_counts": pending_counts,
    }
    return make_tool_response("get_system_overview", status, as_of, data=data,
                              coverage_gaps=gaps, pending_count=total_pending)
