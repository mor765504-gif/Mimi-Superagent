"""Gmail -> source events. Read-only: nothing is marked read, labelled, drafted or sent.

Two kinds, both keyed so a re-run with nothing new is a duplicate:
  email        an inbox message from the last few days (headers, snippet, labels). When
               its labels change (read, archived, starred) Core keeps the new version.
  sent_thread  a thread the user wrote in during the last two weeks, with whether the
               last message is still the user's own: that is mail waiting for a reply.

Bodies are not read; the snippet Google already computes is enough for a summary.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from email.utils import parseaddr

from assisthub_core import contracts

API = "https://gmail.googleapis.com/gmail/v1/users/me"
INBOX_QUERY = "in:inbox newer_than:3d"
SENT_QUERY = "in:sent newer_than:14d"
INBOX_LIMIT = 50
SENT_LIMIT = 30
SNIPPET_CHARS = 200
KEPT_LABELS = ("INBOX", "UNREAD", "IMPORTANT", "STARRED", "CATEGORY_PERSONAL", "CATEGORY_SOCIAL",
               "CATEGORY_PROMOTIONS", "CATEGORY_UPDATES", "CATEGORY_FORUMS")


def _headers(message):
    return {h.get("name", "").lower(): h.get("value", "") for h in (message.get("payload") or {}).get("headers") or []}


def _when(message):
    millis = message.get("internalDate")
    if not millis:
        return None
    return datetime.fromtimestamp(int(millis) / 1000, timezone.utc).isoformat()


def _person(value):
    name, address = parseaddr(value or "")
    return {"name": name or None, "address": address.lower() or None}


def email_envelope(message, observed_at, *, account_ref=None):
    headers = _headers(message)
    payload = {
        "thread_id": message.get("threadId"),
        "from": _person(headers.get("from")),
        "subject": headers.get("subject") or "",
        "snippet": (message.get("snippet") or "")[:SNIPPET_CHARS],
        "labels": sorted(l for l in message.get("labelIds") or [] if l in KEPT_LABELS),
    }
    return contracts.make_envelope("gmail", source_identity(message["id"], "email", account_ref=account_ref),
                                   "email", payload, observed_at, occurred_at=_when(message))


def sent_thread_envelope(thread, observed_at, *, account_ref=None):
    messages = thread.get("messages") or []
    if not messages:
        return None
    mine = [m for m in messages if "SENT" in (m.get("labelIds") or [])]
    if not mine:
        return None
    last = messages[-1]
    first_headers = _headers(messages[0])
    payload = {
        "subject": first_headers.get("subject") or "",
        "to": _person(_headers(mine[-1]).get("to")),
        "last_from_me": "SENT" in (last.get("labelIds") or []),
        "last_at": _when(last),
        "messages": len(messages),
    }
    return contracts.make_envelope("gmail", source_identity(thread["id"], "sent_thread", account_ref=account_ref),
                                   "sent_thread", payload, observed_at, occurred_at=payload["last_at"])


def _metadata(headers):
    return [("format", "metadata")] + [("metadataHeaders", h) for h in headers]


def newest_message(thread):
    """Select by Gmail receipt time, independent of thread response ordering."""
    return max(thread.get("messages") or [], key=lambda m: int(m.get("internalDate") or 0), default=None)


def read(api, observed_at, *, account_ref=None):
    """-> envelopes for recent inbox mail and recent threads the user wrote in."""
    if account_ref is None:
        # Actual authenticated Gmail profile, never a model/account guess.
        account_ref = normalize_account(api.fetch(API + "/profile").get("emailAddress"))
    envelopes = []
    listed = api.fetch(API + "/messages", {"q": INBOX_QUERY, "maxResults": INBOX_LIMIT})
    for ref in listed.get("messages") or []:
        message = api.fetch(API + "/messages/" + ref["id"], _metadata(("From", "Subject", "Date")))
        envelopes.append(email_envelope(message, observed_at, account_ref=account_ref))
    listed = api.fetch(API + "/threads", {"q": SENT_QUERY, "maxResults": SENT_LIMIT})
    for ref in listed.get("threads") or []:
        thread = api.fetch(API + "/threads/" + ref["id"], _metadata(("From", "To", "Subject")))
        envelope = sent_thread_envelope(thread, observed_at, account_ref=account_ref)
        if envelope is not None:
            envelopes.append(envelope)
    return envelopes


def normalize_account(account_ref):
    contracts._nonblank(account_ref, "host account_ref")
    return account_ref.strip().lower()


def source_identity(native_id, kind, *, account_ref=None):
    """Account AND kind namespace; omission preserves explicit legacy builders.

    New production read/watch paths always supply the trusted authenticated
    mailbox. Legacy rows remain readable and are never rewritten in place.
    """
    contracts._nonblank(native_id, "Gmail native ID")
    prefixes = {"email": "message:", "sent_thread": "thread:", "email_extract": "extract:", "email_semantic": "semantic:"}
    contracts._require(kind in prefixes, "unsupported Gmail observation kind")
    if account_ref is None:
        return "thread:" + native_id if kind == "sent_thread" else native_id
    account = normalize_account(account_ref)
    namespace = hashlib.sha256(account.encode("utf-8")).hexdigest()
    return "account:" + namespace + ":" + prefixes[kind] + native_id


def bind_envelope(envelope, *, account_ref):
    """Host-only compatibility wrapper for the existing uni_mail builder."""
    contracts.validate_envelope(envelope)
    contracts._require(envelope["source"] == "gmail", "not a Gmail envelope")
    return contracts.make_envelope("gmail", source_identity(envelope["source_event_id"], envelope["kind"], account_ref=account_ref),
        envelope["kind"], envelope["payload"], envelope["observed_at"], occurred_at=envelope["occurred_at"], blob_refs=envelope["blob_refs"])


def semantic_observation_envelope(message, thread, observed_at, *, account_ref, admin_candidate=None):
    """Bind full message/thread identity without storing private full bodies.

    Stored MIME/thread hashes cover the exact full content seen by the producer.
    Evidence/coverage live in its review checkpoint; no speculative new table.
    """
    payload = dict(email_envelope(message, observed_at, account_ref=account_ref)["payload"],
                   body_hash=contracts.content_hash(message.get("payload") or {}),
                   thread_hash=contracts.content_hash(thread))
    if admin_candidate is not None:
        coverage = admin_candidate["coverage"]
        contracts._require(set(coverage) == {"complete", "thread_complete", "attachments_complete", "scope_resolved"}
                           and all(type(v) is bool for v in coverage.values()), "invalid_admin_envelope_coverage")
        payload["coverage"] = coverage.copy()
        payload["coverage_gaps"] = sorted(k for k, complete in coverage.items() if not complete)
        payload["unresolved"] = list(admin_candidate["unresolved"])
        fact = admin_candidate["admin_observation"]
        if fact is not None:
            contracts._require(not payload["coverage_gaps"] and not payload["unresolved"], "unresolved_admin_fact")
            contracts._json_structure(fact, reject_authority=True)
            payload["admin_observation"] = fact.copy()
        payload["admin_evidence"] = admin_candidate["evidence"]
    return contracts.make_envelope("gmail", source_identity(message["id"], "email_semantic", account_ref=account_ref),
        "email_semantic", payload, observed_at, occurred_at=_when(message))
