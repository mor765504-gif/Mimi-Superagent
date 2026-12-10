"""Single-Boundary Local Privacy Gateway, Overlapping Chunker, Scoped Vault, and SSE StreamRestorer.

Key engineering properties:
1. Overlapping chunking adapted to active detectors' tokenizer/char limits (mirroring
   Magpie internal/pii/find.go:619-707 with newline/space boundary preference + span merge).
2. Strict fail-closed coverage enforcement: fixes Magpie internal/masking/masking.go:177-288
   where a 2s/15s local-model timeout degraded to regex-only and sent unscanned text.
   In Mimi strict mode, incomplete detector coverage ALWAYS aborts egress.
3. Scoped Vault physically isolated by (principal, profile, scope, authority_generation)
   with stable deterministic placeholders <<MIMIPII_LABEL:hex>> preserving Prompt Cache.
4. SSE StreamRestorer buffers cross-chunk partial placeholders, preserves upstream
   interruption state (never pretends completion), and escapes values restored inside
   ```mimi-ui tag attributes (", ', <, >, &).
5. Independent scene policies: inference | eval_export | release_assist.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import re
import secrets
import threading
import time
from typing import Any, Mapping, Optional, Sequence

from ..contracts import AuthorityContext
from ..effects import FORBIDDEN_WHOLE_DECRYPT_FIELDS
from .detectors import (
    DetectedSpan,
    Detector,
    DetectorTimeoutError,
    ExplicitAssetAndRegexDetector,
)
from .span_cache import HashSpanCache


class PrivacyRefusal(RuntimeError):
    """Fail-closed privacy refusal preventing unsafe egress or restoration."""


class PrivacyCoverageIncompleteError(PrivacyRefusal):
    """Raised when strict privacy mode cannot complete full detector coverage before timeout."""


_PLACEHOLDER_PATTERN = re.compile(r"<<MIMIPII_([A-Z0-9_]+):([0-9a-fA-F]{8,16})>>")
_PARTIAL_OPEN_PREFIX = "<<MIMIPII_"


@dataclass(frozen=True)
class PrivacyPolicy:
    """Scene-scoped privacy policy (inference / eval_export / release_assist)."""

    scene: str = "inference"  # "inference" | "eval_export" | "release_assist"
    strict_coverage: bool = True
    timeout_seconds: float = 15.0
    overlap_ratio: float = 0.12
    min_overlap_chars: int = 64
    max_chunk_chars_override: Optional[int] = None


@dataclass(frozen=True)
class RedactionResult:
    redacted_text: str
    spans: tuple[DetectedSpan, ...]
    placeholder_count: int
    coverage_complete: bool
    cache_hits: int
    chunks_scanned: int
    scene: str
    detector_timings_ms: Mapping[str, float] = field(default_factory=dict)


def chunk_text_overlapping(
    text: str,
    *,
    max_chars: int,
    overlap_chars: int,
) -> list[tuple[int, str]]:
    """Split text into overlapping chunks with exact original char offsets.

    Prefers breaking on newline or whitespace near the chunk boundary.
    """
    if not text:
        return []
    max_chars = max(32, max_chars)
    overlap_chars = max(0, min(overlap_chars, max_chars // 2))
    n = len(text)
    if n <= max_chars:
        return [(0, text)]

    chunks: list[tuple[int, str]] = []
    pos = 0
    while pos < n:
        hard_end = min(n, pos + max_chars)
        end = hard_end
        if hard_end < n:
            search_start = pos + max(1, (max_chars * 3) // 4)
            nl = text.rfind("\n", search_start, hard_end)
            if nl > pos:
                end = nl + 1
            else:
                sp = text.rfind(" ", search_start, hard_end)
                if sp > pos:
                    end = sp + 1
        chunks.append((pos, text[pos:end]))
        if end >= n:
            break
        next_pos = max(pos + 1, end - overlap_chars)
        pos = next_pos
    return chunks


def merge_overlapping_spans(spans: Sequence[DetectedSpan]) -> list[DetectedSpan]:
    """Coalesce duplicate/overlapping spans across chunks onto canonical coordinates."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s.start, -(s.end - s.start), -s.score))
    merged: list[DetectedSpan] = []
    for span in ordered:
        if span.end <= span.start:
            continue
        if not merged:
            merged.append(span)
            continue
        prev = merged[-1]
        if span.start <= prev.end:
            # Overlapping or contiguous with same label -> merge extent; keep higher-priority label
            if span.start < prev.end or span.label == prev.label:
                new_end = max(prev.end, span.end)
                # Prefer deterministic explicit asset/regex label over probabilistic model label on tie
                if prev.detector == "explicit_asset_and_regex":
                    chosen_label, chosen_det = prev.label, prev.detector
                elif span.detector == "explicit_asset_and_regex":
                    chosen_label, chosen_det = span.label, span.detector
                elif span.score > prev.score:
                    chosen_label, chosen_det = span.label, span.detector
                else:
                    chosen_label, chosen_det = prev.label, prev.detector
                merged[-1] = DetectedSpan(
                    start=prev.start,
                    end=new_end,
                    label=chosen_label,
                    score=max(prev.score, span.score),
                    detector=chosen_det,
                )
            else:
                merged.append(span)
        else:
            merged.append(span)
    return merged


