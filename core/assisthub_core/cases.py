"""Thin scoped Cases over I0 persistence, inside Store.command's transaction.

Case owns identity/lifecycle/outcome only; Task/Waiting/Event own step state.
Explicit keyword-only host binding never comes from args or source locators.
No transaction management, new persistence, automatic closure or public link
command. COMMANDS is a lane dispatch map; I0 must wire Store/registry separately.

U's admin phase uses the existing context API: admin_phase_context_args builds
finite evidence-backed values, upsert_context writes under the SAME host binding,
and link_case_object attaches the returned context_id with type admin_phase.
The builder does not write, grant authority, apply a decision or close a Case.
"""
import uuid
from copy import deepcopy

from . import contracts as c, case_persistence as p

RELATION_FIELDS = ("relation_id", "case_id", "object_kind", "object_id", "relation_type", "source_ref", "created_at")
ADMIN_PHASES = ("preparing", "submitted", "acknowledged", "needs_more", "processing", "decided", "closed")


def _abort(reason, **details):
    raise c.CommandAbort(c.CommandRefusal(reason, details))


def record_case(conn, args, now, *, owner_ref, scope):
    """Create from explicit kind/subject/lifecycle/outcome/request_key.

    Success: {applied: True, reason: None, case: <full scoped I0 row>}.
    Exact canonical replay returns the original success unchanged, even after
    later mutations. Changed intent for the scoped key aborts. No deduplication
    by subject/contact: distinct requests can create distinct simultaneous Cases.
    """
    p._transaction(conn)
    replay = p.replay_case_receipt(conn, "record_case", args, owner_ref=owner_ref, scope=scope)
    if replay is not None:
        return replay
    fields = c.validate_case({name: args[name] for name in c.CASE_FIELDS})
    stamp = p._stamp(now)
    item = {"case_id": uuid.uuid4().hex, **fields, "version": 1,
            "created_at": stamp, "updated_at": stamp, "owner_ref": owner_ref, "scope": scope}
    conn.execute("INSERT INTO cases (" + ",".join(p.CASE_ROW_FIELDS) + ") VALUES (?,?,?,?,?,?,?,?,?,?)",
                 [item[name] for name in p.CASE_ROW_FIELDS])
    receipt = {"applied": True, "reason": None, "case": item}
    p.save_case_receipt(conn, "record_case", args, receipt, now, owner_ref=owner_ref, scope=scope)
    return receipt


def update_case(conn, args, now, *, owner_ref, scope):
    """CAS patch: case_id/expected_version/request_key plus >=1 Case field.

    Versions are positive strict ints, never coerced. Every accepted new request
    increments once, including an equal-value patch; replay increments zero.
    Outcome, closure and reopening are explicit independent patches. No implicit
    phase policy. Typed refusals roll back the entire outer command transaction.
    """
    p._transaction(conn)
    replay = p.replay_case_receipt(conn, "update_case", args, owner_ref=owner_ref, scope=scope)
    if replay is not None:
        return replay
    p.require_object_authority(conn, "case", args["case_id"], owner_ref=owner_ref, scope=scope)
    item = p.load_case(conn, args["case_id"], owner_ref=owner_ref, scope=scope)
    if item["version"] != args["expected_version"]:
        _abort("version_conflict", case=item)
    fields = c.validate_case({name: args[name] if name in args else item[name] for name in c.CASE_FIELDS})
    stamp = p._stamp(now)
    changed = conn.execute(
        "UPDATE cases SET kind=?,subject=?,lifecycle=?,outcome=?,version=version+1,updated_at=? "
        "WHERE case_id=? AND owner_ref=? AND scope=? AND version=?",
        (fields["kind"], fields["subject"], fields["lifecycle"], fields["outcome"], stamp,
         item["case_id"], owner_ref, scope, args["expected_version"])).rowcount
    if changed != 1:
        _abort("version_conflict", case=p.load_case(conn, item["case_id"], owner_ref=owner_ref, scope=scope))
    receipt = {"applied": True, "reason": None,
               "case": p.load_case(conn, item["case_id"], owner_ref=owner_ref, scope=scope)}
    p.save_case_receipt(conn, "update_case", args, receipt, now, owner_ref=owner_ref, scope=scope)
    return receipt


def get_cases(conn, include_closed=False, *, owner_ref, scope):
    """Full scoped Case rows; open by default, ordered by created_at/case_id.

    No mutable step/phase fields are copied into the row. Works on a read-only
    connection; host binding is mandatory even for legacy/shared.
    """
    c.validate_host_binding(owner_ref, scope)
    c._require(type(include_closed) is bool, "include_closed must be boolean")
    where = " WHERE owner_ref=? AND scope=?" + ("" if include_closed else " AND lifecycle='open'")
    rows = conn.execute("SELECT " + ",".join(p.CASE_ROW_FIELDS) + " FROM cases" + where +
                        " ORDER BY created_at,case_id", (owner_ref, scope)).fetchall()
    return [dict(zip(p.CASE_ROW_FIELDS, row)) for row in rows]


