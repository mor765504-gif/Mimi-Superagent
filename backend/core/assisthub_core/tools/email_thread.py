"""get_email_thread: read whole Gmail threads on demand. Read-only.

Gmail bodies are not stored in Core (the readers keep only Google's snippet), so this
tool asks Gmail directly. It only ever sends GET requests (the transport refuses any
other method except the token POST). The access token is narrowed to the Gmail scope
alone: Google only narrows to a scope that was granted, and the stored consent has
gmail.modify, not gmail.readonly, so API-level read-only needs a re-consent that adds
gmail.readonly (then set TOKEN_SCOPE to it).

Credentials: ``ASSISTHUB_GMAIL_READ_CREDENTIALS``, an authorized-user JSON readable only
by Core's service user.
"""
from __future__ import annotations

import base64
import html
import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from ..contracts import make_tool_response

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TOKEN_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
BODY_CHARS = 6000
TOTAL_CHARS = 40000
MAX_THREADS = 5
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def urllib_http(method, url, headers, body, timeout_s):
    assert method in ("GET", "POST")  # POST only for the token endpoint
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc


class ReadOnlyGmail:
    def __init__(self, credentials, http=urllib_http, timeout_s=15.0, clock=time.monotonic):
        for key in ("client_id", "client_secret", "refresh_token"):
            if not credentials.get(key):
                raise ValueError("credentials missing %s" % key)
        self._creds, self._http, self._timeout_s, self._clock = credentials, http, timeout_s, clock
        self._token, self._expires = None, 0.0

    def _access_token(self):
        if self._token and self._clock() < self._expires:
            return self._token
        body = urlencode({"client_id": self._creds["client_id"], "client_secret": self._creds["client_secret"],
                          "refresh_token": self._creds["refresh_token"], "grant_type": "refresh_token",
                          "scope": TOKEN_SCOPE}).encode()
        status, raw = self._http("POST", self._creds.get("token_uri") or TOKEN_URL,
                                 {"Content-Type": "application/x-www-form-urlencoded"}, body, self._timeout_s)
        data = json.loads(raw or b"{}")
        if status != 200 or "access_token" not in data:
            raise PermissionError("token refresh failed (%s)" % data.get("error", status))  # never echo the body
        self._token = data["access_token"]
        self._expires = self._clock() + max(60, int(data.get("expires_in", 3600)) - 120)
        return self._token

    def get(self, path, query=None):
        url = API + path + ("?" + urlencode(query) if query else "")
        status, raw = self._http("GET", url, {"Authorization": "Bearer " + self._access_token()}, None,
                                 self._timeout_s)
        if status == 404:
            raise LookupError("not found")
        if status != 200:
            raise RuntimeError("gmail http %d" % status)
        return json.loads(raw or b"{}")


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _strip_html(text):
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def body_and_attachments(payload):
    plain, rich, attachments = [], [], []

    def walk(part):
        mime, body = part.get("mimeType", ""), part.get("body") or {}
        if part.get("filename"):
            attachments.append(part["filename"])
        elif mime == "text/plain" and body.get("data"):
            plain.append(_decode(body["data"]))
        elif mime == "text/html" and body.get("data"):
            rich.append(_strip_html(_decode(body["data"])))
        for child in part.get("parts") or []:
            walk(child)

    walk(payload or {})
    return ("\n".join(plain) if plain else "\n".join(rich)).strip(), attachments


def _headers(message):
    return {h.get("name", "").lower(): h.get("value", "") for h in (message.get("payload") or {}).get("headers") or []}


def _sent_at(message, headers):
    try:
        return parsedate_to_datetime(headers["date"]).isoformat()  # keeps the sender's offset
    except (KeyError, TypeError, ValueError):
        millis = message.get("internalDate")
        return datetime.fromtimestamp(int(millis) / 1000, timezone.utc).isoformat() if millis else None


def shape_message(message, budget):
    headers = _headers(message)
    text, attachments = body_and_attachments(message.get("payload"))
    limit = max(0, min(BODY_CHARS, budget))
    return {"message_id": message.get("id"), "thread_id": message.get("threadId"),
            "from": headers.get("from"), "to": headers.get("to"), "cc": headers.get("cc") or None,
            "subject": headers.get("subject"), "sent_at": _sent_at(message, headers),
            "received_at": (datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc).isoformat()
                            if message.get("internalDate") else None),
            "body_text": text[:limit], "body_truncated": len(text) > limit, "attachments": attachments}


def search_query(args):
    parts = []
    person = (args.get("counterpart") or "").strip()
    if person:
        parts.append("(from:%s OR to:%s)" % (person, person))
    keyword = (args.get("keyword") or "").strip()
    if keyword:
        parts.append('"%s"' % keyword.replace('"', " ") if " " in keyword else keyword)
    for key, op in (("after", "after"), ("before", "before")):
        value = (args.get(key) or "").strip()
        if value:
            if not DATE.match(value):
                raise ValueError("%s must be YYYY-MM-DD" % key)
            parts.append("%s:%s" % (op, value.replace("-", "/")))
    return " ".join(parts)


def get_email_thread(args, gmail, now):
    """args: thread_id, or counterpart / keyword with optional after / before (YYYY-MM-DD)."""
    args = args or {}
    as_of = now.isoformat()
    thread_id = (args.get("thread_id") or "").strip()
    if thread_id:
        ids = [thread_id]
        query = None
    else:
        try:
            query = search_query(args)
        except ValueError as exc:
            return make_tool_response("get_email_thread", "unavailable", as_of, error="bad_args: %s" % exc)
        if not query:
            return make_tool_response("get_email_thread", "unavailable", as_of,
                                      error="bad_args: give thread_id, or counterpart and/or keyword")
        limit = max(1, min(int(args.get("max_threads") or 3), MAX_THREADS))
        listed = gmail.get("/threads", {"q": query, "maxResults": limit})
        ids = [t["id"] for t in listed.get("threads") or []]
    threads, budget = [], TOTAL_CHARS
    for tid in ids:
        try:
            thread = gmail.get("/threads/" + quote(tid, safe=""), {"format": "full"})
        except LookupError:
            continue
        messages = []
        for message in thread.get("messages") or []:
            shaped = shape_message(message, budget)
            budget -= len(shaped["body_text"])
            messages.append(shaped)
        threads.append({"thread_id": thread.get("id"), "subject": messages[0]["subject"] if messages else None,
                        "message_count": len(messages), "messages": messages})
    gaps = ["bodies cut at %d characters in total" % TOTAL_CHARS] if budget <= 0 else []
    return make_tool_response("get_email_thread", "ok" if threads else "empty", as_of,
                              data={"query": query, "threads": threads}, coverage_gaps=gaps)