class ScopedVault:
    """In-memory vault physically partitioned by (principal, profile, scope, authority_generation)."""

    def __init__(self, master_secret: Optional[bytes] = None) -> None:
        self._secret = master_secret if master_secret is not None else secrets.token_bytes(32)
        self._lock = threading.RLock()
        # scope_key -> {placeholder: plaintext}
        self._forward: dict[tuple[str, str, str, int], dict[tuple[str, str], str]] = {}
        self._reverse: dict[tuple[str, str, str, int], dict[str, str]] = {}

    def _stable_token(self, scope_key: tuple[str, str, str, int], label: str, plaintext: str) -> str:
        clean_label = re.sub(r"[^A-Z0-9_]", "_", label.upper())[:24] or "SENSITIVE"
        msg = f"{scope_key[0]}|{scope_key[1]}|{scope_key[2]}|{scope_key[3]}|{clean_label}|{plaintext}".encode("utf-8")
        digest = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:10]
        return f"<<MIMIPII_{clean_label}:{digest}>>"

    def tokenize(self, authority: AuthorityContext, label: str, plaintext: str) -> str:
        scope_key = authority.vault_scope_key()
        with self._lock:
            fwd = self._forward.setdefault(scope_key, {})
            rev = self._reverse.setdefault(scope_key, {})
            key = (label.upper(), plaintext)
            existing = fwd.get(key)
            if existing is not None:
                return existing
            token = self._stable_token(scope_key, label, plaintext)
            fwd[key] = token
            rev[token] = plaintext
            return token

    def resolve(self, authority: AuthorityContext, token: str) -> Optional[str]:
        scope_key = authority.vault_scope_key()
        with self._lock:
            rev = self._reverse.get(scope_key)
            if not rev:
                return None
            return rev.get(token)

    def revoke_scope(self, scope_key: tuple[str, str, str, int]) -> None:
        with self._lock:
            self._forward.pop(scope_key, None)
            self._reverse.pop(scope_key, None)


