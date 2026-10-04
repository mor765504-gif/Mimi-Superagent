"""Frozen Lean Core shared contracts (controller-owned).

Lanes import these; they do not define a second public interface. Changing a
field here is a controller decision and bumps CONTRACT_VERSION.

stdlib only, Python >= 3.9.
"""
import hashlib
import json
import re
from datetime import datetime

CONTRACT_VERSION = "1.0"
SCHEMA_VERSION = 18  # SQLite canonical schema; ordered deltas recorded in schema_meta

# ---- production config keys (values live outside Git) ----------------------
CONFIG_KEYS = {
    "DEFAULT_P34_KEY_FILE": "Private default host service-key file; not model input.",
    "ASSISTHUB_CORE_HOST_SOCKET": "Optional owner-only socket for trusted learning ingestion and skill releases.",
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
    "ASSISTHUB_LEGACY_API_BASE": "Transition only: existing assisthub-api base URL for read-through tools.",
    "ASSISTHUB_LEGACY_API_TOKEN": "Transition only: bearer token for the legacy API (secret; never in Git).",
    "ASSISTHUB_MCP_FIXTURES": "Tests/offline only: canned tool responses; must never be set in production.",
    "ASSISTHUB_GCAL_CALENDAR_ID": "Google Calendar id of the dedicated secretary calendar (projection target).",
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
}

# ---- sources ---------------------------------------------------------------
SOURCES = ("whatsapp", "moodle", "attendance", "gmail", "drive", "zotero",
           "calendar", "manual", "ops", "hermes")


class ContractError(ValueError):
    pass


def _require(cond, msg):
    if not cond:
        raise ContractError(msg)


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

NAMED_TOOLS = {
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
                       coverage_gaps=(), pending_count=0, evidence=(), error=None):
    resp = {
        "tool": tool, "contract_version": CONTRACT_VERSION, "status": status,
        "as_of": as_of, "freshness_s": freshness_s, "coverage_gaps": list(coverage_gaps),
        "pending_count": pending_count, "data": data, "evidence": list(evidence), "error": error,
    }
    validate_tool_response(resp)
    return resp


def validate_tool_response(r):
    _require(set(r) == set(TOOL_FIELDS), "tool response fields mismatch")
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


def validate_usage(u):
    _require(set(u) == set(USAGE_FIELDS), "usage fields mismatch")
    _require(bool(u["attempt_id"]) and bool(u["subsystem"]) and bool(u["provider"]), "attempt/subsystem/provider required")
    _require(u["billing_mode"] in BILLING_MODES, "bad billing_mode")
    _require(u["cost_status"] in COST_STATUSES, "bad cost_status")
    _require(_is_aware_iso(u["started_at"]), "started_at must be tz-aware ISO-8601")
    if u["cost_status"] == "unknown":
        _require(u["cost_usd"] is None, "unknown cost must be NULL, never 0")
    else:
        _require(isinstance(u["cost_usd"], (int, float)) and u["pricing_version"],
                 "known/estimated cost needs cost_usd and pricing_version")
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
