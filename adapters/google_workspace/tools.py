"""The Google tools Hermes calls. Every read goes to Google live, over the whole account
the user authorized: nothing is limited to a sender, a label or a time window unless the
query says so.

Writes are few and deliberate: a draft, labels (read/unread, archive, star), and sending
a draft, which refuses unless the user has just said to send it.
"""
from __future__ import annotations

import base64
import io
import re
import subprocess
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import quote

from ..google_sources.uni_mail import _strip_html, message_text

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
DRIVE = "https://www.googleapis.com/drive/v3/files"
CALENDAR = "https://www.googleapis.com/calendar/v3"
LOCAL_TZ = timezone(timedelta(hours=8))
READ_CHARS = 40000
THREAD_MESSAGE_CHARS = 12000
SEARCH_LIMIT = 50
LABELS_ALLOWED = ("UNREAD", "INBOX", "STARRED", "IMPORTANT")
SUMMARY_HEADERS = ("From", "To", "Cc", "Subject", "Date")


def _headers(message):
    return {h.get("name", "").lower(): h.get("value", "") for h in (message.get("payload") or {}).get("headers") or []}


def _local(millis):
    if not millis:
        return None
    return datetime.fromtimestamp(int(millis) / 1000, timezone.utc).astimezone(LOCAL_TZ).isoformat()


def _attachments(message):
    found = []

    def walk(part):
        if part.get("filename"):
            found.append({"filename": part["filename"], "mime_type": part.get("mimeType"),
                          "size": (part.get("body") or {}).get("size")})
        for child in part.get("parts") or []:
            walk(child)
    walk(message.get("payload") or {})
    return found


def _summary(message):
    h = _headers(message)
    return {"id": message["id"], "thread_id": message.get("threadId"), "date": _local(message.get("internalDate")),
            "from": h.get("from"), "to": h.get("to"), "cc": h.get("cc") or None, "subject": h.get("subject"),
            "snippet": message.get("snippet"), "labels": message.get("labelIds") or []}


# ---- Gmail ------------------------------------------------------------------
def gmail_search(api, query="", max_results=20, page_token=None):
    """Gmail search syntax, over the whole mailbox (e.g. 'cuhk', 'from:yonsei.ac.kr after:2026/07/01')."""
    params = {"q": query or "", "maxResults": max(1, min(int(max_results or 20), SEARCH_LIMIT))}
    if page_token:
        params["pageToken"] = page_token
    listed = api.fetch(GMAIL + "/messages", params)
    metadata = [("format", "metadata")] + [("metadataHeaders", h) for h in SUMMARY_HEADERS]
    messages = [_summary(api.fetch(GMAIL + "/messages/" + ref["id"], metadata))
                for ref in listed.get("messages") or []]
    return {"query": query, "messages": messages, "next_page_token": listed.get("nextPageToken"),
            "result_size_estimate": listed.get("resultSizeEstimate")}


def gmail_read(api, message_id):
    message = api.fetch(GMAIL + "/messages/" + message_id, {"format": "full"})
    body = message_text(message, limit=READ_CHARS)
    return dict(_summary(message), body=body, truncated=len(body) >= READ_CHARS,
                attachments=_attachments(message))


def gmail_thread(api, thread_id):
    thread = api.fetch(GMAIL + "/threads/" + thread_id, {"format": "full"})
    return {"thread_id": thread_id, "messages": [
        dict(_summary(m), body=message_text(m, limit=THREAD_MESSAGE_CHARS), attachments=_attachments(m))
        for m in thread.get("messages") or []]}


def _find_part(part, filename):
    if part.get("filename") == filename:
        return part
    for child in part.get("parts") or []:
        found = _find_part(child, filename)
        if found:
            return found
    return None


