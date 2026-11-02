"""Optional specialist image comparison; independent of the ASR/frame path."""
from adapters.capability_contracts import CapabilityResult, MaterialRef
from .vision import _inspect


def analyze_omni(material_ref: MaterialRef, question: str, options, *, host_ctx, client) -> CapabilityResult:
    return _inspect(material_ref, question, options, host_ctx=host_ctx, client=client, mode='omni')
