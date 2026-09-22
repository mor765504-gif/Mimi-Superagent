"""Functional and engineering views over one get_system_overview response.

The adapter never decides health: every colour comes from Core. This module only
groups Core's data into display items and gives grey its reason (planned, disabled,
no probe). Both views are built from the same response, so they cannot disagree.

Item fields (the data contract the card design works against):
  key, label        stable id and display name
  color             green | yellow | red | grey, exactly as Core reported it
  state             short display word derived from color + lifecycle
  lifecycle         live | planned
  reason            Core reason_code / summary, or None
  checked_at        when a probe last looked (ISO UTC) or None
  data_updated_at   when Core last stored new data from that source, or None
"""
from __future__ import annotations

from datetime import datetime, timedelta

# Functional view: user-facing domains, schedule first. A domain with no source is a
# planned capability (grey, not an outage) until something real reports for it.
FUNCTIONAL_DOMAINS = (
    {"key": "schedule", "label": "日程", "source": None, "planned_reason": "日历尚未接入"},
    {"key": "moodle", "label": "课程与作业", "source": "moodle"},
    {"key": "attendance", "label": "签到码", "source": "attendance"},
    {"key": "whatsapp", "label": "消息采集", "source": "whatsapp"},
)

STATE_WORDS = {"green": "正常", "yellow": "注意", "red": "故障"}
SEVERITY = {"green": 0, "grey": 0, "yellow": 1, "red": 2}


def _parse(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def _checked_at(as_of, freshness_s):
    base = _parse(as_of)
    if base is None or freshness_s is None:
        return None
    return (base - timedelta(seconds=freshness_s)).isoformat()


def _grey_state(entry):
    reason = entry.get("reason_code")
    if reason == "no_probe_component":
        return "无探针数据"
    components = entry.get("components") or []
    if components and all(c.get("color") == "grey" for c in components):
        return "已停用"
    return "未知"


def _source_item(domain, entry):
    color = entry["color"]
    state = STATE_WORDS.get(color) or _grey_state(entry)
    reason = None
    if color != "green" and entry.get("reason_code") != "no_probe_component":
        worst = max(entry.get("components") or [{}], key=lambda c: SEVERITY.get(c.get("color"), 0))
        reason = worst.get("summary") or entry.get("reason_code")
    return {
        "key": domain["key"], "label": domain["label"], "color": color, "state": state,
        "lifecycle": "live", "reason": reason,
        "checked_at": entry.get("last_verified"),
        "data_updated_at": entry.get("data_updated_at"),
    }


def _functional(sources):
    items = []
    for domain in FUNCTIONAL_DOMAINS:
        if domain["source"] is None:
            items.append({"key": domain["key"], "label": domain["label"], "color": "grey",
                          "state": "未上线", "lifecycle": "planned", "reason": domain["planned_reason"],
                          "checked_at": None, "data_updated_at": None})
        elif domain["source"] in sources:
            items.append(_source_item(domain, sources[domain["source"]]))
        else:
            items.append({"key": domain["key"], "label": domain["label"], "color": "grey",
                          "state": "未知", "lifecycle": "live", "reason": "Core 快照中没有这个来源",
                          "checked_at": None, "data_updated_at": None})
    return items


DISABLED_REASONS = frozenset({"disabled", "maintenance", "retired"})


def _component_item(component_id, entry, as_of, source=None):
    color = entry.get("color") or "grey"
    state = STATE_WORDS.get(color) or ("已停用" if entry.get("reason_code") in DISABLED_REASONS else "未知")
    return {
        "key": "component:%s" % component_id, "label": component_id, "source": source,
        "color": color, "state": state, "lifecycle": "live",
        "reason": None if color == "green" else (entry.get("summary") or entry.get("reason_code")),
        "checked_at": _checked_at(as_of, entry.get("freshness_s")), "data_updated_at": None,
    }


def build_snapshot(response, error=None, now=None):
    """``response`` is a get_system_overview tool response, or None when Core could not
    be asked at all (``error`` then says why). Returns the snapshot both cards render."""
    if response is None or response.get("status") == "unavailable":
        as_of = (response or {}).get("as_of") or (now.isoformat() if now else None)
        return {"available": False, "as_of": as_of, "parent_color": "grey",
                "error": error or (response or {}).get("error") or "unavailable",
                "functional": [], "infra": [], "source_components": [], "tools": {},
                "coverage_gaps": [], "pending_count": 0}

    data = response["data"]
    as_of = response["as_of"]
    sources = data.get("sources") or {}
    source_components = [
        _component_item(c.get("component_id"), c, as_of, source=name)
        for name, entry in sorted(sources.items()) for c in entry.get("components") or []]
    infra = [_component_item(cid, entry, as_of)
             for cid, entry in sorted((data.get("engineering") or {}).items())]
    return {
        "available": True, "as_of": as_of, "status": response.get("status"),
        "parent_color": data.get("parent_color") or "grey", "error": None,
        "functional": _functional(sources), "infra": infra,
        "source_components": source_components, "tools": dict(data.get("tools") or {}),
        "coverage_gaps": list(response.get("coverage_gaps") or []),
        "pending_count": response.get("pending_count") or 0,
    }


def notifiable_items(snapshot):
    """Items whose colour changes are worth a phone notification: live functional
    domains and infra components. Per-source components are left out so one source
    problem does not notify twice; Core availability is its own item."""
    if not snapshot["available"]:
        return [{"key": "core", "label": "系统状态读取", "color": "red",
                 "reason": snapshot.get("error")}]
    items = [i for i in snapshot["functional"] if i["lifecycle"] == "live"] + snapshot["infra"]
    return [{"key": "core", "label": "系统状态读取", "color": "green", "reason": None}] + items