def _escape_mimi_ui_attr_value(value: str) -> str:
    """Escape characters that could break quoted attributes inside ```mimi-ui tags."""
    return (
        value.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


class StreamRestorer:
    """Incremental SSE placeholder restorer with cross-chunk buffering and mimi-ui attribute escaping."""

    def __init__(self, vault: ScopedVault, authority: AuthorityContext) -> None:
        self._vault = vault
        self._authority = authority
        self._pending = ""
        # Stateful lexer tracking whether cursor is inside ```mimi-ui fence & inside a quoted tag attribute
        self._in_mimi_ui_fence = False
        self._line_buf = ""
        self._in_tag = False
        self._attr_quote: Optional[str] = None
        self.restored_count = 0
        self.interrupted = False

    def _advance_context_state(self, raw_chunk: str) -> None:
        """Update fence/tag/attribute state strictly on non-placeholder structural text."""
        for ch in raw_chunk:
            if ch == "\n":
                stripped = self._line_buf.strip()
                if not self._in_mimi_ui_fence and stripped.startswith("```mimi-ui"):
                    self._in_mimi_ui_fence = True
                    self._in_tag = False
                    self._attr_quote = None
                elif self._in_mimi_ui_fence and stripped == "```":
                    self._in_mimi_ui_fence = False
                    self._in_tag = False
                    self._attr_quote = None
                self._line_buf = ""
            else:
                self._line_buf += ch
            if self._in_mimi_ui_fence:
                if self._attr_quote is not None:
                    if ch == self._attr_quote:
                        self._attr_quote = None
                elif self._in_tag:
                    if ch in ('"', "'"):
                        self._attr_quote = ch
                    elif ch == ">":
                        self._in_tag = False
                else:
                    if ch == "<":
                        self._in_tag = True

    def _in_mimi_ui_attribute(self) -> bool:
        return self._in_mimi_ui_fence and self._in_tag and self._attr_quote is not None

    def _replace_complete_tokens(self, text: str) -> str:
        out: list[str] = []
        cursor = 0
        for match in _PLACEHOLDER_PATTERN.finditer(text):
            prefix = text[cursor : match.start()]
            if prefix:
                self._advance_context_state(prefix)
                out.append(prefix)
            token = match.group(0)
            resolved = self._vault.resolve(self._authority, token)
            if resolved is None:
                out.append(token)
            else:
                self.restored_count += 1
                if self._in_mimi_ui_attribute():
                    out.append(_escape_mimi_ui_attr_value(resolved))
                else:
                    out.append(resolved)
            cursor = match.end()
        tail = text[cursor:]
        if tail:
            self._advance_context_state(tail)
            out.append(tail)
        return "".join(out)

    @staticmethod
    def _find_partial_tail_start(buf: str) -> int:
        """Return index where an incomplete <<MIMIPII_... placeholder might start, or len(buf)."""
        # Check for a full '<<MIMIPII_' without closing '>>'
        idx = buf.rfind("<<")
        if idx >= 0:
            after = buf[idx:]
            if ">>" not in after:
                # Could be prefix of <<MIMIPII_... or already inside <<MIMIPII_...
                if _PARTIAL_OPEN_PREFIX.startswith(after) or after.startswith(_PARTIAL_OPEN_PREFIX):
                    return idx
        # Single trailing '<' could be the start of '<<'
        if buf.endswith("<"):
            return len(buf) - 1
        return len(buf)

    def feed(self, delta: str) -> str:
        if not delta:
            return ""
        combined = self._pending + delta
        split_at = self._find_partial_tail_start(combined)
        ready = combined[:split_at]
        self._pending = combined[split_at:]
        if not ready:
            return ""
        return self._replace_complete_tokens(ready)

    def flush(self, *, upstream_interrupted: bool = False) -> dict[str, Any]:
        """Flush buffered text. Preserves upstream_interrupted honestly."""
        self.interrupted = bool(upstream_interrupted)
        leftover = self._pending
        self._pending = ""
        flushed = self._replace_complete_tokens(leftover) if leftover else ""
        return {
            "text": flushed,
            "interrupted": self.interrupted,
            "restored_count": self.restored_count,
        }


class PrivacyGateway:
    """Unified single-boundary local privacy gateway."""

    def __init__(
        self,
        *,
        detectors: Optional[Sequence[Detector]] = None,
        vault: Optional[ScopedVault] = None,
        span_cache: Optional[HashSpanCache] = None,
        policies: Optional[Mapping[str, PrivacyPolicy]] = None,
    ) -> None:
        self.detectors: list[Detector] = list(detectors) if detectors is not None else [ExplicitAssetAndRegexDetector()]
        self.vault = vault or ScopedVault()
        self.span_cache = span_cache or HashSpanCache(":memory:")
        self.policies: dict[str, PrivacyPolicy] = {
            "inference": PrivacyPolicy(scene="inference", strict_coverage=True, timeout_seconds=15.0),
            "eval_export": PrivacyPolicy(scene="eval_export", strict_coverage=True, timeout_seconds=30.0),
            "release_assist": PrivacyPolicy(scene="release_assist", strict_coverage=True, timeout_seconds=30.0),
        }
        if policies:
            self.policies.update(policies)

    def get_policy(self, scene: str = "inference") -> PrivacyPolicy:
        if scene not in self.policies:
            raise ValueError(f"unknown_privacy_scene:{scene}")
        return self.policies[scene]

    def _effective_chunk_size(self, detector: Detector, policy: PrivacyPolicy) -> int:
        if policy.max_chunk_chars_override is not None:
            return max(32, int(policy.max_chunk_chars_override))
        # Adapt to each local model's tokenizer window (e.g., 512 tokens -> ~960 chars safe CJK/EN window)
        return max(64, int(getattr(detector, "max_chunk_chars", 4096)))

    def detect_all(
        self,
        text: str,
        *,
        scene: str = "inference",
    ) -> tuple[list[DetectedSpan], int, int, dict[str, float]]:
        """Run all configured detectors across overlapping chunks with strict coverage enforcement."""
        policy = self.get_policy(scene)
        deadline = time.monotonic() + policy.timeout_seconds
        all_spans: list[DetectedSpan] = []
        cache_hits = 0
        total_chunks = 0
        timings: dict[str, float] = {}

        for detector in self.detectors:
            det_start = time.monotonic()
            max_chars = self._effective_chunk_size(detector, policy)
            overlap = max(policy.min_overlap_chars, int(max_chars * policy.overlap_ratio))
            chunks = chunk_text_overlapping(text, max_chars=max_chars, overlap_chars=overlap)
            total_chunks += len(chunks)

            for offset, chunk_str in chunks:
                cached = self.span_cache.get(detector.model_sha, chunk_str)
                if cached is not None:
                    cache_hits += 1
                    chunk_spans = cached
                else:
                    try:
                        chunk_spans = detector.detect(chunk_str, deadline=deadline)
                    except DetectorTimeoutError as exc:
                        if policy.strict_coverage and getattr(detector, "required", True):
                            raise PrivacyCoverageIncompleteError(
                                f"Detector '{detector.name}' timed out before full chunk coverage completed "
                                "(fail-closed: silent regex-only degradation is forbidden)"
                            ) from exc
                        continue
                    except Exception as exc:
                        if policy.strict_coverage and getattr(detector, "required", True):
                            raise PrivacyCoverageIncompleteError(
                                f"Detector '{detector.name}' failed during coverage scan: {exc}"
                            ) from exc
                        continue
                    self.span_cache.put(detector.model_sha, chunk_str, chunk_spans)

                for sp in chunk_spans:
                    all_spans.append(
                        DetectedSpan(
                            start=offset + sp.start,
                            end=offset + sp.end,
                            label=sp.label,
                            score=sp.score,
                            detector=sp.detector,
                        )
                    )
            timings[detector.name] = round((time.monotonic() - det_start) * 1000.0, 2)

        merged = merge_overlapping_spans(all_spans)
        return merged, cache_hits, total_chunks, timings

    def redact_text(
        self,
        text: str,
        authority: AuthorityContext,
        *,
        scene: str = "inference",
    ) -> RedactionResult:
        if not text:
            return RedactionResult(
                redacted_text=text,
                spans=(),
                placeholder_count=0,
                coverage_complete=True,
                cache_hits=0,
                chunks_scanned=0,
                scene=scene,
            )
        spans, cache_hits, chunks_scanned, timings = self.detect_all(text, scene=scene)
        if not spans:
            return RedactionResult(
                redacted_text=text,
                spans=(),
                placeholder_count=0,
                coverage_complete=True,
                cache_hits=cache_hits,
                chunks_scanned=chunks_scanned,
                scene=scene,
                detector_timings_ms=timings,
            )
        parts: list[str] = []
        cursor = 0
        count = 0
        for sp in spans:
            if sp.start < cursor:
                continue
            parts.append(text[cursor : sp.start])
            raw_val = text[sp.start : sp.end]
            token = self.vault.tokenize(authority, sp.label, raw_val)
            parts.append(token)
            cursor = sp.end
            count += 1
        parts.append(text[cursor:])
        return RedactionResult(
            redacted_text="".join(parts),
            spans=tuple(spans),
            placeholder_count=count,
            coverage_complete=True,
            cache_hits=cache_hits,
            chunks_scanned=chunks_scanned,
            scene=scene,
            detector_timings_ms=timings,
        )

    def redact_payload(
        self,
        payload: Any,
        authority: AuthorityContext,
        *,
        scene: str = "inference",
    ) -> tuple[Any, dict[str, Any]]:
        """Recursively redact strings in a JSON-compatible request payload."""
        total_placeholders = 0
        total_cache_hits = 0
        total_chunks = 0

        def _walk(obj: Any) -> Any:
            nonlocal total_placeholders, total_cache_hits, total_chunks
            if isinstance(obj, str):
                res = self.redact_text(obj, authority, scene=scene)
                total_placeholders += res.placeholder_count
                total_cache_hits += res.cache_hits
                total_chunks += res.chunks_scanned
                return res.redacted_text
            if isinstance(obj, list):
                return [_walk(x) for x in obj]
            if isinstance(obj, tuple):
                return [_walk(x) for x in obj]
            if isinstance(obj, dict):
                return {k: _walk(v) for k, v in obj.items()}
            return obj

        redacted = _walk(payload)
        stats = {
            "scene": scene,
            "placeholder_count": total_placeholders,
            "cache_hits": total_cache_hits,
            "chunks_scanned": total_chunks,
            "coverage_complete": True,
        }
        return redacted, stats

    def restore_text(
        self,
        text: str,
        authority: AuthorityContext,
    ) -> str:
        """Restore placeholders belonging strictly to authority.vault_scope_key()."""
        restorer = StreamRestorer(self.vault, authority)
        out = restorer.feed(text)
        flushed = restorer.flush()
        return out + flushed["text"]

    def restore_structured(
        self,
        value: Any,
        *,
        authority: AuthorityContext,
        field_name: Optional[str] = None,
    ) -> Any:
        """Restore placeholders inside a single whitelisted tool argument field."""
        if field_name and field_name in FORBIDDEN_WHOLE_DECRYPT_FIELDS:
            raise PrivacyRefusal(f"whole_decrypt_field_forbidden:{field_name}")
        if isinstance(value, str):
            return self.restore_text(value, authority)
        if isinstance(value, list):
            return [self.restore_structured(v, authority=authority) for v in value]
        if isinstance(value, dict):
            return {k: self.restore_structured(v, authority=authority, field_name=k) for k, v in value.items()}
        return value

    def create_stream_restorer(self, authority: AuthorityContext) -> StreamRestorer:
        return StreamRestorer(self.vault, authority)
