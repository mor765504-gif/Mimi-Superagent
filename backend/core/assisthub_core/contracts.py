"""Frozen Lean Core shared contracts (controller-owned).

Lanes import these; they do not define a second public interface. Changing a
field here is a controller decision and bumps CONTRACT_VERSION.

stdlib only, Python >= 3.9.
"""
import hashlib
import json
import math
import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime

CONTRACT_VERSION = "1.0"
SCHEMA_VERSION = 42  # SQLite canonical schema; ordered deltas recorded in schema_meta

# ---- production config keys (values live outside Git) ----------------------
CONFIG_KEYS = {
    "ASSISTHUB_MCP_BINDING_REF": "Private host-issued current invocation reference; never model or browser context.",
    "ASSISTHUB_MAIL_BINDINGS_FILE": "Optional absolute private host-owned JSON file of finite mail producer grants; absence grants nothing; never model/caller authority.",
    "DEFAULT_P34_KEY_FILE": "Private default host service-key file; not model input.",
    "ASSISTHUB_CORE_HOST_SOCKET": "Optional owner-only socket for trusted learning ingestion and skill releases.",
    "ASSISTHUB_CORE_MEMORY_CONFIG": "Optional absolute host-owned JSON file of trusted memory selector grants; never model input.",
    "ASSISTHUB_MEMORY_ADOPT_CURRENT": "Host-only explicit adoption of an original trusted existing database without Memory controls; set to 1 for adoption, then remove; never a restore repair flag.",
    "ASSISTHUB_MEMORY_AUTHORITY_PATH": "Optional absolute host-owned external Memory authority file for a reconciled successor; never model input or snapshot authority.",
    "ASSISTHUB_BAILIAN_ENV": "Host-owned Bailian binding/credential file path; secret contents never enter model arguments or Git.",
    "ASSISTHUB_MULTIMODAL_HOST": "Root-managed multimodal host projection (owner, chat, blob root, free-quota attestation); no secrets.",
    "ASSISTHUB_MM_WAIT_SECONDS": "Host-set in-call wait (seconds) for long-audio transcription before returning job_ref; no secrets.",
    "ASSISTHUB_BLOB_ROOT": "Host-owned private blob root for capability adapters; never model arguments.",
    "ASSISTHUB_CAPABILITY_HOST_FACTORY": "Deployment-owned module:callable supplying trusted capability context; never model arguments.",
    "ASSISTHUB_CHAT_ID": "Host-bound capability delivery chat; never model arguments.",
    "ASSISTHUB_OUTPUT_ROOT": "Host-owned capability artifact output root; never model arguments.",
    "ASSISTHUB_OWNER_REF": "Host-bound authenticated capability owner reference; never model arguments.",
    "ASSISTHUB_TASK_REF": "Host-bound capability task reference; never model arguments.",
    **{prefix + suffix: description for prefix in ("FRUGAL", "SECRETARY", "SCHOOL", "DEFAULT")
       for suffix, description in (("_OWNER_ID", "Core-bound identity; never model arguments."),
                                   ("_CHAT_ID", "Core-bound resource delivery chat; never model arguments."))},
    "ASSISTHUB_DB_PATH": "Local-disk path of the single SQLite file (never a network share).",
    "ASSISTHUB_BLOB_DIR": "Private blob directory; files addressed by sha256.",
    "ASSISTHUB_MATERIAL_STAGING_DIR": "Host-owned staging directory for adopting verified material into private blobs.",
    "ASSISTHUB_MATERIAL_MAX_BYTES": "Maximum bytes allowed when adopting a staged material file.",
    "ASSISTHUB_SPOOL_DIR": "Adapter durable spool root; one subdirectory per source.",
    "ASSISTHUB_CORE_SOCKET": "Unix socket of the single-writer Core process.",
    "ASSISTHUB_FEISHU_ALLOWLIST": "Comma-separated Feishu open_ids allowed to DM the bot.",
    "ASSISTHUB_WECOM_OWNER_USERID": "Single host-configured WeCom owner userid allowed in dm only; empty denies all; group chats always denied. Never model/caller authority.",
    "ASSISTHUB_WECOM_CHAT_ID": "Host-configured WeCom DM chat id for the owner's trusted p34 binding; required when ASSISTHUB_WECOM_OWNER_USERID is set. Never model/caller authority.",
    "ASSISTHUB_LEGACY_API_BASE": "Transition only: existing assisthub-api base URL for read-through tools.",
    "ASSISTHUB_LEGACY_API_TOKEN": "Transition only: bearer token for the legacy API (secret; never in Git).",
    "ASSISTHUB_MCP_FIXTURES": "Tests/offline only: canned tool responses; must never be set in production.",
    "ASSISTHUB_GCAL_CALENDAR_ID": "Google Calendar id of the dedicated secretary calendar (projection target).",
    "ASSISTHUB_GCAL_IDENTITY": "Optional private host-owned JSON identity declaration bound to current Google credentials, account, calendar and restore target; never recovered from backup state or model input.",
    "ASSISTHUB_GCAL_CREDENTIALS": "Path to the Google authorized-user JSON for the projection (secret file; never in Git).",
    "ASSISTHUB_AI_DAILY_CHAT_ID": "Lark chat the AI日报 app posts the daily AI digest to.",
    "ASSISTHUB_AI_DAILY_STATE": "AI日报 state file (what was already sent; no secrets).",
    "ASSISTHUB_AI_DAILY_FEED_FILE": "Optional local feed file for the AI日报 run instead of fetching.",
    "ASSISTHUB_MAIL_STATE": "Gmail watcher state file: last history id and mail already read by the model (no secrets).",
    "ASSISTHUB_GMAIL_READ_CREDENTIALS": "Path to the Google authorized-user JSON Core uses for get_email_thread; tokens are narrowed to gmail.readonly (secret file, Core user only; never in Git).",
    "ASSISTHUB_GOOGLE_CREDENTIALS": "Path to the Google authorized-user JSON for the Gmail/Drive readers; defaults to ASSISTHUB_GCAL_CREDENTIALS (secret file; never in Git).",
    "ASSISTHUB_GCAL_STATE": "Google Calendar projection state file (mapping, etags, drift; no secrets).",
    "ASSISTHUB_LARK_STATUS_CHAT_ID": "Lark chat_id of the private chat that receives status cards.",
    "ASSISTHUB_LARK_STATUS_STATE": "Lark status adapter state file (current-card reference, delivery log; no secrets).",
    "ASSISTHUB_NOTIFY_BACKEND": "Notification backend selector: lark or wecom; does not contain credentials.",
    "ASSISTHUB_NOTIFY_LARK_OWNER_CHAT_ID": "Lark owner chat_id for the shared notification factory.",
    "ASSISTHUB_WECOM_OUTBOX": "Local WeCom notification outbox spool root; never contains bot credentials.",
    "ASSISTHUB_WECOM_GROUP_WEBHOOK_URL": "Private WeCom group webhook URL (secret; value stays outside Git).",
    "ASSISTHUB_AI_DAILY_BACKEND": "AI daily notification backend selector: lark or wecom.",
    "ASSISTHUB_AI_DAILY_WECOM_FORMAT": "AI daily WeCom payload format selector; contains no credentials.",
    "ASSISTHUB_SEARCH_MEDIA_TOOLS": "Host-controlled toggle enabling media discovery/resolution tools on the search_evidence MCP server; no secrets.",
}

