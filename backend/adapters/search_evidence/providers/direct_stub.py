"""Reserved AUTH-3 slot. Neither a credential resolver nor an API client."""
from adapters.capability_contracts import CapabilityResult
from ._common import cancelled, failure


class DirectStubProvider:
    def __init__(self, name, *, execution=None):
        # Deliberately do not retain or use execution until a real bridge exists.
        if not isinstance(name, str) or not name.strip():
            raise ValueError('provider_name_required')
        self.name = name

    async def search(self, query, scope, freshness, budget, *, cancel) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, 'cancelled', 'partial')
        credential = budget.get('credential_ref')
        if not isinstance(credential, str) or not credential.strip():
            return failure(self.name, 'credential_required', 'needs_authorization')
        return failure(self.name, 'direct_provider_not_implemented')
