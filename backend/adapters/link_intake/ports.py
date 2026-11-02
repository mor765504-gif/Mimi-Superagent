"""Frozen host ports for later disjoint provider/consumer leaves. No I/O here."""
from collections.abc import Mapping
from typing import Callable, Protocol
from adapters.capability_contracts import MaterialRef, CapabilityResult
from .retention import HostBinding
from .service import DeliveryBinding

class CurrentAuthority(Protocol):
    def authorize(self, selector: str, *, owner: str, task: str,
                  resource: Mapping, action: str) -> bool: ...

class LocatorPort(Protocol):
    def issue(self, url: str, expires_at: str) -> str: ...
    def gc(self) -> int: ...
    # Raw/signed URL and credentials are host-local; candidate token + binding
    # must select an unexpired URL. SecureFetcher then checks/pins every hop.
    def resolve(self, locator: str, *, binding: HostBinding) -> str: ...

class ExistingRecords(Protocol):
    # Consult actual domain owners (resource/school artifacts, MM sidecars,
    # export manifests) before using the narrow L fallback. Resolve exact refs.
    # find returns None ONLY for known absence; unavailable/unknown must raise.
    def find(self, material: MaterialRef, binding: HostBinding) -> str | None: ...
    def resolve(self, opaque_ref: str, binding: HostBinding) -> MaterialRef | None: ...

class CoreMaterialPort(Protocol):
    # Existing CoreClient on host socket. args contains NO bytes/base64/path.
    def service(self, domain: str, operation: str, args: Mapping) -> Mapping: ...

class DerivePort(Protocol):
    # Must bind durable opaque_ref before job submission; own MM budgets,
    # attempts, current auth at actual reads, and active/unknown no-resend across
    # restart. Poll/resume through existing native jobs; do not submit again.
    def derive(self, material: MaterialRef, outputs: tuple[str, ...], *,
               opaque_ref: str, binding: HostBinding, authorize: Callable[[], bool]) -> CapabilityResult: ...

class PublishPort(Protocol):
    # Must call authorize immediately at egress, own durable request-key/intent
    # idempotency and truthful delivery receipt. Pack/manifest != delivered.
    def publish(self, originals: tuple[MaterialRef, ...], delivery: DeliveryBinding, *,
                binding: HostBinding, authorize: Callable[[], bool]) -> CapabilityResult: ...
