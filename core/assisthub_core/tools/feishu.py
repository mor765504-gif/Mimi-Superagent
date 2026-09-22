"""Feishu allowlist guard for tool exposure.

This is an AssistHub-side guard layered in front of Hermes's own Feishu gateway gate (which
is separately configured in Hermes via FEISHU_ALLOWED_USERS / FEISHU_GROUP_POLICY -- see
core/README.md). Defense in depth: even if the Hermes gateway is misconfigured to `open`,
AssistHub tools refuse to run for a caller this guard denies.

Policy, matching contracts.CONFIG_KEYS["ASSISTHUB_FEISHU_ALLOWLIST"]:
  - an empty/blank allowlist denies everyone (never "open by default");
  - only a direct message (Feishu chat_type 'p2p') is ever allowed;
  - any group chat is denied, regardless of the allowlist.
"""
from __future__ import annotations

DM_CHAT_TYPE = "p2p"


def is_allowed(open_id, allowlist_env, chat_type):
    if chat_type != DM_CHAT_TYPE:
        return False
    if not allowlist_env or not allowlist_env.strip():
        return False
    allowed = {entry.strip() for entry in allowlist_env.split(",") if entry.strip()}
    return open_id in allowed
