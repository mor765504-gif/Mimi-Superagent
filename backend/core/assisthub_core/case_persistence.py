"""D06 narrow storage seams for future S, inside the existing Core transaction.

No Case business commands, interpretation evaluator, source freshness policy,
dynamic dispatch or generic ledger. Host binding is explicit keyword-only.
Replay a request before checking mutable state/applying effects; a successful
original receipt is immutable. S owns source resolution, all CAS/preconditions,
business argument validation and use of canonical derived child keys.
"""
import json
from datetime import timezone

from . import contracts as c

CASE_ROW_FIELDS = ("case_id", "kind", "subject", "lifecycle", "outcome", "version",
                   "created_at", "updated_at", "owner_ref", "scope")
_OBJECT_TABLES = {"task": ("tasks", "task_id"), "waiting": ("waiting", "waiting_id"),
                  "event": ("events", "event_id"), "context": ("context_items", "context_id"),
                  "case": ("cases", "case_id")}
_UNSCOPED_EFFECTS = frozenset({"record_task", "complete_task", "reschedule_task",
                               "record_waiting", "update_waiting", "record_event"})


def _transaction(conn):
    c._require(conn.in_transaction, "Case persistence requires the outer Store.command transaction")


def _stamp(now):
    c._require(getattr(now, "tzinfo", None) is not None and now.utcoffset() is not None,
               "receipt time must be aware")
    return now.astimezone(timezone.utc).isoformat()


def _refuse(reason):
    raise c.CommandAbort(c.CommandRefusal(reason))


def _success_json(receipt):
    c._require(isinstance(receipt, dict) and receipt.get("applied") is True,
               "only successful receipts may be persisted")
    c._require(receipt.get("reason") is None, "successful receipt cannot carry refusal reason")
    c._json_structure(receipt)
    return c.canonical_json(receipt)


def load_case(conn, case_id, *, owner_ref, scope):
    """Scoped read -> full row dict or None; never infer or create ownership."""
    c.validate_host_binding(owner_ref, scope)
    c._nonblank(case_id, "case_id")
    row = conn.execute("SELECT " + ",".join(CASE_ROW_FIELDS) +
                       " FROM cases WHERE case_id=? AND owner_ref=? AND scope=?",
                       (case_id, owner_ref, scope)).fetchone()
    return dict(zip(CASE_ROW_FIELDS, row)) if row is not None else None


def require_object_authority(conn, object_kind, object_id, *, owner_ref, scope, authority=None, host_map=None):
    """D06 actual target resolution; raise a typed refusal if unavailable.

    Task/waiting/event authority is legacy/shared only. Context/Case must match
    their actual stored binding. Material/evidence require a trusted host mapping
    to an existing Core material read ticket. Return the checked private snapshot
    for those targets; this check alone is not a read fence.
    """
    c.validate_host_binding(owner_ref, scope)
    c._nonblank(object_id, "object_id")
    c._require(object_kind in c.RELATION_OBJECT_KINDS + ("case",), "unsupported authority object_kind")
    if object_kind in ("material", "evidence"):
        from copy import deepcopy
        from .material_authority import MaterialAuthority
        try:
            entry = deepcopy(host_map[(object_kind, object_id)])
            if not isinstance(authority, MaterialAuthority) or entry['owner_ref'] != owner_ref or entry['scope'] != scope:
                _refuse('authority_unavailable')
            check = {k: entry[k] for k in ('ticket', 'binding', 'material')}
            check['action'] = 'read'
            allowed = authority.call('check', check, None).get('allowed') is True
        except Exception:
            allowed = False
        if not allowed:
            _refuse("authority_unavailable")
        return entry
    if object_kind in ("task", "waiting", "event") and (owner_ref, scope) != ("legacy", "shared"):
        _refuse("authority_unavailable")
    # Identifiers are selected only from this finite local mapping, never labels.
    table, key = _OBJECT_TABLES[object_kind]
    row = conn.execute("SELECT " + ("owner_ref,scope" if object_kind in ("context", "case") else key) +
                       " FROM " + table + " WHERE " + key + "=?", (object_id,)).fetchone()
    if row is None:
        _refuse("not_found")
    if object_kind in ("context", "case") and tuple(row) != (owner_ref, scope):
        _refuse("authority_unavailable")


def insert_case_relation(conn, args, now, *, relation_id, owner_ref, scope, authority=None, host_map=None):
    """Insert one validated five-field relation -> seven-field row dict.

    S supplies relation identity and replay policy. Polymorphic targets are
    resolved here before INSERT; source_ref is provenance, never permission.
    This helper runs no Case lifecycle or step business behavior.
    """
    _transaction(conn)
    args = c.validate_case_relation(args)
    c._nonblank(relation_id, "relation_id")
    require_object_authority(conn, "case", args["case_id"], owner_ref=owner_ref, scope=scope)
    require_object_authority(conn, args["object_kind"], args["object_id"], owner_ref=owner_ref, scope=scope, authority=authority, host_map=host_map)
    result = {"relation_id": relation_id, **args, "created_at": _stamp(now)}
    columns = ("relation_id", "case_id", "object_kind", "object_id", "relation_type", "source_ref", "created_at")
    conn.execute("INSERT INTO case_relations VALUES (?,?,?,?,?,?,?)", [result[k] for k in columns])
    return result


