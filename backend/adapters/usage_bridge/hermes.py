"""Hermes usage sources, the v2 counters state and the pending-interval protocol.

A source is one real Hermes state.db:
  {source_id, epoch, db_identity, profiles, accounting_owner}
db_identity is (st_dev, st_ino) of the resolved path, so configured labels whose paths
reach the same file are aliases of one source and are read once. source_id is a stable
label (the CLI ``--hermes-db LABEL=PATH``); ``default`` is the legacy source.

State file (v2):
  {"version": 2,
   "sources": {source_id: {"db_identity": [dev, ino], "epoch": n, "counters": {key: {...}}}},
   "pending": {"attempt_id", "source_id", "epoch", "db_identity",
               "from_counters", "to_counters", "records": [...]} | null}
The old flat ``{"counters": ...}`` file is the default source at epoch 0 and is
migrated in place on the next write run, without re-recording history.

Protocol, per source: compute the interval -> persist it as pending -> submit every
record (Core is insert-once by attempt_id) -> advance counters and clear pending ->
save. A run that finds pending first resends exactly those records, then advances, and
only then computes the next interval, so an interval Core accepted before a crash is
never recomputed into a larger overlapping one.

A counter that goes backwards, or a source whose db_identity changed, moves the source
to the next epoch: new attempt ids, so regrowth is never deduplicated against ids
already in Core. Rolled-back keys restart from zero; the other keys keep their counters
(a copied/moved database therefore re-counts nothing).

First run of a source (no entry in the state): ``--first-run LABEL=baseline|import``
decides. Without it only ``default`` has a rule, today's: if the state file is missing
entirely and Core already holds hermes usage -> baseline; if Core holds no hermes usage
-> import. Any other source is reported and skipped.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from . import mapping

DEFAULT_SOURCE = mapping.DEFAULT_SOURCE
ACCOUNTING_OWNER = "usage_bridge"
STATE_VERSION = 2
FIRST_RUN_MODES = ("baseline", "import")


def db_identity(path):
    st = os.stat(os.path.realpath(path))
    return [st.st_dev, st.st_ino]


def resolve_sources(configured, identity=db_identity):
    """configured: [(label, path)] in CLI order -> (sources, errors). Labels whose paths
    share a db_identity become one source; its source_id is ``default`` when that label
    is among them, else the first label."""
    groups, errors = {}, []
    for label, path in configured:
        try:
            ident = list(identity(path))
        except OSError as exc:
            errors.append({"source_id": label, "path": str(path), "error": type(exc).__name__})
            continue
        groups.setdefault(tuple(ident), []).append((label, str(path)))
    sources = []
    for ident, members in groups.items():
        labels = [label for label, _ in members]
        sources.append({"source_id": DEFAULT_SOURCE if DEFAULT_SOURCE in labels else labels[0],
                        "db_identity": list(ident), "profiles": labels,
                        "paths": [path for _, path in members], "accounting_owner": ACCOUNTING_OWNER})
    return sources, errors


def empty_state():
    return {"version": STATE_VERSION, "sources": {}, "pending": None}


def load_state(path):
    """-> (state, origin) with origin missing | legacy | v2."""
    if not path:
        return empty_state(), "missing"
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_state(), "missing"
    if raw.get("version") == STATE_VERSION:
        raw.setdefault("pending", None)
        return raw, "v2"
    if raw.get("version") is not None:
        raise ValueError("unsupported usage-bridge state version %r" % raw.get("version"))
    # legacy flat file: only the default source existed; its db_identity was never stored
    state = empty_state()
    state["sources"][DEFAULT_SOURCE] = {"db_identity": None, "epoch": 0, "counters": dict(raw.get("counters") or {})}
    return state, "legacy"


def save_state(path, state):
    path = Path(path)
    state = dict(state, saved_at=datetime.now(timezone.utc).isoformat())
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(state, indent=1, sort_keys=True))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def core_has_hermes_usage(client):
    response = client.tool("get_ai_cost", {"since": "2000-01-01T00:00:00+00:00",
                                           "until": "2100-01-01T00:00:00+00:00", "group_by": "subsystem"})
    return any((g.get("key") or "").startswith("hermes") and g.get("call_count")
               for g in (response.get("data") or {}).get("groups") or [])


def _apply_pending(state, pending):
    state["sources"][pending["source_id"]] = {"db_identity": pending["db_identity"], "epoch": pending["epoch"],
                                              "counters": pending["to_counters"]}
    state["pending"] = None


def _interval_id(source_id, epoch, to_counters):
    digest = hashlib.sha256(json.dumps(to_counters, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    return "hermes-interval:%s:e%d:%s" % (source_id, epoch, digest)


def _first_run_mode(source_id, explicit, origin, core_has):
    if source_id in explicit:
        return explicit[source_id], "explicit"
    if source_id != DEFAULT_SOURCE:
        return None, "new source needs --first-run %s=baseline|import" % source_id
    if not core_has():
        return "import", "default: Core has no hermes usage"
    if origin == "missing":
        return "baseline", "default: state missing but Core already has hermes usage"
    return None, "default missing from an existing state while Core has hermes usage: needs --first-run"


def run(sources, client, state_path, write, first_run=None):
    """sources: resolve_sources() entries, each with its "rows" read once.
    Returns the summary; raises (leaving pending saved) if Core fails mid-interval."""
    first_run = dict(first_run or {})
    state, origin = load_state(state_path)
    summary = {"source": "hermes", "written": write, "state": origin, "sources": [], "records": 0, "inserted": 0}
    cache = {}

    def core_has():
        if "v" not in cache:
            cache["v"] = core_has_hermes_usage(client)
        return cache["v"]

    pending = state.get("pending")
    if pending:
        info = {"attempt_id": pending["attempt_id"], "source_id": pending["source_id"], "epoch": pending["epoch"],
                "records": len(pending["records"])}
        summary["pending"] = info
        if write:
            info["inserted"] = sum(1 for record in pending["records"] if client.record_usage(record))
            summary["inserted"] += info["inserted"]
        _apply_pending(state, pending)
        if write:
            save_state(state_path, state)

    for src in sources:
        sid, ident, rows = src["source_id"], list(src["db_identity"]), src["rows"]
        info = {k: src[k] for k in ("source_id", "profiles", "paths", "db_identity", "accounting_owner")}
        info["rows"] = len(rows)
        if len(src["profiles"]) > 1:
            info["aliases_merged"] = src["profiles"]
        summary["sources"].append(info)
        current = {mapping.hermes_key(r): mapping.counters(r) for r in rows}
        entry = state["sources"].get(sid)
        if entry is None:
            mode, why = _first_run_mode(sid, first_run, origin, core_has)
            info["first_run"] = {"mode": mode, "reason": why}
            if mode is None:
                info["skipped"] = why
                continue
            if mode == "baseline":
                info.update(epoch=0, records=0, inserted=0)
                if write:
                    state["sources"][sid] = {"db_identity": ident, "epoch": 0, "counters": current}
                    save_state(state_path, state)
                continue
            entry = {"db_identity": ident, "epoch": 0, "counters": {}}
        epoch, reasons = int(entry["epoch"]), []
        if entry.get("db_identity") is not None and list(entry["db_identity"]) != ident:
            reasons.append("db_identity_changed")
        before = dict(entry["counters"])
        reset = sorted(key for key, now in current.items()
                       if key in before and any(now[k] < int(before[key].get(k) or 0) for k in mapping.HERMES_COUNTERS))
        if reset:
            reasons.append("counter_rollback")
            for key in reset:
                before.pop(key)  # recreated row: everything it holds now is new usage
        if reasons:
            epoch += 1
            info["epoch_changed"] = {"from": int(entry["epoch"]), "to": epoch, "reasons": reasons}
        if reset:
            info["reset_keys"] = reset
        rows_by_key = {mapping.hermes_key(r): r for r in rows}
        records = [rec for key, row in rows_by_key.items()
                   for rec in [mapping.map_hermes_delta(row, before.get(key), sid, epoch)] if rec is not None]
        to_counters = dict(before, **current)
        info.update(epoch=epoch, records=len(records),
                    calls=sum(r["raw_usage"]["delta"]["api_call_count"] for r in records),
                    token_only_records=sum(1 for r in records if r["raw_usage"]["token_only"]),
                    input_tokens=sum(r["input_tokens"] or 0 for r in records),
                    output_tokens=sum(r["output_tokens"] or 0 for r in records))
        summary["records"] += len(records)
        if not write:
            continue
        if records:
            state["pending"] = {"attempt_id": _interval_id(sid, epoch, to_counters), "source_id": sid,
                                "epoch": epoch, "db_identity": ident, "from_counters": entry["counters"],
                                "to_counters": to_counters, "records": records}
            save_state(state_path, state)
            info["inserted"] = sum(1 for record in records if client.record_usage(record))
            summary["inserted"] += info["inserted"]
            _apply_pending(state, state["pending"])
        else:
            info["inserted"] = 0
            state["sources"][sid] = {"db_identity": ident, "epoch": epoch, "counters": to_counters}
        save_state(state_path, state)
    return summary