# ---- sources ---------------------------------------------------------------
SOURCES = ("whatsapp", "moodle", "attendance", "gmail", "drive", "zotero",
           "calendar", "manual", "ops", "hermes")


class ContractError(ValueError):
    pass


def _require(cond, msg):
    if not cond:
        raise ContractError(msg)


@dataclass(frozen=True, init=False)
class CommandRefusal:
    """Host-created typed business refusal for the outer writer transaction.

    ``CommandRefusal(reason: str, details: dict | None = None)`` preserves the
    existing applied=False receipt convention. Details cannot override applied
    or reason; copies isolate caller input and returned receipts. Reasons remain
    lane-owned. Details must describe a refusal, not claim speculative writes
    survived rollback. This is an internal type, never a model binding or tool.
    """
    reason: str
    _details: dict = field(repr=False)

    def __init__(self, reason, details=None):
        _require(isinstance(reason, str) and bool(reason.strip()), "refusal reason required")
        details = {} if details is None else details
        _require(isinstance(details, dict), "refusal details must be an object")
        _require(not {"applied", "reason"}.intersection(details),
                 "refusal details cannot override applied or reason")
        object.__setattr__(self, "reason", reason)
        object.__setattr__(self, "_details", deepcopy(details))

    def to_receipt(self):
        """Return a fresh applied=False receipt, only after outer rollback."""
        return {"applied": False, "reason": self.reason, **deepcopy(self._details)}


