"""One-time Google authorization for the secretary: Calendar, Gmail and Drive.

The consent grants Calendar, Gmail (modify: read, label, draft, send; no permanent
delete) and Drive. The calendar projection itself still writes only to the dedicated
calendar it creates; the wider grant is for the Gmail and Drive readers. The client is
an Internal (Monash Workspace) app, so the refresh token does not expire after 7 days.

  python -m adapters.gcal_projection.auth start  --client-secret client_secret.json --pending PENDING
      prints the consent URL; keeps the PKCE verifier in PENDING (0600)
  python -m adapters.gcal_projection.auth finish --pending PENDING --out CREDENTIALS
      asks for the redirected URL WITHOUT echoing it, exchanges the code, writes the
      authorized-user JSON to CREDENTIALS (0600), creates the dedicated calendar and
      prints only its id

The browser lands on http://localhost:1/... which does not load; that is expected, the
address bar holds what `finish` needs. Nothing secret is ever printed.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from .google import TOKEN_URL, CalendarClient, GoogleRejected, urllib_http

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"  # what the projection needs
SCOPES = (SCOPE,
          "https://www.googleapis.com/auth/calendar",
          "https://www.googleapis.com/auth/gmail.modify",
          "https://www.googleapis.com/auth/drive")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
REDIRECT_URI = "http://localhost:1"
CALENDAR_NAME = "秘书（AssistHub）"


def _write_private(path, data):
    path = Path(path)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(path, 0o600)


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
    _write_private(pending_path, dict(client, verifier=verifier, state=state))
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


def finish(pending_path, out_path, pasted, http=urllib_http):
    pending = json.loads(Path(pending_path).read_text(encoding="utf-8"))
    code = _code_from(pasted, pending["state"])
    body = urlencode({"code": code, "client_id": pending["client_id"], "client_secret": pending["client_secret"],
                      "redirect_uri": REDIRECT_URI, "grant_type": "authorization_code",
                      "code_verifier": pending["verifier"]}).encode()
    status, raw = http("POST", pending["token_uri"], {"Content-Type": "application/x-www-form-urlencoded"},
                       body, 15.0)
    data = json.loads(raw or b"{}")
    if status != 200 or not data.get("refresh_token"):
        raise GoogleRejected(status, "code exchange failed (%s)" % data.get("error", "no refresh_token"))
    granted = set((data.get("scope") or "").split())
    if SCOPE not in granted:
        raise GoogleRejected(status, "the calendar permission was not granted")
    credentials = {"type": "authorized_user", "client_id": pending["client_id"],
                   "client_secret": pending["client_secret"], "refresh_token": data["refresh_token"],
                   "token_uri": pending["token_uri"], "scopes": sorted(granted & set(SCOPES))}
    _write_private(out_path, credentials)
    os.remove(pending_path)
    client = CalendarClient(credentials, "unused", http=http)
    calendar = client._call("POST", "/calendars", {"summary": CALENDAR_NAME, "timeZone": "Asia/Kuala_Lumpur"})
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
    args = parser.parse_args(argv)
    try:
        if args.step == "start":
            print(start(args.client_secret, args.pending))
            print("\n打开上面的链接，同意后浏览器会跳到打不开的 localhost 页面，这是正常的。"
                  "\n复制地址栏里的完整地址，然后运行 finish。", file=sys.stderr)
            return 0
        pasted = getpass.getpass("粘贴跳转后的完整地址（不会显示）：")
        calendar_id = finish(args.pending, args.out, pasted)
        print("ASSISTHUB_GCAL_CALENDAR_ID=%s" % calendar_id)
        return 0
    except (OSError, ValueError, GoogleRejected) as exc:
        print("失败：%s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
