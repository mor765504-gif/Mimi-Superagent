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
    INVITATION_ACCEPT_URL,
    InvitationReceipt,
)


def _call_github_api(
    endpoint: str,
    method: str = "GET",
    data: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None
) -> Tuple[int, Dict[str, Any]]:
    """Perform a GitHub REST API call using urllib or gh cli fallback."""
    auth_token = token or os.environ.get("GITHUB_ORG_TOKEN") or os.environ.get("GH_TOKEN")
    
    url = f"https://api.github.com/{endpoint.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Mimi-AssistHub-Inviter/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"

    body_bytes = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp_data = json.loads(resp.read().decode("utf-8")) if resp.length != 0 else {}
            return resp.status, resp_data
    except urllib.error.HTTPError as e:
        err_body = {}
        try:
            err_body = json.loads(e.read().decode("utf-8"))
        except Exception:
            pass
        return e.code, err_body
    except Exception as e:
        # Check if gh CLI fallback can be used if no token was directly passed
        if not auth_token:
            return _call_gh_cli(endpoint, method, data)
        return 500, {"message": str(e)}


def _call_gh_cli(
    endpoint: str,
    method: str = "GET",
    data: Optional[Dict[str, Any]] = None
) -> Tuple[int, Dict[str, Any]]:
    """Fallback to gh CLI if installed and authenticated."""
    cmd = ["gh", "api", endpoint, "-X", method]
    if data:
        for k, v in data.items():
            cmd.extend(["-F", f"{k}={v}"])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            return 200, json.loads(proc.stdout) if proc.stdout else {}
        else:
            stderr = proc.stderr
            code = 403 if "admin:org" in stderr or "403" in stderr else 400
            return code, {"message": stderr}
    except Exception as e:
        return 500, {"message": str(e)}


def invite_github_user(
    username: str,
    org: str = ORG_NAME,
    token: Optional[str] = None
) -> InvitationReceipt:
    """Invite a GitHub username to the specified organization."""
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Look up user by username to retrieve user ID
    user_status, user_data = _call_github_api(f"users/{username}", token=token)
    if user_status == 404:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp=now_iso,
            error_detail=f"GitHub 用户 @{username} 不存在，请核对主页链接。"
        )
    elif user_status != 200 or "id" not in user_data:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=INVITATION_ACCEPT_URL,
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
        token=token
    )

    if invite_status in (200, 201):
        return InvitationReceipt(
            username=username,
            org=org,
            status="INVITED",
            accept_url=INVITATION_ACCEPT_URL,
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
                accept_url=INVITATION_ACCEPT_URL,
                timestamp=now_iso
            )
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp=now_iso,
            error_detail=f"{msg} ({err_str})".strip()
        )
    elif invite_status in (401, 403):
        msg = invite_data.get("message", "")
        return InvitationReceipt(
            username=username,
            org=org,
            status="SCOPE_REQUIRED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp=now_iso,
            error_detail=msg
        )
    else:
        return InvitationReceipt(
            username=username,
            org=org,
            status="FAILED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp=now_iso,
            error_detail=invite_data.get("message", f"API 状态码: {invite_status}")
        )
