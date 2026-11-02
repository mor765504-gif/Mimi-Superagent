"""GitHub Organization automated invitation adapter."""
from .contracts import (
    ORG_NAME,
    INVITATION_ACCEPT_URL,
    InvitationReceipt,
    extract_github_username,
)
from .inviter import invite_github_user

__all__ = [
    "ORG_NAME",
    "INVITATION_ACCEPT_URL",
    "InvitationReceipt",
    "extract_github_username",
    "invite_github_user",
]