def gmail_attachment(api, message_id, filename):
    """The text of one attachment (PDF, Word, text, calendar invite...). Looked up by file
    name, because Gmail's attachment ids change between reads."""
    message = api.fetch(GMAIL + "/messages/" + message_id, {"format": "full"})
    part = _find_part(message.get("payload") or {}, filename)
    if part is None:
        return {"error": "no attachment named %r" % filename, "attachments": _attachments(message)}
    body = part.get("body") or {}
    data = body.get("data")
    if not data and body.get("attachmentId"):
        data = api.fetch(GMAIL + "/messages/%s/attachments/%s" % (message_id, body["attachmentId"])).get("data")
    raw = base64.urlsafe_b64decode((data or "") + "=" * (-len(data or "") % 4))
    return dict(to_text(raw, part.get("mimeType"), filename), filename=filename)


def gmail_draft(api, to, subject, body, cc=None, reply_to_message_id=None):
    msg = EmailMessage()
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    thread_id = None
    if reply_to_message_id:
        original = api.fetch(GMAIL + "/messages/" + reply_to_message_id,
                             [("format", "metadata"), ("metadataHeaders", "Message-ID"),
                              ("metadataHeaders", "References"), ("metadataHeaders", "Subject")])
        h = _headers(original)
        thread_id = original.get("threadId")
        if h.get("message-id"):
            msg["In-Reply-To"] = h["message-id"]
            msg["References"] = (h.get("references", "") + " " + h["message-id"]).strip()
        subject = subject or ("Re: " + h.get("subject", ""))
    msg["Subject"] = subject or ""
    msg.set_content(body or "")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    payload = {"message": {"raw": raw}}
    if thread_id:
        payload["message"]["threadId"] = thread_id
    draft = api.post(GMAIL + "/drafts", payload)
    return {"draft_id": draft.get("id"), "to": to, "cc": cc, "subject": msg["Subject"], "sent": False,
            "note": "draft only; nothing was sent"}


def gmail_send_draft(api, draft_id, user_confirmed=False):
    if user_confirmed is not True:
        return {"sent": False, "reason": "needs_user_confirmation",
                "note": "show the user the draft and send only after they say to send it"}
    sent = api.post(GMAIL + "/drafts/send", {"id": draft_id})
    return {"sent": True, "message_id": sent.get("id"), "thread_id": sent.get("threadId")}


def gmail_modify(api, message_ids, add_labels=(), remove_labels=()):
    """Mark read/unread, archive (remove INBOX), star. Nothing is deleted."""
    bad = [l for l in list(add_labels or []) + list(remove_labels or []) if l not in LABELS_ALLOWED]
    if bad:
        return {"applied": False, "reason": "labels not allowed: %s" % bad, "allowed": LABELS_ALLOWED}
    api.post(GMAIL + "/messages/batchModify", {"ids": list(message_ids), "addLabelIds": list(add_labels or []),
                                              "removeLabelIds": list(remove_labels or [])})
    return {"applied": True, "count": len(message_ids)}


# ---- documents to text --------------------------------------------------------
def _pdf_text(raw):
    try:
        done = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def _docx_text(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError):
        return None
    return _strip_html(re.sub(r"</w:p>", "\n", xml))


def to_text(raw, mime_type, name=""):
    mime, name = (mime_type or "").lower(), (name or "").lower()
    if mime == "application/pdf" or name.endswith(".pdf"):
        text = _pdf_text(raw)
    elif "wordprocessingml" in mime or name.endswith(".docx"):
        text = _docx_text(raw)
    elif mime == "text/html" or name.endswith((".htm", ".html")):
        text = _strip_html(raw.decode("utf-8", "replace"))
    elif mime.startswith("text/") or name.endswith((".txt", ".csv", ".ics", ".md", ".json")):
        text = raw.decode("utf-8", "replace")
    else:
        text = None
    if text is None:
        return {"text": None, "size": len(raw), "mime_type": mime_type, "note": "no text could be extracted"}
    text = re.sub(r"[ \t ]+", " ", text).strip()
    return {"text": text[:READ_CHARS], "truncated": len(text) > READ_CHARS, "size": len(raw),
            "mime_type": mime_type}


