"""One-time Google authorization for the secretary: Calendar, Gmail and Drive.

The consent grants Calendar, Gmail (modify: read, label, draft, send; no permanent
delete) and Drive. The calendar projection itself still writes only to the dedicated
calendar it creates; the wider grant is for the Gmail and Drive readers. The client is
an Internal (University Workspace) app, so the refresh token does not expire after 7 days.

  python -m adapters.gcal_projection.auth start  --client-secret client_secret.json --pending PENDING
      prints the consent URL; keeps the PKCE verifier in PENDING (0600)
  python -m adapters.gcal_projection.auth finish --pending PENDING --out CREDENTIALS
      asks for the redirected URL WITHOUT echoing it, exchanges the code, writes the
      authorized-user JSON to CREDENTIALS (0600), creates the dedicated calendar and
      prints only its id. PENDING retains the private durable recovery receipt.
      Resume uses the same files, with --existing-calendar-id for an unknown create.

The browser lands on http://localhost:1/... which does not load; that is expected, the
address bar holds what `finish` needs. Nothing secret is ever printed.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import getpass
import hashlib
import json
import os
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

from .google import API, TOKEN_URL, CalendarClient, GoogleError, GoogleRejected, GoogleUnknown, urllib_http

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"  # what the projection needs
SCOPES = (SCOPE,
          "https://www.googleapis.com/auth/calendar",
          "https://www.googleapis.com/auth/gmail.modify",
          "https://www.googleapis.com/auth/drive")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
REDIRECT_URI = "http://localhost:1"
CALENDAR_NAME = "秘书（AssistHub）"
CALENDAR_ZONE = "Asia/Kuala_Lumpur"


def _write_private(path, data):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def _pending_lock(path):
    # Stable inode across atomic pending-file replacements, shared by start/finish.
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _fingerprint(credentials):
    keys = ("client_id", "client_secret", "refresh_token", "token_uri", "scopes")
    binding = {key: credentials.get(key) for key in keys}
    return hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()


def _check_authority(pending):
    # Only an existing explicit deadline constrains this operation.
    expires = pending.get("expires_at")
    if expires is not None and time.time() >= expires:
        raise ValueError("onboarding authority expired; receipt retained")


def _client_info(client_secret_path):
    raw = json.loads(Path(client_secret_path).read_text(encoding="utf-8"))
    info = raw.get("installed") or raw.get("web") or raw
    if not info.get("client_id") or not info.get("client_secret"):
        raise ValueError("not a Google OAuth client file")
    return {"client_id": info["client_id"], "client_secret": info["client_secret"],
            "token_uri": info.get("token_uri") or TOKEN_URL}


def start(client_secret_path, pending_path):
    client = _client_info(client_secret_path)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    with _pending_lock(pending_path):
        if Path(pending_path).exists():
            raise ValueError("pending receipt already exists; resume it or use a distinct pending path")
        now = time.time()
        _write_private(pending_path, dict(client, verifier=verifier, state=state,
                                        phase="awaiting_oauth", created_at=now,
                                        attempts=[]))
    return AUTH_URL + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": REDIRECT_URI, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state})


def _code_from(pasted, expected_state):
    pasted = pasted.strip()
    if "://" not in pasted:
        return pasted
    query = parse_qs(urlparse(pasted).query)
    if query.get("error"):
        raise ValueError("Google returned an error: %s" % query["error"][0])
    if query.get("state", [None])[0] != expected_state:
        raise ValueError("state mismatch: this URL is not from the consent link just generated")
    if not query.get("code"):
        raise ValueError("no code in the pasted URL")
    return query["code"][0]


def _exchange(pending, pending_path, out_path, pasted, http):
    if Path(out_path).exists():
        raise ValueError("credential output already exists and is not bound to this pending receipt")
    code = _code_from(pasted, pending["state"])
    body = urlencode({"code": code, "client_id": pending["client_id"],
                      "client_secret": pending["client_secret"], "redirect_uri": REDIRECT_URI,
                      "grant_type": "authorization_code", "code_verifier": pending["verifier"]}).encode()
    attempt = {"status": "unknown", "started_at": time.time()}
    pending.setdefault("exchange_attempts", []).append(attempt)
    pending["phase"] = "exchange_unknown"
    _write_private(pending_path, pending)
    try:
        _check_authority(pending)
    except ValueError:
        attempt.update(status="not_sent", reason="authority_expired")
        pending["phase"] = "oauth_rejected"
        _write_private(pending_path, pending)
        raise
    status, raw = http("POST", pending["token_uri"],
                       {"Content-Type": "application/x-www-form-urlencoded"}, body, 15.0)
    if 400 <= status < 500 and status not in (408, 409, 429):
        attempt.update(status="rejected", http_status=status)
        pending["phase"] = "oauth_rejected"
        _write_private(pending_path, pending)
        raise GoogleRejected(status, "code exchange rejected; retry finish with corrected input")
    if status != 200:
        raise GoogleUnknown("code exchange outcome unknown; receipt retained")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("refresh_token"), str) or not data["refresh_token"]:
        attempt.update(status="unusable", reason="missing_refresh_token_or_malformed_success")
        pending["phase"] = "exchange_invalid"
        _write_private(pending_path, pending)
        raise GoogleRejected(status, "OAuth success response unusable; receipt retained")
    granted = set(data.get("scope", "").split()) if isinstance(data.get("scope"), str) else set()
    credentials = {"type": "authorized_user", "client_id": pending["client_id"],
                   "client_secret": pending["client_secret"], "refresh_token": data["refresh_token"],
                   "token_uri": pending["token_uri"], "scopes": sorted(granted & set(SCOPES))}
    pending.update(credentials=credentials, credential_key=_fingerprint(credentials),
                   out_path=str(Path(out_path).resolve()))
    if SCOPE not in granted:
        attempt.update(status="unusable", reason="calendar_scope_missing")
        pending["phase"] = "exchange_invalid"
        _write_private(pending_path, pending)
        raise GoogleRejected(status, "the calendar permission was not granted; receipt retained")
    attempt["status"] = "exchanged"
    pending["phase"] = "token_exchanged"
    _write_private(pending_path, pending)


def _credentials(pending, out_path):
    if str(Path(out_path).resolve()) != pending["out_path"]:
        raise ValueError("credential output path mismatch")
    credentials = pending["credentials"]
    if (_fingerprint(credentials) != pending["credential_key"]
            or credentials["client_id"] != pending["client_id"]
            or credentials["client_secret"] != pending["client_secret"]
            or credentials["token_uri"] != pending["token_uri"]
            or SCOPE not in credentials["scopes"]):
        raise ValueError("pending credential binding mismatch")
    if Path(out_path).exists():
        stored = json.loads(Path(out_path).read_text(encoding="utf-8"))
        if _fingerprint(stored) != pending["credential_key"]:
            raise ValueError("configured credential identity/key mismatch")
        return stored
    _write_private(out_path, credentials)
    return credentials


def _resolve(client, calendar_id):
    # The checked client/refresh credential binding authenticates the same grant.
    # Read only the explicit secondary-calendar target under calendar.app.created.
    if calendar_id == "primary":
        raise ValueError("existing calendar must be a secondary calendar")
    path_id = quote(calendar_id, safe="")
    calendar = client._call("GET", "/calendars/" + path_id)
    entry = client._call("GET", "/users/me/calendarList/" + path_id)
    if (not isinstance(calendar, dict) or not isinstance(entry, dict)
            or calendar.get("id") != calendar_id or entry.get("id") != calendar_id
            or entry.get("primary") or entry.get("deleted") or entry.get("accessRole") != "owner"
            or calendar.get("summary") != CALENDAR_NAME or calendar.get("timeZone") != CALENDAR_ZONE):
        raise ValueError("existing calendar does not match the intended owned secondary calendar scope")


def finish(pending_path, out_path, pasted="", http=urllib_http, existing_calendar_id=None):
    if Path(pending_path).resolve() == Path(out_path).resolve():
        raise ValueError("pending and credential output must be distinct files")
    with _pending_lock(pending_path), _pending_lock(out_path):
        pending = json.loads(Path(pending_path).read_text(encoding="utf-8"))
        if "phase" not in pending:
            pending.update(phase="awaiting_oauth", attempts=[])
            _write_private(pending_path, pending)
        phase = pending["phase"]
        if phase in ("awaiting_oauth", "oauth_rejected"):
            if existing_calendar_id:
                raise ValueError("existing calendar resolution requires an unknown creation receipt")
            _check_authority(pending)
            _exchange(pending, pending_path, out_path, pasted, http)
        elif phase == "exchange_unknown":
            raise ValueError("OAuth exchange outcome unresolved; original receipt retained")
        elif phase == "exchange_invalid":
            raise ValueError("OAuth success response unusable; original receipt retained")
        credentials = _credentials(pending, out_path)
        phase = pending["phase"]
        if phase == "complete":
            if existing_calendar_id and existing_calendar_id != pending["calendar_id"]:
                raise ValueError("completed calendar id mismatch")
            return pending["calendar_id"]
        calendar_sent = False
        def transport(method, url, headers, body, timeout):
            nonlocal calendar_sent
            if method == "POST" and url == API + "/calendars":
                calendar_sent = True
            return http(method, url, headers, body, timeout)
        client = CalendarClient(credentials, "unused", http=transport)
        if phase == "calendar_unknown":
            if not existing_calendar_id:
                raise ValueError("calendar creation outcome unknown; supply --existing-calendar-id for verified readback")
            # Read-only reconciliation can settle a receipt after write authority expires.
            _resolve(client, existing_calendar_id)
            pending.update(phase="complete", calendar_id=existing_calendar_id,
                           resolution={"kind": "existing_calendar_readback", "at": time.time(),
                                       "original_effect": "unknown"})
            _write_private(pending_path, pending)
            return existing_calendar_id
        if existing_calendar_id:
            raise ValueError("existing calendar resolution requires an unknown creation receipt")
        _check_authority(pending)
        if phase not in ("token_exchanged", "calendar_rejected"):
            raise ValueError("unsupported onboarding phase")
        # Token refresh failures are known pre-effect failures. No primary access is needed.
        client._access_token()
        _check_authority(pending)
        attempt = {"status": "unknown", "started_at": time.time()}
        pending["attempts"].append(attempt)
        pending["phase"] = "calendar_unknown"
        _write_private(pending_path, pending)
        try:
            _check_authority(pending)
        except ValueError:
            attempt.update(status="not_sent", reason="authority_expired")
            pending["phase"] = "token_exchanged"
            _write_private(pending_path, pending)
            raise
        try:
            calendar = client._call("POST", "/calendars",
                                    {"summary": CALENDAR_NAME, "timeZone": CALENDAR_ZONE})
        except Exception as exc:
            if not calendar_sent:
                attempt.update(status="not_sent", reason="pre_request_failure")
                pending["phase"] = "token_exchanged"
                _write_private(pending_path, pending)
            elif isinstance(exc, GoogleError) and 400 <= exc.status < 500 and exc.status not in (408, 409, 429):
                attempt.update(status="rejected", http_status=exc.status)
                pending["phase"] = "calendar_rejected"
                _write_private(pending_path, pending)
            raise
        if not isinstance(calendar, dict) or not isinstance(calendar.get("id"), str) or not calendar["id"]:
            raise GoogleUnknown("calendar creation response missing id; receipt retained")
        attempt.update(status="applied", calendar_id=calendar["id"])
        pending.update(phase="complete", calendar_id=calendar["id"])
        _write_private(pending_path, pending)
        return calendar["id"]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.gcal_projection.auth")
    sub = parser.add_subparsers(dest="step", required=True)
    s = sub.add_parser("start")
    s.add_argument("--client-secret", required=True)
    s.add_argument("--pending", required=True)
    f = sub.add_parser("finish")
    f.add_argument("--pending", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--existing-calendar-id", help="resolve unknown creation by authenticated readback")
    args = parser.parse_args(argv)
    try:
        if args.step == "start":
            print(start(args.client_secret, args.pending))
            print("\n打开上面的链接，同意后浏览器会跳到打不开的 localhost 页面，这是正常的。"
                  "\n复制地址栏里的完整地址，然后运行 finish。", file=sys.stderr)
            return 0
        pending = json.loads(Path(args.pending).read_text(encoding="utf-8"))
        pasted = ""
        if pending.get("phase", "awaiting_oauth") in ("awaiting_oauth", "oauth_rejected") and not args.existing_calendar_id:
            pasted = getpass.getpass("粘贴跳转后的完整地址（不会显示）：")
        calendar_id = finish(args.pending, args.out, pasted, existing_calendar_id=args.existing_calendar_id)
        print("ASSISTHUB_GCAL_CALENDAR_ID=%s" % calendar_id)
        return 0
    except (OSError, ValueError, GoogleError, GoogleUnknown) as exc:
        print("失败：%s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
