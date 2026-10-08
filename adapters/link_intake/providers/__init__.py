"""Provider leaves implement this protocol; foundation owns registry/service.

Register with host-owned ProviderRegistry mapping, never edit this file to add a
leaf. Candidate.locator is a token resolved by a host-local locator port; secrets,
headers, raw signed URLs, MaterialRef, hashes and blobs do not belong in resolve.
Network resolution in leaves MUST use the same every-hop/pinned fetch policy.
"""
from collections.abc import Mapping
from typing import Protocol
from ..contracts import Candidate, LinkResolution
from ..fetch import VerifiedStage

class LinkProvider(Protocol):
    def can_handle(self, url: str) -> bool: ...
    def resolve(self, url: str, host_ctx: Mapping) -> LinkResolution: ...
    def validate_original(self, resolution: LinkResolution, candidate: Candidate,
                          stage: VerifiedStage) -> None:
        """Required owner method for every HTML original, not HTML inspection.

        Use the existing bounded parser on these actual verified staged bytes and
        trusted source identity. Return literal None or raise finite
        ProviderResolutionError; unknown errors fail closed. No network/refetch,
        credentials, writes, mutation or deletion. This result is not permission
        or a full-content/equal-inspection-bytes guarantee. The host rechecks
        stage integrity and current authority at fetch and pre-adopt boundaries.
        """
        # Inheriting the protocol without implementing a parser cannot be a noop.
        raise NotImplementedError('original_validator_required')
