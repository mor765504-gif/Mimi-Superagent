from typing import Protocol, runtime_checkable
from adapters.capability_contracts import CapabilityResult


@runtime_checkable
class SearchProvider(Protocol):
    name: str

    async def search(self, query, scope, freshness, budget, *, cancel) -> CapabilityResult: ...