# ---- Drive ------------------------------------------------------------------
DRIVE_FIELDS = ("nextPageToken,files(id,name,mimeType,modifiedTime,size,webViewLink,"
                "owners(displayName,emailAddress),lastModifyingUser(displayName))")
EXPORTS = {"application/vnd.google-apps.document": "text/plain",
           "application/vnd.google-apps.presentation": "text/plain",
           "application/vnd.google-apps.spreadsheet": "text/csv"}


def _drive_query(query):
    query = (query or "").strip()
    if re.search(r"\b(contains|in parents|mimeType|modifiedTime|trashed)\b|=", query):
        return query  # already Drive query syntax
    escaped = query.replace("\\", "\\\\").replace("'", "\\'")
    base = "trashed = false"
    return "(name contains '%s' or fullText contains '%s') and %s" % (escaped, escaped, base) if query else base


def drive_search(api, query="", max_results=20, page_token=None):
    q = _drive_query(query)
    params = {"q": q, "pageSize": max(1, min(int(max_results or 20), SEARCH_LIMIT)), "fields": DRIVE_FIELDS,
              "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "corpora": "allDrives"}
    if "fullText" not in q:
        params["orderBy"] = "modifiedTime desc"
    if page_token:
        params["pageToken"] = page_token
    listed = api.fetch(DRIVE, params)
    return {"query": q, "files": listed.get("files") or [], "next_page_token": listed.get("nextPageToken")}


def drive_read(api, file_id):
    meta = api.fetch(DRIVE + "/" + file_id, {"fields": "id,name,mimeType,modifiedTime,size,webViewLink",
                                             "supportsAllDrives": "true"})
    mime = meta.get("mimeType", "")
    if mime in EXPORTS:
        raw = api.fetch_raw(DRIVE + "/%s/export" % file_id, {"mimeType": EXPORTS[mime]})
        content = to_text(raw, EXPORTS[mime], meta.get("name"))
    elif mime.startswith("application/vnd.google-apps"):
        content = {"text": None, "note": "this Google file type has no text export"}
    else:
        raw = api.fetch_raw(DRIVE + "/" + file_id, {"alt": "media", "supportsAllDrives": "true"})
        content = to_text(raw, mime, meta.get("name"))
    return dict(meta, **content)


# ---- Calendar -----------------------------------------------------------------
def calendar_events(api, time_min=None, time_max=None, query=None, max_results=100):
    """Events on every calendar the user has, between time_min and time_max (default: now
    to 30 days ahead), each marked with its calendar."""
    now = datetime.now(timezone.utc)
    time_min = time_min or now.isoformat()
    time_max = time_max or (now + timedelta(days=30)).isoformat()
    calendars = api.fetch(CALENDAR + "/users/me/calendarList").get("items") or []
    events = []
    for cal in calendars:
        params = {"timeMin": time_min, "timeMax": time_max, "singleEvents": "true", "orderBy": "startTime",
                  "maxResults": min(int(max_results or 100), 250)}
        if query:
            params["q"] = query
        for e in api.fetch(CALENDAR + "/calendars/%s/events" % quote(cal["id"], safe=""), params).get("items") or []:
            start, end = e.get("start") or {}, e.get("end") or {}
            events.append({"calendar": cal.get("summaryOverride") or cal.get("summary"), "title": e.get("summary"),
                           "start": start.get("dateTime") or start.get("date"),
                           "end": end.get("dateTime") or end.get("date"), "location": e.get("location"),
                           "description": (e.get("description") or "")[:2000] or None, "link": e.get("htmlLink")})
    events.sort(key=lambda e: e["start"] or "")
    return {"time_min": time_min, "time_max": time_max, "calendars": [c.get("summary") for c in calendars],
            "events": events[: int(max_results or 100)]}