class CommandAbort(Exception):
    """Abort Store.command with a CommandRefusal; Store rolls back before return.

    ``CommandAbort(refusal: CommandRefusal)`` is the stable lane integration
    seam for multi-effect refusal. Raise it inside the existing outer command
    transaction. It never begins/commits a transaction or registers an evaluator.
    """

    def __init__(self, refusal):
        _require(isinstance(refusal, CommandRefusal), "CommandAbort requires CommandRefusal")
        self.refusal = refusal
        super().__init__(refusal.reason)


def _is_aware_iso(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is not None
    except ValueError:
        return False


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(payload):
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


# ---- ingest envelope -------------------------------------------------------
ENVELOPE_FIELDS = ("contract_version", "source", "source_event_id", "idempotency_key",
                   "kind", "content_hash", "occurred_at", "observed_at", "payload",
                   "blob_refs")


def idempotency_key(source, source_event_id):
    return "%s:%s" % (source, source_event_id)


def make_envelope(source, source_event_id, kind, payload, observed_at,
                  occurred_at=None, blob_refs=()):
    env = {
        "contract_version": CONTRACT_VERSION,
        "source": source,
        "source_event_id": str(source_event_id),
        "idempotency_key": idempotency_key(source, source_event_id),
        "kind": kind,
        "content_hash": content_hash(payload),
        "occurred_at": occurred_at,  # null when unknown; never substitute observed_at
        "observed_at": observed_at,
        "payload": payload,
        "blob_refs": list(blob_refs),
    }
    validate_envelope(env)
    return env


def validate_envelope(env):
    _require(isinstance(env, dict), "envelope must be an object")
    _require(set(env) == set(ENVELOPE_FIELDS),
             "envelope fields mismatch: %s" % sorted(set(env) ^ set(ENVELOPE_FIELDS)))
    _require(env["contract_version"] == CONTRACT_VERSION, "unsupported contract_version")
    _require(env["source"] in SOURCES, "unknown source %r" % env["source"])
    _require(isinstance(env["source_event_id"], str) and env["source_event_id"], "source_event_id required")
    _require(env["idempotency_key"] == idempotency_key(env["source"], env["source_event_id"]),
             "idempotency_key must be source:source_event_id")
    _require(isinstance(env["kind"], str) and env["kind"], "kind required")
    _require(isinstance(env["payload"], dict), "payload must be an object")
    _require(env["content_hash"] == content_hash(env["payload"]), "content_hash mismatch")
    payload = env["payload"]
    if isinstance(payload, dict):
        if "snapshot_hash" in payload:
            _require(isinstance(payload["snapshot_hash"], str) and
                     re.fullmatch(r"sha256:[0-9a-f]{64}", payload["snapshot_hash"]),
                     "snapshot_hash must be a content sha256")
        if "observed_at" in payload:
            _require(_is_aware_iso(payload["observed_at"]), "payload observed_at must be tz-aware ISO-8601")
        if "snapshot_hash" in payload or "observed_at" in payload:
            _require(payload.get('attempt_id') is None or isinstance(payload['attempt_id'], str),
                     'attempt_id must be a string or null')
    _require(_is_aware_iso(env["observed_at"]), "observed_at must be tz-aware ISO-8601")
    _require(env["occurred_at"] is None or _is_aware_iso(env["occurred_at"]),
             "occurred_at must be null or tz-aware ISO-8601")
    for ref in env["blob_refs"]:
        _require(isinstance(ref, dict) and set(ref) == {"sha256", "media_type", "bytes"},
                 "blob_ref must be {sha256, media_type, bytes}")
    return env


# ---- ingest receipt --------------------------------------------------------
RECEIPT_STATUSES = ("accepted", "duplicate", "conflict", "rejected")
RECEIPT_FIELDS = ("receipt_id", "idempotency_key", "status", "content_hash", "recorded_at", "detail")
# accepted  : new event durably committed          -> adapter may drop spool entry
# duplicate : same key, same hash already committed -> adapter may drop spool entry
# conflict  : same key, different hash; stored as a new version for review -> may drop
# rejected  : failed validation; nothing stored     -> adapter keeps entry in dead-letter
SPOOL_RELEASABLE = ("accepted", "duplicate", "conflict")


def validate_receipt(r):
    _require(set(r) == set(RECEIPT_FIELDS), "receipt fields mismatch")
    _require(r["status"] in RECEIPT_STATUSES, "bad receipt status")
    _require(r["status"] == "rejected" or bool(r["receipt_id"]), "receipt_id required unless rejected")
    return r


# ---- named tool response envelope ------------------------------------------
# empty       : source healthy and covered, genuinely nothing
# unknown     : cannot tell (stale probe, processing pending, coverage gap)
# unavailable : tool/backing store failed; must never be rendered as "nothing"
TOOL_STATUSES = ("ok", "empty", "unknown", "unavailable")
TOOL_FIELDS = ("tool", "contract_version", "status", "as_of", "freshness_s",
               "coverage_gaps", "pending_count", "data", "evidence", "error")
# Only this optional tool-response field selects 1.1. Source ingress, ping and
# the shared CONTRACT_VERSION stay 1.0; capability/v1 retains its eight statuses.
TOOL_RESPONSE_VERSION = "1.1"
CAPABILITY_OUTCOMES = ("ok", "partial", "empty", "unavailable",
                       "needs_authorization", "running", "failed", "unknown")
_NO_CAPABILITY_OUTCOME = object()

NAMED_TOOLS = {
    "get_task_tracking": "P0", "reopen_task": "P0", "manage_event_tracking": "P0",
    "get_subscriptions": "P0", "record_subscription": "P0",
    "record_subscription_observation": "P0", "manage_subscription_reminder": "P1",
    # Profile adapters own orchestration/ingress; envelope registration does not
    # expose host persistence, approval, publisher or raw content on default MCP.
    "research_public": "P0", "inspect_github": "P0", "get_research_result": "P0",
    "find_ebooks": "P0", "get_ebook_request": "P0", "acquire_ebook": "P0", "deliver_ebook": "P1",
    "enroll_learning_book": "P0", "study_book": "P0", "get_learning_progress": "P0",
    "query_learned_material": "P0", "manage_learning": "P0",
    "find_travel_promotions": "P0",
    # Envelope validation only: flight adapter exposes these; Core default tools do not.
    "compare_flights":"P0", "verify_flight_offer":"P0", "import_travel_offer":"P0",
    "manage_flight_watch":"P0", "get_flight_comparison":"P0",
    # read
    "get_brief": "P0", "get_schedule": "P0", "get_tasks": "P0", "get_waiting": "P0",
    "get_attendance": "P0", "get_source_health": "P0", "get_system_overview": "P0",
    "get_ai_cost": "P0", "get_evidence": "P0", "get_actions": "P0", "get_inbox": "P0", "get_context": "P0",
    "get_email_thread": "P0", "get_moodle_assignments": "P0",
    # Adapter MCP is the sole Hermes surface for these five tools.
    "search_moodle": "P0", "read_moodle": "P0", "get_moodle_assignment_bundle": "P0",
    "get_moodle_changes": "P0", "export_moodle_materials": "P1",
    "get_cases": "P0", "record_case": "P0", "update_case": "P0",
    # internal commands
    "record_task": "P0", "reschedule_task": "P1", "confirm_event": "P0",
    "record_waiting": "P0", "update_waiting": "P0",
    "record_event": "P0", "cancel_event": "P0", "plan_schedule": "P0", "move_day_plan": "P0",
    "complete_task": "P0", "snooze": "P0", "correct_fact": "P0",
    # controlled external actions (level comes from the staged action itself)
    "stage_action": "P0", "approve_action": "P2", "execute_approved_action": "P2",
    "cancel_action": "P0", "sync_source_tasks": "P0", "sync_source_events": "P0", "sync_timetable": "P0",
    "sync_email_items": "P0", "reconcile_mail": "P0",
    "update_task": "P0",
    "upsert_context": "P1", "close_context": "P1", "withdraw_context": "P1",
}


def make_tool_response(tool, status, as_of, data=None, freshness_s=None,
                       coverage_gaps=(), pending_count=0, evidence=(), error=None, *,
                       capability_outcome=_NO_CAPABILITY_OUTCOME):
    resp = {
        "tool": tool, "contract_version": CONTRACT_VERSION, "status": status,
        "as_of": as_of, "freshness_s": freshness_s, "coverage_gaps": list(coverage_gaps),
        "pending_count": pending_count, "data": data, "evidence": list(evidence), "error": error,
    }
    if capability_outcome is not _NO_CAPABILITY_OUTCOME:
        resp["capability_outcome"] = capability_outcome
        resp["contract_version"] = TOOL_RESPONSE_VERSION
    validate_tool_response(resp)
    return resp


def validate_tool_response(r):
    _require(isinstance(r, dict), "tool response must be an object")
    has_outcome = "capability_outcome" in r
    fields = set(TOOL_FIELDS) | ({"capability_outcome"} if has_outcome else set())
    _require(set(r) == fields, "tool response fields mismatch")
    version = TOOL_RESPONSE_VERSION if has_outcome else CONTRACT_VERSION
    _require(r["contract_version"] == version, "unsupported tool response contract_version")
    if has_outcome:
        _require(isinstance(r["capability_outcome"], str) and
                 r["capability_outcome"] in CAPABILITY_OUTCOMES, "bad capability_outcome")
    _require(r["tool"] in NAMED_TOOLS, "unregistered tool %r" % r["tool"])
    _require(r["status"] in TOOL_STATUSES, "bad tool status")
    _require(_is_aware_iso(r["as_of"]), "as_of must be tz-aware ISO-8601")
    _require(isinstance(r["pending_count"], int) and r["pending_count"] >= 0, "pending_count >= 0")
    if r["status"] == "unavailable":
        _require(r["data"] is None and r["error"], "unavailable carries error and no data")
    if r["status"] == "empty":
        _require(not r["coverage_gaps"], "empty is not allowed with coverage gaps; use unknown")
    return r


# ---- permissions -----------------------------------------------------------
PERMISSION_LEVELS = {
    "P0": "internal state; auto after identity/source/scope/version checks",
    "P1": "personal projection; auto-update authorised own resources with readback",
    "P2": "external expression/submission; explicit approval or narrow standing permission",
    "P3": "high risk; per-action human confirmation, never covered by standing permission",
}


def approval_satisfies(level, approval):
    """approval: None or {"kind": "explicit"|"standing", "binding_hash": str}."""
    if level in ("P0", "P1"):
        return True
    if not approval:
        return False
    if level == "P3":
        return approval.get("kind") == "explicit"
    return approval.get("kind") in ("explicit", "standing")


# ---- usage / cost ledger ---------------------------------------------------
COST_STATUSES = ("known", "estimated", "unknown")
USAGE_FIELDS = ("attempt_id", "subsystem", "provider", "requested_model", "response_model",
                "billing_mode", "request_id", "started_at", "input_tokens",
                "cached_input_tokens", "output_tokens", "cost_usd", "cost_status",
                "pricing_version", "raw_usage")
BILLING_MODES = ("api", "subscription", "free", "unknown")


def validate_usage_tokens(u):
    """Validate nonnegative measured/estimated token counts."""
    for name in ("input_tokens", "cached_input_tokens", "output_tokens"):
        value = u[name]
        _require(value is None or (type(value) is int and value >= 0),
                 name + " must be a nonnegative integer or NULL")
    cached, total = u["cached_input_tokens"], u["input_tokens"]
    _require(cached is None or total is None or cached <= total,
             "cached_input_tokens exceeds input_tokens")


def validate_usage(u):
    _require(set(u) == set(USAGE_FIELDS), "usage fields mismatch")
    _require(bool(u["attempt_id"]) and bool(u["subsystem"]) and bool(u["provider"]), "attempt/subsystem/provider required")
    validate_usage_tokens(u)
    _require(u["billing_mode"] in BILLING_MODES, "bad billing_mode")
    _require(u["cost_status"] in COST_STATUSES, "bad cost_status")
    _require(_is_aware_iso(u["started_at"]), "started_at must be tz-aware ISO-8601")
    if u["cost_status"] == "unknown":
        _require(u["cost_usd"] is None, "unknown cost must be NULL, never 0")
    else:
        cost = u["cost_usd"]
        _require(type(cost) in (int, float) and cost >= 0 and
                 (type(cost) is int or math.isfinite(cost)) and u["pricing_version"],
                 "known/estimated cost needs finite nonnegative cost_usd and pricing_version")
    return u


# ---- component health observations (schema v2, reuses ops probe vocabulary) --
# One row per component (e.g. "whatsapp-collector", "spool:moodle"). source is a
# contracts.SOURCES name or None for infra components (host, core, drain).
HEALTH_VALUES = ("healthy", "degraded", "failed", "unknown", "not_applicable")
HEALTH_FIELDS = ("component_id", "source", "health", "reason_code", "summary", "observed_at")


def validate_health_observation(o):
    _require(isinstance(o, dict) and set(o) == set(HEALTH_FIELDS), "health observation fields mismatch")
    _require(isinstance(o["component_id"], str) and o["component_id"], "component_id required")
    _require(o["source"] is None or o["source"] in SOURCES, "unknown source %r" % o["source"])
    _require(o["health"] in HEALTH_VALUES, "bad health %r" % o["health"])
    _require(_is_aware_iso(o["observed_at"]), "observed_at must be tz-aware ISO-8601")
    return o


# ---- D10 internal Case / interpretation structure (not named commands) -----
CASE_LIFECYCLES = ("open", "closed")
RELATION_OBJECT_KINDS = ("task", "waiting", "event", "context", "material", "evidence")
EXPECTED_OBJECT_KINDS = ("task", "waiting", "event", "context", "case")
INTERPRETATION_EFFECT_TYPES = ("record_task", "complete_task", "record_waiting", "update_waiting",
                               "record_event", "update_case", "link_case", "reschedule_task")
CASE_FIELDS = ("kind", "subject", "lifecycle", "outcome")
MAX_CASE_SUBJECT = 500  # Existing bounded context-summary convention.
MODEL_AUTHORITY_FIELDS = frozenset({"owner_ref", "scope", "request_key"})


def _nonblank(value, name, limit=None):
    _require(isinstance(value, str) and bool(value.strip()), name + " must be nonblank text")
    _require(limit is None or len(value) <= limit, name + " exceeds bound")
    return value


def _positive_version(value):
    _require(type(value) is int and value > 0, "version must be a positive strict integer")
    return value


def _identifier(value, name):
    _require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", value),
             name + " must be an extensible lowercase identifier")
    return value