def replay_case_receipt(conn, command, args, *, owner_ref, scope):
    """Return original success dict or None; changed canonical intent aborts.

    Call before mutable target/version checks. target/expected_version bind
    update identity; a later update never changes the original saved receipt.
    No transaction is started, and scoped reads may be used after a restart.
    """
    c.validate_host_binding(owner_ref, scope)
    request_hash = c.case_request_hash(command, args)
    row = conn.execute("SELECT command,request_hash,receipt_json FROM case_events "
                       "WHERE owner_ref=? AND scope=? AND request_key=?",
                       (owner_ref, scope, args["request_key"])).fetchone()
    if row is None:
        return None
    if (row[0], row[1]) != (command, request_hash):
        _refuse("idempotency_conflict")
    return json.loads(row[2])


def save_case_receipt(conn, command, args, receipt, now, *, owner_ref, scope):
    """Persist exact success after its Case write in the same outer transaction.

    Requires a receipt containing the actual full scoped Case row. update target
    must match case_id; supplied Case fields must match normalized intent. A
    reused key must be handled by replay before writes; a late duplicate raises
    ContractError and must not be converted into a successful commit by a lane.
    Refusals/malformed/forged state create no success event. Returns None.
    """
    _transaction(conn)
    c.validate_host_binding(owner_ref, scope)
    request_hash = c.case_request_hash(command, args)
    receipt_json = _success_json(receipt)
    item = receipt.get("case")
    c._require(isinstance(item, dict) and set(item) == set(CASE_ROW_FIELDS), "Case receipt needs full row")
    actual = load_case(conn, item["case_id"], owner_ref=owner_ref, scope=scope)
    c._require(actual is not None and item == actual, "Case receipt must match actual scoped row")
    if command == "update_case":
        c._require(item["case_id"] == args["case_id"], "Case receipt target mismatch")
    for field in c.CASE_FIELDS:
        if field in args:
            c._require(item[field] == c._case_field(field, args[field]), "Case receipt intent mismatch")
    c._require(replay_case_receipt(conn, command, args, owner_ref=owner_ref, scope=scope) is None,
               "Case receipt already saved; replay before effects")
    conn.execute("INSERT INTO case_events VALUES (?,?,?,?,?,?,?,?)",
                 (owner_ref, scope, args["request_key"], item["case_id"], command, request_hash,
                  receipt_json, _stamp(now)))


def require_interpretation_authority(conn, proposal, *, owner_ref, scope):
    """D06 authority guard only; S must still resolve observations and all CAS.

    Unscoped effects require legacy/shared even for creation. Every declared
    expected target resolves its real binding. update_case/link_case also resolve
    their addressed Case/link target; these are target identity checks, not an
    effect evaluator or business argument schema. Actual writes stay S-owned.
    """
    c.validate_host_binding(owner_ref, scope)
    c.validate_interpretation_proposal(proposal)
    for expected in proposal["expected_versions"]:
        require_object_authority(conn, expected["object_kind"], expected["object_id"],
                                 owner_ref=owner_ref, scope=scope)
    for effect in proposal["effects"]:
        name, args = effect["type"], effect["args"]
        if name in _UNSCOPED_EFFECTS and (owner_ref, scope) != ("legacy", "shared"):
            _refuse("authority_unavailable")
        if name in ("update_case", "link_case"):
            require_object_authority(conn, "case", args.get("case_id"), owner_ref=owner_ref, scope=scope)
        if name == "link_case":
            require_object_authority(conn, args.get("object_kind"), args.get("object_id"),
                                     owner_ref=owner_ref, scope=scope)
        # Mutated existing task/waiting targets are resolved independently of
        # whether S correctly included their expected_versions entry.
        targets = {"complete_task": ("task", "task_id"), "reschedule_task": ("task", "task_id"),
                   "update_waiting": ("waiting", "waiting_id")}
        if name in targets:
            kind, field = targets[name]
            require_object_authority(conn, kind, args.get(field), owner_ref=owner_ref, scope=scope)


def replay_interpretation_receipt(conn, proposal, *, owner_ref, scope):
    """Return immutable original success or None; changed valid intent aborts.

    Recompute D10 hash but do not revalidate mutable source/object state on an
    exact successful replay. Lookup is the scoped owner/scope/request_key tuple.
    """
    c.validate_host_binding(owner_ref, scope)
    c.validate_interpretation_proposal(proposal)
    row = conn.execute("SELECT proposal_hash,receipt_json FROM interpretation_receipts "
                       "WHERE owner_ref=? AND scope=? AND request_key=?",
                       (owner_ref, scope, proposal["request_key"])).fetchone()
    if row is None:
        return None
    if row[0] != proposal["proposal_hash"]:
        _refuse("idempotency_conflict")
    return json.loads(row[1])


def save_interpretation_receipt(conn, proposal, receipt, now, *, owner_ref, scope):
    """Save validated typed intent and exact applied receipt atomically -> None.

    S must have resolved sources/freshness, checked all existing-target versions,
    applied the typed effects and derived child keys before calling this seam.
    This helper cannot prove business evaluation happened; it is trusted internal
    persistence. Refusals never enter the success ledger. Replay before effects;
    late duplicate keys fail instead of replacing receipts or committing writes.
    """
    _transaction(conn)
    receipt_json = _success_json(receipt)
    require_interpretation_authority(conn, proposal, owner_ref=owner_ref, scope=scope)
    c._require(replay_interpretation_receipt(conn, proposal, owner_ref=owner_ref, scope=scope) is None,
               "interpretation receipt already saved; replay before effects")
    intent = c.canonical_interpretation_intent(proposal)
    conn.execute("INSERT INTO interpretation_receipts VALUES (?,?,?,?,?,?,?,?)",
                 (proposal["request_key"], proposal["proposal_hash"], c.canonical_json(intent["observation_refs"]),
                  c.canonical_json(intent["effects"]), _stamp(now), owner_ref, scope, receipt_json))
