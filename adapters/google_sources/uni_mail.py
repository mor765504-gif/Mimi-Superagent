"""University mail -> schedule items, with a model reading the body.

Only mail from university senders is read in full (Monash addresses and the teaching
platforms that send on its behalf). The model returns dated items; this module checks
every one of them and drops what it cannot trust: a time without an offset, a deadline
without a date, an item with nothing quoted from the mail to back it.

Items (all times ISO-8601 with offset; Monash Malaysia, so +08:00 unless the mail says
otherwise):
  deadline      a submission, quiz close or registration cut-off     -> due_at
  event         a class, test, meeting, consultation with a time      -> starts_at, ends_at
  change        a moved class, room change, extended deadline        -> the new time
  cancellation  something that no longer happens                      -> the time it was at
Core applies deadlines and events; changes and cancellations are only shown to the user.
"""
from __future__ import annotations

import base64
import html
import re
from datetime import datetime

from assisthub_core import contracts

UNI_SENDER_SUFFIXES = ("monash.edu", "edstem.org", "echo360.org", "echo360.net.au", "turnitin.com",
                       "gradescope.com", "instructure.com")
BODY_CHARS = 6000
KINDS = ("deadline", "event", "change", "cancellation")
FOR_USER = ("yes", "no", "unsure")
MAX_ITEMS = 10

SYSTEM = """You read one university email for a Monash University Malaysia student and list every
dated thing in it that belongs in the student's schedule. Reply with a JSON object:
{"items": [{"kind": "deadline|event|change|cancellation", "title": str, "course": str|null,
  "due_at": str|null, "starts_at": str|null, "ends_at": str|null, "location": str|null,
  "for_user": "yes|no|unsure", "confidence": number, "evidence": str}]}
Rules:
- deadline: something must be submitted/done by a time (assignment, quiz close, registration). Use due_at.
- event: something happening at a time (class, test, exam, meeting, consultation, webinar). Use starts_at and ends_at.
- change: a time/room that moved or a deadline that was extended; give the NEW time.
- cancellation: something that will no longer happen; give the time it was at.
- Every time is ISO-8601 WITH an offset. Times without a zone are Malaysia time (+08:00). Resolve
  relative dates ("this Friday", "next week") from the email's received date. If there is no day, or
  you would be guessing, leave the item out.
- course: the unit code (e.g. MGW3681) when the mail names one.
- for_user: "no" when it is clearly for another tutorial group or cohort than the student's classes
  listed below, "unsure" when you cannot tell.
- evidence: the exact sentence from the email that states the time, at most 200 characters.
- Leave out newsletters, marketing, generic reminders without a specific time, and past items.
- {"items": []} is a correct answer for most emails."""


def is_university(address):
    address = (address or "").lower()
    domain = address.rsplit("@", 1)[-1]
    return any(domain == s or domain.endswith("." + s) for s in UNI_SENDER_SUFFIXES)


def sender_query(days):
    return "newer_than:%dd -in:sent -in:chats (%s)" % (days, " OR ".join("from:" + s for s in UNI_SENDER_SUFFIXES))


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _strip_html(text):
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", text)
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


def message_text(message, limit=BODY_CHARS):
    """Plain text of a Gmail message in format=full: text/plain if there is one, else the
    HTML with tags removed. Whitespace squeezed, cut to ``limit``."""
    plain, rich = [], []

    def walk(part):
        mime, data = part.get("mimeType", ""), (part.get("body") or {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(_strip_html(_decode(data)))
        for child in part.get("parts") or []:
            walk(child)

    walk(message.get("payload") or {})
    text = "\n".join(plain) if plain else "\n".join(rich)
    text = re.sub(r"[ \t\r\f\v\u00a0\u200b]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:limit]


def _aware(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.isoformat() if dt.tzinfo else None


def clean_items(raw):
    """The model's items, keeping only what can be trusted as stated."""
    items = []
    for item in (raw or {}).get("items") or []:
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            continue
        title = str(item.get("title") or "").strip()[:200]
        evidence = str(item.get("evidence") or "").strip()[:200]
        if not title or not evidence:
            continue
        due, start, end = _aware(item.get("due_at")), _aware(item.get("starts_at")), _aware(item.get("ends_at"))
        if item["kind"] == "deadline" and not due:
            continue
        if item["kind"] in ("event", "change", "cancellation") and not (start or due):
            continue
        if start and end and end <= start:
            end = None
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence"))))
        except (TypeError, ValueError):
            confidence = 0.0
        course = item.get("course")
        items.append({"kind": item["kind"], "title": title,
                      "course": str(course).strip().upper()[:20] if course else None,
                      "due_at": due, "starts_at": start, "ends_at": end,
                      "location": (str(item["location"]).strip()[:120] if item.get("location") else None),
                      "for_user": item.get("for_user") if item.get("for_user") in FOR_USER else "unsure",
                      "confidence": round(confidence, 2), "evidence": evidence})
    return items[:MAX_ITEMS]


def prompt(meta, text, my_classes):
    classes = "; ".join(my_classes) if my_classes else "unknown"
    return ("Student's classes: %s\nReceived: %s\nFrom: %s\nSubject: %s\n\n%s"
            % (classes, meta["received_at"], meta["from"], meta["subject"], text))


def extract_envelope(message, meta, items, model, observed_at):
    payload = {"subject": meta["subject"], "from": meta["from"], "received_at": meta["received_at"],
               "model": model, "items": items}
    return contracts.make_envelope("gmail", message["id"], "email_extract", payload, observed_at,
                                   occurred_at=meta["received_at"])
