"""get_ai_cost: read-only aggregation of usage_ledger for the named tool
contract (see assisthub_core.contracts.NAMED_TOOLS["get_ai_cost"]).

Not a general SQL surface: the only supported group_by values are the columns
listed in GROUP_BY_COLUMNS.
"""
from datetime import datetime, timezone

from assisthub_core.contracts import make_tool_response
from assisthub_core.usage.ledger import utc_iso

GROUP_BY_COLUMNS = {
    "subsystem": "subsystem",
    "provider": "provider",
    "requested_model": "requested_model",
}

__all__ = ["get_ai_cost", "GROUP_BY_COLUMNS"]


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _sums(rows):
    """rows: iterable of (cost_usd, cost_status). Known and estimated totals
    are summed separately; unknown is only ever a COUNT, never folded into a
    total as if it were 0 (contracts.validate_usage already forbids cost_usd=0
    for "unknown" at write time; this is the read-side half of that rule)."""
    known = 0.0
    estimated = 0.0
    unknown = 0
    for cost_usd, cost_status in rows:
        if cost_status == "known":
            known += cost_usd or 0.0
        elif cost_status == "estimated":
            estimated += cost_usd or 0.0
        else:
            unknown += 1
    return known, estimated, unknown


def get_ai_cost(conn, since, until, group_by=None):
    """since/until: tz-aware ISO-8601 strings, compared lexically against the
    started_at TEXT column (valid because both sides use the same fixed
    ISO-8601 format). `until` is exclusive.
    """
    if group_by is not None and group_by not in GROUP_BY_COLUMNS:
        raise ValueError(
            "unsupported group_by %r; use one of %s" % (group_by, sorted(GROUP_BY_COLUMNS))
        )

    as_of = _now_iso()
    where = "started_at >= ? AND started_at < ?"
    params = [utc_iso(since), utc_iso(until)]

    rows = conn.execute(
        "SELECT cost_usd, cost_status FROM usage_ledger WHERE %s" % where, params
    ).fetchall()
    call_count = len(rows)
    known, estimated, unknown = _sums(rows)

    groups = None
    if group_by is not None:
        column = GROUP_BY_COLUMNS[group_by]
        grouped_rows = conn.execute(
            "SELECT %s, cost_usd, cost_status FROM usage_ledger WHERE %s" % (column, where), params
        ).fetchall()
        buckets = {}
        for key, cost_usd, cost_status in grouped_rows:
            buckets.setdefault(key, []).append((cost_usd, cost_status))
        groups = []
        for key in sorted(buckets, key=lambda k: "" if k is None else str(k)):
            g_known, g_estimated, g_unknown = _sums(buckets[key])
            groups.append({
                "key": key,
                "call_count": len(buckets[key]),
                "known_cost_usd": round(g_known, 8),
                "estimated_cost_usd": round(g_estimated, 8),
                "unknown_cost_calls": g_unknown,
            })

    data = {
        "since": since,
        "until": until,
        "group_by": group_by,
        "call_count": call_count,
        "known_cost_usd": round(known, 8),
        "estimated_cost_usd": round(estimated, 8),
        "unknown_cost_calls": unknown,
        "groups": groups,
    }

    status = "empty" if call_count == 0 else "ok"
    coverage_gaps = []
    if unknown > 0:
        coverage_gaps.append(
            "%d of %d calls in range have unknown cost (missing price table entry or token counts)"
            % (unknown, call_count)
        )

    return make_tool_response(
        "get_ai_cost", status, as_of, data=data, freshness_s=0,
        coverage_gaps=coverage_gaps, pending_count=0,
    )