def validate_case_kind(value):
    """D10 extensible label; never a command selector or authority grant."""
    return _identifier(value, "case_kind")


def validate_case_lifecycle(value):
    _require(value in CASE_LIFECYCLES, "case_lifecycle must be open or closed")
    return value


def validate_case_outcome(value):
    return None if value is None else _identifier(value, "case_outcome")


def validate_relation_type(value):
    return _identifier(value, "relation_type")


def _case_field(name, value):
    if name == "subject":
        _nonblank(value, name)
        return _nonblank(" ".join(value.split()), name, MAX_CASE_SUBJECT)
    return {"kind": validate_case_kind, "lifecycle": validate_case_lifecycle,
            "outcome": validate_case_outcome}[name](value)


def validate_case(args):
    """Validate exactly kind/subject/lifecycle/outcome; return normalized copy.

    Row identity, version, timestamps and binding are host/persistence fields.
    No implicit lifecycle/outcome policy; callers supply all four fields.
    """
    _require(isinstance(args, dict) and set(args) == set(CASE_FIELDS), "Case fields mismatch")
    return {name: _case_field(name, args[name]) for name in CASE_FIELDS}


def validate_case_relation(args):
    """Pure five-field link structure; actual object authority needs a resolver.

    Exactly case_id/object_kind/object_id/relation_type/source_ref. The last is
    null or a nonblank locator, not an authority grant. material/evidence are
    structurally valid but unavailable for persistence until a real resolver.
    """
    fields = {"case_id", "object_kind", "object_id", "relation_type", "source_ref"}
    _require(isinstance(args, dict) and set(args) == fields, "Case relation fields mismatch")
    _nonblank(args["case_id"], "case_id")
    _nonblank(args["object_id"], "object_id")
    _require(args["object_kind"] in RELATION_OBJECT_KINDS, "unsupported relation object_kind")
    validate_relation_type(args["relation_type"])
    if args["source_ref"] is not None:
        _nonblank(args["source_ref"], "source_ref")
    return dict(args)


