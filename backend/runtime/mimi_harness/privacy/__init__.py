"""Single-boundary local privacy base for Mimi Unified Harness.

Zero Hermes coupling and zero remote telemetry. Combines:
1. Explicit private asset markers, user watchlist, and deterministic secret/PII regex.
2. QuantumNous/astrlink-guard (Apache-2.0, 36.9M / 512-token) ONNX detector adapter.
3. LocalAI-io/privacy-filter-GGUF (Apache-2.0) pf-serve stdin/stdout binary protocol adapter.
4. Tokenizer-aware overlapping chunking, hash-only disk SpanCache (never stores raw text),
   strict fail-closed coverage enforcement (fixing Magpie masking.go timeout silent degradation),
   scoped Vault isolation, and SSE StreamRestorer with mimi-ui attribute escaping.
"""
from __future__ import annotations

from .detectors import (
    AstrlinkOnnxDetector,
    DetectedSpan,
    Detector,
    DetectorTimeoutError,
    ExplicitAssetAndRegexDetector,
    PfServeSubprocessDetector,
    decode_pf_serve_response,
    encode_pf_serve_request,
)
from .gateway import (
    PrivacyCoverageIncompleteError,
    PrivacyGateway,
    PrivacyPolicy,
    PrivacyRefusal,
    RedactionResult,
    ScopedVault,
    StreamRestorer,
    chunk_text_overlapping,
    merge_overlapping_spans,
)
from .span_cache import HashSpanCache

__all__ = [
    "AstrlinkOnnxDetector",
    "DetectedSpan",
    "Detector",
    "DetectorTimeoutError",
    "ExplicitAssetAndRegexDetector",
    "HashSpanCache",
    "PfServeSubprocessDetector",
    "PrivacyCoverageIncompleteError",
    "PrivacyGateway",
    "PrivacyPolicy",
    "PrivacyRefusal",
    "RedactionResult",
    "ScopedVault",
    "StreamRestorer",
    "chunk_text_overlapping",
    "decode_pf_serve_response",
    "encode_pf_serve_request",
    "merge_overlapping_spans",
]
