"""The proposal contract between the analyzer, the confirm card and the Core writes.

The model's output is never trusted as-is. normalize() checks the shape, clips what is
too long, and enforces the rules that matter most regardless of what the model said:
  - anything tentative, hypothetical, a suggestion or an example is never recommended;
  - an event without a concrete start and end is never recommended (it cannot be written);
  - ignore is never recommended;
  - at most MAX_PROPOSALS survive: recommended ones first, each group ordered
    deadline/commitment > waiting > state change > stable decision > optional context.
The resulting set is bound to its snapshot by proposal_set_hash, which a confirmation
must present unchanged.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

TYPES = ("context_update", "task", "waiting", "event", "ignore")
EXPLICITNESS = ("explicit_fact", "explicit_decision", "explicit_commitment", "explicit_waiting",
                "tentative", "hypothetical", "suggestion", "example")
IMPORTANCE = ("high", "medium", "low")
LIFECYCLES = ("stable", "active", "temporary")
MAX_PROPOSALS = 8
MAX_EVIDENCE = 200
MAX_TITLE = 80
MAX_SUMMARY = 300
MIN_RECOMMEND_CONFIDENCE = 0.6
SLUG = re.compile(r"^[a-z0-9][a-z0-9_]{1,59}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ProposalSchemaError(ValueError):
    pass


def _text(value, limit):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _aware(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.isoformat() if dt.tzinfo else None


def _date_or_aware(value):
    if value in (None, ""):
        return None
    value = str(value).strip()
    return value if DATE.match(value) else _aware(value)


def _slug(value, title):
    slug = re.sub(r"[^a-z0-9_]+", "_", str(value or "").lower()).strip("_")[:60]
    if SLUG.match(slug):
        return slug
    return "ctx_" + hashlib.sha256(title.encode("utf-8")).hexdigest()[:10]


def _priority(p):
    if p["type"] == "ignore":
        return 9
    if p["type"] == "event" or (p["type"] == "task" and p.get("due")):
        return 1
    if p["type"] == "waiting":
        return 2
    if p["type"] == "context_update" and p["importance"] == "high" and p.get("lifecycle") != "stable":
        return 3
    if p["type"] == "context_update" and p.get("lifecycle") == "stable":
        return 4
    return 5


def _one(raw):
    if not isinstance(raw, dict):
        raise ProposalSchemaError("a proposal is not an object")
    ptype = raw.get("type")
    if ptype not in TYPES:
        raise ProposalSchemaError("type %r is not one of %s" % (ptype, TYPES))
    explicitness = raw.get("explicitness")
    if explicitness not in EXPLICITNESS:
        raise ProposalSchemaError("explicitness %r is not one of %s" % (explicitness, EXPLICITNESS))
    title = _text(raw.get("title"), MAX_TITLE)
    if not title:
        raise ProposalSchemaError("a proposal has no title")
    try:
        confidence = min(1.0, max(0.0, float(raw.get("confidence"))))
    except (TypeError, ValueError):
        raise ProposalSchemaError("confidence is not a number") from None
    importance = raw.get("importance") if raw.get("importance") in IMPORTANCE else "medium"
    p = {"type": ptype, "title": title, "summary": _text(raw.get("summary"), MAX_SUMMARY) or title,
         "importance": importance, "explicitness": explicitness, "confidence": round(confidence, 2),
         "evidence": _text(raw.get("evidence"), MAX_EVIDENCE), "reason": _text(raw.get("reason"), 120),
         "applicable": ptype != "ignore", "blocked_by": None}
    if ptype == "context_update":
        p["subject_key"] = _slug(raw.get("subject_key"), title)
        p["lifecycle"] = raw.get("lifecycle") if raw.get("lifecycle") in LIFECYCLES else "active"
        p["domain"] = _text(raw.get("domain"), 20) or None
    elif ptype == "task":
        p["due"] = _date_or_aware(raw.get("due"))
    elif ptype == "waiting":
        p["counterparty"] = _text(raw.get("counterparty"), 40) or None
        p["expect_by"] = _date_or_aware(raw.get("expect_by"))
    elif ptype == "event":
        p["starts_at"], p["ends_at"] = _aware(raw.get("starts_at")), _aware(raw.get("ends_at"))
        if not (p["starts_at"] and p["ends_at"] and
                datetime.fromisoformat(p["starts_at"]) < datetime.fromisoformat(p["ends_at"])):
            p["applicable"], p["blocked_by"] = False, "no_concrete_time"
    recommended = raw.get("recommended") is True
    if not explicitness.startswith("explicit_"):
        recommended = False  # "考虑/可能/如果/举例/建议" never enter state on the model's say-so
    if not p["applicable"] or confidence < MIN_RECOMMEND_CONFIDENCE:
        recommended = False
    p["recommended"] = recommended
    return p


def normalize(raw, snapshot_id, content_sha256):
    """Model output -> the proposal set, or ProposalSchemaError describing what is wrong."""
    if not isinstance(raw, dict) or not isinstance(raw.get("proposals"), list):
        raise ProposalSchemaError('the reply must be {"proposals": [...]}')
    proposals = [_one(item) for item in raw["proposals"]]
    # recommended first, so the cap drops what the user would not have been offered anyway
    proposals.sort(key=lambda p: (not p["recommended"], _priority(p), -p["confidence"]))
    dropped = max(0, len(proposals) - MAX_PROPOSALS)
    proposals = proposals[:MAX_PROPOSALS]
    for i, p in enumerate(proposals, 1):
        p["proposal_id"] = "p%d" % i
    body = {"schema_version": 1, "snapshot_id": snapshot_id, "content_sha256": content_sha256,
            "proposals": proposals, "dropped_count": dropped}
    body["proposal_set_hash"] = proposal_set_hash(body)
    return body


def proposal_set_hash(body):
    canonical = {k: body[k] for k in ("schema_version", "snapshot_id", "content_sha256", "proposals")}
    return "sha256:" + hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":")).encode("utf-8")).hexdigest()


def request_key(snapshot_id, proposal_id):
    return "share-intake:%s:%s" % (snapshot_id, proposal_id)


def core_write(p, snapshot_id):
    """proposal -> (Core tool name, args). Only for applicable, non-ignore proposals."""
    key = request_key(snapshot_id, p["proposal_id"])
    if p["type"] == "context_update":
        return "upsert_context", {"subject_key": p["subject_key"], "summary": p["summary"], "domain": p["domain"],
                                  "lifecycle": p["lifecycle"], "importance": p["importance"],
                                  "source": "share_intake", "source_ref": snapshot_id, "request_key": key}
    if p["type"] == "task":
        return "record_task", {"title": p["title"], "due": p["due"], "notes": p["summary"],
                               "origin": "share_intake", "request_key": key}
    if p["type"] == "waiting":
        return "record_waiting", {"subject": p["title"], "counterparty": p["counterparty"],
                                  "expect_by": p["expect_by"], "notes": p["summary"],
                                  "origin": "share_intake", "request_key": key}
    if p["type"] == "event":
        return "record_event", {"title": p["title"], "starts_at": p["starts_at"], "ends_at": p["ends_at"],
                                "kind": "FIXED", "notes": p["summary"], "request_key": key}
    raise ValueError("proposal type %r is not written to Core" % p["type"])