def validate_host_binding(owner_ref, scope):
    """Internal, explicit trusted arguments; never deserialize from model args."""
    return _nonblank(owner_ref, "owner_ref"), _nonblank(scope, "scope")


def validate_request_key(value):
    return _nonblank(value, "request_key", 256)


def validate_proposal_hash(value):
    _require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value),
             "proposal_hash must be lowercase 64 hex characters")
    return value


def _json_structure(value, *, reject_authority=False):
    """Require JSON values with string keys and finite numbers, recursively."""
    if isinstance(value, dict):
        _require(all(isinstance(k, str) for k in value), "JSON object keys must be text")
        if reject_authority:
            _require(not MODEL_AUTHORITY_FIELDS.intersection(value), "model authority/child key rejected")
        for item in value.values():
            _json_structure(item, reject_authority=reject_authority)
    elif isinstance(value, list):
        for item in value:
            _json_structure(item, reject_authority=reject_authority)
    else:
        _require(value is None or type(value) in (str, bool, int, float), "non-JSON value")
    try:
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, UnicodeError, TypeError) as exc:
        raise ContractError("invalid JSON value") from exc


def validate_interpretation_effect(effect):
    """D10 exactly {type,args}. Business arguments, including due, are S-owned.

    reschedule_task is the existing narrow due-change command, not arbitrary task
    mutation. Its business args/preconditions remain with S and tasks.py. No
    dynamic commands, external effects, model binding or child request_key.
    """
    _require(isinstance(effect, dict) and set(effect) == {"type", "args"}, "effect fields mismatch")
    _require(effect["type"] in INTERPRETATION_EFFECT_TYPES, "unsupported effect type")
    _require(isinstance(effect["args"], dict), "effect args must be an object")
    _json_structure(effect["args"], reject_authority=True)
    return deepcopy(effect)


