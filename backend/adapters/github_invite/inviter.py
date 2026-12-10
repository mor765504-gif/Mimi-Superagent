"""GitHub organization automated invitation execution logic."""
from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Optional, Tuple, Dict, Any

from .contracts import (
    ORG_NAME,
    InvitationReceipt,
)


def _select_transport(token: Optional[str]) -> Tuple[str, Optional[str]]:
    """Resolve once per operation, preserving explicit and environment precedence."""
    if token is not None:
        return "http", token
    auth_token = os.environ.get("GITHUB_ORG_TOKEN") or os.environ.get("GH_TOKEN")
    return ("http", auth_token) if auth_token else ("gh", _cli_token())


def _cli_token() -> str:
    """Snapshot github.com CLI auth once, with its environment precedence."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        proc = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com"],
            capture_output=True, text=True, timeout=10,
            env={**os.environ, "GH_PROMPT_DISABLED": "1"},
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except Exception:
        return ""


def _redact_auth(value: Any, token: str) -> Any:
    """Keep provider error content from echoing the selected credential."""
    if isinstance(value, str):
        return value.replace(token, "[REDACTED]") if token else value
    if isinstance(value, dict):
        return {key: _redact_auth(item, token) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_auth(item, token) for item in value]
    return value


def _call_github_api(
    endpoint: str,
    method: str = "GET",
    data: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
    *,
    transport: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Use one selected transport. Code 500 with outcome=unknown is inconclusive."""
    if transport is None:
        transport, token = _select_transport(token)
    if transport == "gh":
        return _call_gh_cli(endpoint, method, data, token=token)
    if transport != "http" or not token or not token.strip():
        return 400, {"message": "Selected HTTP transport requires a nonempty token"}

    url = f"https://api.github.com/{endpoint.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Mimi-AssistHub-Inviter/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    body_bytes = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            resp_data = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(resp_data, dict):
                raise ValueError("Expected a GitHub response object")
            return resp.status, _redact_auth(resp_data, token)
    except urllib.error.HTTPError as error:
        try:
            err_body = json.loads(error.read().decode("utf-8"))
        except (ValueError, OSError):
            err_body = {}
        if not isinstance(err_body, dict):
            err_body = {}
        return error.code, _redact_auth(err_body, token)
    except Exception:
        return 500, {"message": "GitHub response could not be confirmed", "outcome": "unknown"}


def _call_gh_cli(
    endpoint: str,
    method: str = "GET",
    data: Optional[Dict[str, Any]] = None,
    *,
    token: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Use existing github.com CLI authentication, without login or auth refresh.

    The selected credential is pinned in GH_TOKEN for both calls. Included HTTP
    headers provide definite rejection evidence. Unclassified CLI errors and lost
    responses remain unknown. No retry or alternate transport is attempted.
    """
    if token is None:
        token = _cli_token()
    if not token or not token.strip():
        return 400, {"message": "Existing github.com CLI authentication could not be resolved"}
    cmd = ["gh", "api", endpoint, "--hostname", "github.com", "--include", "-X", method]
    if data is not None:
        cmd.extend(["--input", "-"])
    cli_env = os.environ.copy()
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST"):
        cli_env.pop(name, None)
    cli_env["GH_TOKEN"] = token
    cli_env["GH_PROMPT_DISABLED"] = "1"
    try:
        proc = subprocess.run(
            cmd, input=json.dumps(data) if data is not None else None,
            capture_output=True, text=True, timeout=10, env=cli_env,
        )
        header, separator, body = proc.stdout.replace("\r\n", "\n").partition("\n\n")
        status_line = header.splitlines()[0] if header else ""
        parts = status_line.split()
        if not separator or len(parts) < 2 or not parts[0].startswith("HTTP/"):
            raise ValueError(proc.stderr or "CLI response lacks HTTP status")
        status = int(parts[1])
        result = json.loads(body) if body.strip() else {}
        if not isinstance(result, dict):
            raise ValueError("Expected a GitHub response object")
        if proc.returncode and status < 400:
            raise ValueError(proc.stderr or "CLI did not complete successfully")
        return status, _redact_auth(result, token)
    except FileNotFoundError:
        return 400, {"message": "GitHub CLI executable was not found"}
    except Exception:
        return 500, {"message": "GitHub response could not be confirmed", "outcome": "unknown"}


def invite_github_user(
    username: str,
    org: str = ORG_NAME,
    token: Optional[str] = None
) -> InvitationReceipt:
    """Invite once using a transport selected before lookup.

    UNKNOWN means the send may have taken effect. Callers must reconcile before
    resubmitting. This bounded library has no durable receipt store or retry loop.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    accept_url = f"https://github.com/orgs/{org}/invitation"
    transport, auth_token = _select_transport(token)

    # 1. Look up user by username to retrieve user ID
    user_status, user_data = _call_github_api(f"users/{username}", token=auth_token, transport=transport)
    if user_status == 404:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=f"GitHub 用户 @{username} 不存在，请核对主页链接。"
        )
    elif user_status != 200 or "id" not in user_data:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=user_data.get("message", f"查询用户异常 (HTTP {user_status})")
        )

    user_id = user_data["id"]

    # 2. Call POST /orgs/{org}/invitations
    payload = {
        "invitee_id": user_id,
        "role": "direct_member"
    }
    invite_status, invite_data = _call_github_api(
        f"orgs/{org}/invitations",
        method="POST",
        data=payload,
        token=auth_token,
        transport=transport,
    )

    if (
        invite_data.get("outcome") == "unknown"
        or invite_status == 408
        or invite_status >= 500
        or invite_status < 200
        or 202 <= invite_status < 400
    ):
        return InvitationReceipt(
            username=username,
            org=org,
            status="UNKNOWN",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=invite_data.get("message", f"API 状态码: {invite_status}"),
        )
    elif invite_status in (200, 201):
        return InvitationReceipt(
            username=username,
            org=org,
            status="INVITED",
            accept_url=accept_url,
            timestamp=now_iso
        )
    elif invite_status == 422:
        # Already member or already pending
        msg = invite_data.get("message", "")
        errors = invite_data.get("errors", [])
        err_str = " ".join([e.get("message", "") for e in errors]) if isinstance(errors, list) else str(errors)
        if "already" in msg.lower() or "already" in err_str.lower():
            return InvitationReceipt(
                username=username,
                org=org,
                status="ALREADY_MEMBER",
                accept_url=accept_url,
                timestamp=now_iso
            )
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=f"{msg} ({err_str})".strip()
        )
    elif invite_status in (401, 403):
        msg = invite_data.get("message", "")
        return InvitationReceipt(
            username=username,
            org=org,
            status="SCOPE_REQUIRED",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=msg
        )
    else:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=accept_url,
            timestamp=now_iso,
            error_detail=invite_data.get("message", f"API 状态码: {invite_status}")
        )
