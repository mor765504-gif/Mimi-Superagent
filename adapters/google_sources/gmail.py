"""Gmail -> source events. Read-only: nothing is marked read, labelled, drafted or sent.

Two kinds, both keyed so a re-run with nothing new is a duplicate:
  email        an inbox message from the last few days (headers, snippet, labels). When
               its labels change (read, archived, starred) Core keeps the new version.
  sent_thread  a thread the user wrote in during the last two weeks, with whether the
               last message is still the user's own: that is mail waiting for a reply.

Bodies are not read; the snippet Google already computes is enough for a summary.
"""
from __future__ import annotations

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


def email_envelope(message, observed_at):
    headers = _headers(message)
    payload = {
        "thread_id": message.get("threadId"),
        "from": _person(headers.get("from")),
        "subject": headers.get("subject") or "",
        "snippet": (message.get("snippet") or "")[:SNIPPET_CHARS],
        "labels": sorted(l for l in message.get("labelIds") or [] if l in KEPT_LABELS),
    }
    return contracts.make_envelope("gmail", message["id"], "email", payload, observed_at,
                                   occurred_at=_when(message))


def sent_thread_envelope(thread, observed_at):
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
    return contracts.make_envelope("gmail", "thread:" + thread["id"], "sent_thread", payload, observed_at,
                                   occurred_at=payload["last_at"])


def _metadata(headers):
    return [("format", "metadata")] + [("metadataHeaders", h) for h in headers]


def newest_message(thread):
    """Select by Gmail receipt time, independent of thread response ordering."""
    return max(thread.get("messages") or [], key=lambda m: int(m.get("internalDate") or 0), default=None)


def read(api, observed_at):
    """-> envelopes for recent inbox mail and recent threads the user wrote in."""
    envelopes = []
    listed = api.fetch(API + "/messages", {"q": INBOX_QUERY, "maxResults": INBOX_LIMIT})
    for ref in listed.get("messages") or []:
        message = api.fetch(API + "/messages/" + ref["id"], _metadata(("From", "Subject", "Date")))
        envelopes.append(email_envelope(message, observed_at))
    listed = api.fetch(API + "/threads", {"q": SENT_QUERY, "maxResults": SENT_LIMIT})
    for ref in listed.get("threads") or []:
        thread = api.fetch(API + "/threads/" + ref["id"], _metadata(("From", "To", "Subject")))
        envelope = sent_thread_envelope(thread, observed_at)
        if envelope is not None:
            envelopes.append(envelope)
    return envelopes
