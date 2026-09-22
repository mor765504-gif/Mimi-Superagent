"""Adapter-owned delivery state and transition detection.

The state file holds the current-card reference, the colours last notified, the last
applied snapshot time, a pending notification whose delivery is unknown, and a short
delivery log. It holds no secrets and no business data, so it lives with the adapter
rather than in Core. One run at a time: the lock serializes refreshes, so an older
snapshot cannot overwrite a newer card.
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path

MAX_DELIVERIES = 50
SEVERITY = {"green": 0, "yellow": 1, "red": 2}


def empty_state():
    return {"version": 1, "current": None, "last_as_of": None, "notified": None,
            "pending_notification": None, "deliveries": []}


class StateStore:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(self.path) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return empty_state()

    def save(self, state):
        state["deliveries"] = state["deliveries"][-MAX_DELIVERIES:]
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o640)
        os.replace(tmp, self.path)


def is_older(as_of, last_as_of):
    """True when ``as_of`` is not newer than the snapshot already applied (fixed-width
    UTC ISO strings from Core compare correctly as text)."""
    return last_as_of is not None and as_of is not None and as_of <= last_as_of


def detect_transitions(notified, items):
    """Compare the colours last notified with the current notifiable items.

    Returns (transitions, colours). ``notified`` None means no baseline yet: record the
    colours without notifying, since the first current card already shows them.
    Grey (planned/disabled/no probe) never notifies in either direction, and an item that
    was grey is compared as if it had no previous colour.
    """
    colours = {i["key"]: i["color"] for i in items}
    if notified is None:
        return [], colours
    transitions = []
    for item in items:
        before, after = notified.get(item["key"]), item["color"]
        if after not in SEVERITY or before == after:
            continue
        if before not in SEVERITY:
            before = "green" if after != "green" else None  # first sighting of a problem counts
            if before is None:
                continue
        if SEVERITY[after] > SEVERITY[before]:
            kind = "degraded"
        elif after == "green":
            kind = "recovered"
        else:
            continue  # red -> yellow: still a problem, the current card shows it
        transitions.append({"key": item["key"], "label": item["label"], "from": before,
                            "to": after, "kind": kind, "reason": item.get("reason")})
    return transitions, colours