def link_case_object(conn, args, now, *, owner_ref, scope, authority=None, host_map=None):
    """Internal typed five-field relation helper, with current actual authority.

    args exactly case_id/object_kind/object_id/relation_type/source_ref.
    Task/Waiting/Event: legacy/shared only. Context: exact stored owner AND scope.
    Material/Evidence: injected host map and current Core read ticket; default denies.
    source_ref grants no permission. Real host must fence decision and effect.
    Identical five-field links return the same successful relation receipt and
    never duplicate rows; a different type/source creates a distinct relation.
    This is relation identity retry, NOT a separate request-key command ledger.
    Resolve current authority on every call, including duplicate reads. A link
    does not mutate Case version/lifecycle or target state.
    """
    p._transaction(conn)
    args = c.validate_case_relation(args)
    p.require_object_authority(conn, "case", args["case_id"], owner_ref=owner_ref, scope=scope)
    p.require_object_authority(conn, args["object_kind"], args["object_id"], owner_ref=owner_ref, scope=scope, authority=authority, host_map=host_map)
    row = conn.execute("SELECT " + ",".join(RELATION_FIELDS) + " FROM case_relations "
                       "WHERE case_id=? AND object_kind=? AND object_id=? AND relation_type=? AND source_ref IS ? "
                       "ORDER BY created_at,relation_id LIMIT 1",
                       (args["case_id"], args["object_kind"], args["object_id"], args["relation_type"],
                        args["source_ref"])).fetchone()
    if row is not None:
        relation = dict(zip(RELATION_FIELDS, row))
    else:
        relation = p.insert_case_relation(conn, args, now, relation_id=uuid.uuid4().hex,
                                         owner_ref=owner_ref, scope=scope, authority=authority, host_map=host_map)
    return {"applied": True, "reason": None, "relation": relation}


def get_case_relations(conn, case_id, *, owner_ref, scope):
    """Read typed links only after resolving the Case's actual scoped authority.

    Returns Case-authorized metadata, including target identifiers and source refs,
    even if target access is revoked, in created_at/relation_id order.
    A stored relation records a link, not ongoing permission to consume its target:
    the consuming domain must refresh target authority before reading/deriving.
    """
    p.require_object_authority(conn, "case", case_id, owner_ref=owner_ref, scope=scope)
    rows = conn.execute("SELECT " + ",".join(RELATION_FIELDS) + " FROM case_relations WHERE case_id=? "
                        "ORDER BY created_at,relation_id", (case_id,)).fetchall()
    return [dict(zip(RELATION_FIELDS, row)) for row in rows]


def read_case_material(conn, case_id, object_kind, object_id, *, owner_ref, scope,
                       authority, host_map, read_target):
    """Read a linked target through a trusted host callback under the grant lock.

    Host owns map and callback, resolving the exact mapped material; neither is
    supplied by a model. Association and metadata do not grant read access.
    """
    from .material_authority import MaterialAuthority
    if object_kind not in ('material', 'evidence') or not isinstance(authority, MaterialAuthority):
        _abort('authority_unavailable')
    with authority._fence(), authority.lock:
        p.require_object_authority(conn, 'case', case_id, owner_ref=owner_ref, scope=scope)
        if not conn.execute('SELECT 1 FROM case_relations WHERE case_id=? AND object_kind=? AND object_id=?',
                            (case_id, object_kind, object_id)).fetchone():
            _abort('not_found')
        mapped = p.require_object_authority(conn, object_kind, object_id, owner_ref=owner_ref, scope=scope,
                                            authority=authority, host_map=host_map)
        value = read_target(deepcopy(mapped['material']))
        if host_map.get((object_kind, object_id)) != mapped:
            _abort('authority_unavailable')
        p.require_object_authority(conn, object_kind, object_id, owner_ref=owner_ref, scope=scope,
                                   authority=authority, host_map={(object_kind, object_id): mapped})
        return value


def admin_phase_context_args(case_id, phase, *, source_ref, expected_version, request_key):
    """Pure U adapter builder for existing context.upsert_context, no writes.

    subject_key='case:<case_id>:admin_phase', domain='admin_phase', summary=<enum>,
    lifecycle='active', source='hermes', source_ref=<nonblank evidence locator>.
    Version 0 explicitly fences creation; a positive strict integer fences updates.
    U supplies trusted request_key and passes actual host binding separately to
    upsert_context and link_case_object. Use returned context_id, never a guessed
    ID. The relation type is admin_phase. Caller checks the context receipt; in
    a multi-effect command, a refusal must become CommandAbort. Existing context
    replay semantics remain unchanged; this builder is not an atomic phase tool.
    """
    c._nonblank(case_id, "case_id")
    c._require(phase in ADMIN_PHASES, "unsupported admin phase")
    c._nonblank(source_ref, "source_ref")
    c._require(type(expected_version) is int and expected_version >= 0,
               "context expected_version must be a nonnegative strict integer")
    c.validate_request_key(request_key)
    return {"subject_key": "case:" + case_id + ":admin_phase", "domain": "admin_phase", "summary": phase,
            "lifecycle": "active", "source": "hermes", "source_ref": source_ref,
            "expected_version": expected_version, "request_key": request_key}


COMMANDS = {"record_case": record_case, "update_case": update_case}
