"""V17P-W07 Host Authority Adapter, Scoped Credential/OAuth Broker, Revocation Fencing & OS Isolation."""
from __future__ import annotations

from .authority_adapter import (
    ADMIN_ACTIONS,
    AuthorizedInvocation,
    HostAuthorityAdapter,
    InstallationRecord,
)
from .credential_broker import (
    BrokeredHttpResult,
    CredentialBroker,
    CredentialLeaseMetadata,
    OAuthAuthorizationRequest,
    OAuthClientConfig,
    ScopedConnectionHandle,
    validate_profile_scope_ownership,
)
from .os_isolation import (
    DEFAULT_SANDBOX_EXEC_PATH,
    IsolatedRunResult,
    IsolationPolicy,
    PlatformIsolationStatus,
    build_scrubbed_env,
    compile_seatbelt_profile,
    platform_supported,
    run_isolated,
)
from .revocation import (
    InFlightCallHandle,
    ReconciliationRecord,
    RevocationFence,
    RevocationReport,
)

__all__ = [
    "ADMIN_ACTIONS",
    "AuthorizedInvocation",
    "HostAuthorityAdapter",
    "InstallationRecord",
    "BrokeredHttpResult",
    "CredentialBroker",
    "CredentialLeaseMetadata",
    "OAuthAuthorizationRequest",
    "OAuthClientConfig",
    "ScopedConnectionHandle",
    "validate_profile_scope_ownership",
    "DEFAULT_SANDBOX_EXEC_PATH",
    "IsolatedRunResult",
    "IsolationPolicy",
    "PlatformIsolationStatus",
    "build_scrubbed_env",
    "compile_seatbelt_profile",
    "platform_supported",
    "run_isolated",
    "InFlightCallHandle",
    "ReconciliationRecord",
    "RevocationFence",
    "RevocationReport",
]
