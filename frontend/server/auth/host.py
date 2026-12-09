"""Adapt an existing host session verifier to current U07 mount facts.

The verifier returns an opaque selector, and the authority re-resolves its facts
on every request. Browser headers/body can never assert a principal or grants.
No login database, credentials, or default identity is created here.
"""
from server.auth.context import normalize


class HostSessions:
    def __init__(self, verify_session, identity_for):
        if not callable(verify_session) or not callable(identity_for):
            raise ValueError('explicit_host_session_authority_required')
        self.verify_session, self.identity_for = verify_session, identity_for

    def __call__(self, request):
        selector = self.verify_session(request)
        return normalize(self.identity_for(selector) if selector is not None else None)
