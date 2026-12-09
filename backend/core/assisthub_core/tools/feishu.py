"""Private IM allowlist guard for tool exposure (legacy import path retained).

This is an AssistHub-side guard layered in front of Hermes's own Feishu gateway gate (which
is separately configured in Hermes via FEISHU_ALLOWED_USERS / FEISHU_GROUP_POLICY -- see
core/README.md). Defense in depth: even if the Hermes gateway is misconfigured to `open`,
AssistHub tools refuse to run for a caller this guard denies.

Policy, matching contracts.CONFIG_KEYS["ASSISTHUB_FEISHU_ALLOWLIST"]:
  - an empty/blank allowlist denies everyone (never "open by default");
  - only a direct message (Feishu 'p2p', WeCom 'dm') is ever allowed;
  - any group chat is denied, regardless of the allowlist.

Existing three-argument calls retain the Feishu policy. WeCom callers must pass
platform='wecom'; only ASSISTHUB_WECOM_OWNER_USERID grants access, never the
Feishu allowlist. Platform, chat type and sender must come from trusted ingress,
not model arguments. This predicate does not wire a transport by itself.
"""
from __future__ import annotations

import os

DM_CHAT_TYPE = "p2p"


def _is_allowed_dm(sender_id, allowed_ids, chat_type, dm_chat_type):
    return chat_type == dm_chat_type and sender_id in allowed_ids


def is_allowed(open_id, allowlist_env, chat_type, *, platform="feishu"):
    if platform == "feishu":
        if chat_type != DM_CHAT_TYPE:
            return False
        if not allowlist_env or not allowlist_env.strip():
            return False
        allowed = {entry.strip() for entry in allowlist_env.split(",") if entry.strip()}
        return _is_allowed_dm(open_id, allowed, chat_type, DM_CHAT_TYPE)
    if platform == "wecom":
        owner = os.environ.get("ASSISTHUB_WECOM_OWNER_USERID", "").strip()
        if not owner or owner == "*" or "," in owner:
            return False
        return _is_allowed_dm(open_id, {owner}, chat_type, "dm")
    return False