def _interpretation_structure(proposal):
    fields = {"request_key", "proposal_hash", "observation_refs", "expected_versions", "effects"}
    _require(isinstance(proposal, dict) and set(proposal) == fields, "proposal fields mismatch")
    validate_request_key(proposal["request_key"])
    validate_proposal_hash(proposal["proposal_hash"])
    refs, versions, effects = (proposal[k] for k in ("observation_refs", "expected_versions", "effects"))
    for values, lower, upper in ((refs, 1, 128), (versions, 0, 128), (effects, 1, 64)):
        _require(isinstance(values, list) and lower <= len(values) <= upper, "proposal list bound violated")
    for ref in refs:
        _require(isinstance(ref, dict) and set(ref) == {"source", "idempotency_key", "version", "content_hash"},
                 "observation ref fields mismatch")
        _require(ref["source"] in SOURCES, "unknown observation source")
        _nonblank(ref["idempotency_key"], "observation key")
        _positive_version(ref["version"])
        _require(isinstance(ref["content_hash"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", ref["content_hash"]),
                 "observation content_hash must be sha256:hex")
    seen = set()
    for version in versions:
        _require(isinstance(version, dict) and set(version) == {"object_kind", "object_id", "version"},
                 "expected version fields mismatch")
        _require(version["object_kind"] in EXPECTED_OBJECT_KINDS, "unsupported expected object_kind")
        _nonblank(version["object_id"], "expected object_id")
        _positive_version(version["version"])
        pair = (version["object_kind"], version["object_id"])
        _require(pair not in seen, "duplicate expected object version")
        seen.add(pair)
    for effect in effects:
        validate_interpretation_effect(effect)
    _json_structure(proposal)
    return proposal


def canonical_interpretation_intent(proposal):
    """D10 hash body: sorted refs/versions, ordered effects, no key/hash/binding.

    Structural validation only here permits the producer to compute a new hash.
    Sorting uses the shared canonical JSON of each record as its stable key.
    """
    _interpretation_structure(proposal)
    return {"observation_refs": sorted(deepcopy(proposal["observation_refs"]), key=canonical_json),
            "expected_versions": sorted(deepcopy(proposal["expected_versions"]), key=canonical_json),
            "effects": deepcopy(proposal["effects"])}


def interpretation_proposal_hash(proposal):
    """Return lowercase SHA-256 of the canonical D10 intent, without prefix."""
    return hashlib.sha256(canonical_json(canonical_interpretation_intent(proposal)).encode("utf-8")).hexdigest()


def validate_interpretation_proposal(proposal):
    """Validate D10 structure and recomputed hash; actual sources/CAS are S-owned."""
    expected_hash = interpretation_proposal_hash(proposal)
    _require(proposal["proposal_hash"] == expected_hash, "proposal_hash mismatch")
    return deepcopy(proposal)


def case_request_hash(command, args):
    """Canonical finite Case command intent, including update target/CAS.

    record_case requires explicit kind/subject/lifecycle/outcome/request_key.
    update_case requires case_id/expected_version/request_key and one or more
    Case fields. Omitted patch fields stay omitted. Key is validated but excluded
    from hash; receipt scope/key provides its binding. No business command runs.
    """
    _require(command in ("record_case", "update_case"), "unsupported Case command")
    _require(isinstance(args, dict), "Case args must be an object")
    validate_request_key(args.get("request_key"))
    if command == "record_case":
        _require(set(args) == set(CASE_FIELDS) | {"request_key"}, "record_case fields mismatch")
        intent = validate_case({k: args[k] for k in CASE_FIELDS})
    else:
        required = {"case_id", "expected_version", "request_key"}
        _require(required <= set(args) <= required | set(CASE_FIELDS), "update_case fields mismatch")
        _require(bool(set(args).intersection(CASE_FIELDS)), "Case update requires changed fields")
        intent = {"case_id": _nonblank(args["case_id"], "case_id"),
                  "expected_version": _positive_version(args["expected_version"])}
        intent.update({name: _case_field(name, args[name]) for name in CASE_FIELDS if name in args})
    return hashlib.sha256(canonical_json({"command": command, "args": intent}).encode("utf-8")).hexdigest()


def derived_child_request_key(request_key, effect_index, *, owner_ref, scope):
    """Canonical S child key, bound to host scope, parent key and ordered index."""
    validate_request_key(request_key)
    validate_host_binding(owner_ref, scope)
    _require(type(effect_index) is int and 0 <= effect_index < 64, "effect_index outside D10 bound")
    identity = {"owner_ref": owner_ref, "scope": scope, "request_key": request_key, "effect_index": effect_index}
    return "interpretation-child:" + hashlib.sha256(canonical_json(identity).encode("utf-8")).hexdigest()
