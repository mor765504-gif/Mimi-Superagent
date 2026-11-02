"""Optional host-bound WorkBuddy adapter; AUTH-4 required for live use."""
from .auth import (
    WorkBuddyBinding, AuthorizationRequest, AuthorizationError, TokenManager,
    begin_authorization, complete_authorization, SCOPE_READ, SCOPE_INVOKE,
)
from .client import WorkBuddyClient, Endpoint, TransportResponse
from .actions import WorkBuddyActions, send_message, message_body_hash

__all__ = [
    'WorkBuddyBinding', 'AuthorizationRequest', 'AuthorizationError', 'TokenManager',
    'begin_authorization', 'complete_authorization', 'SCOPE_READ', 'SCOPE_INVOKE',
    'WorkBuddyClient', 'Endpoint', 'TransportResponse', 'WorkBuddyActions',
    'send_message', 'message_body_hash',
]
