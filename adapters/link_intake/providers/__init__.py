"""Provider leaves implement this protocol; foundation owns registry/service.

Register with host-owned ProviderRegistry mapping, never edit this file to add a
leaf. Candidate.locator is a token resolved by a host-local locator port; secrets,
headers, raw signed URLs, MaterialRef, hashes and blobs do not belong in resolve.
Network resolution in leaves MUST use the same every-hop/pinned fetch policy.
"""
from collections.abc import Mapping
from typing import Protocol
from ..contracts import LinkResolution

class LinkProvider(Protocol):
    def can_handle(self, url: str) -> bool: ...
    def resolve(self, url: str, host_ctx: Mapping) -> LinkResolution: ...
