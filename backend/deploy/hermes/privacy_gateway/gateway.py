"""Scoped placeholder gateway and irreversible redaction for secret-bearing data."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import re
import secrets
from threading import RLock
from typing import Any, Callable


class PrivacyRefusal(ValueError):
    """Use constant error messages: no private text in logs."""


PREFIX = "<<MIMIPII_"
TOKEN = re.compile(r"<<MIMIPII_[A-Z][A-Z0-9_]{0,31}:[a-f0-9]{32}>>")
LABEL = re.compile(r"[A-Z][A-Z0-9_]{0,31}")
SECRET_LABELS = frozenset({
    "PASSWORD",
    "API_KEY",
    "SECRET",
    "CREDENTIAL",
    "CREDIT_CARD",
    "CVV",
    "OTP",
    "ACCESS_TOKEN",
    "PRIVATE_KEY",
    "US_BANK_NUMBER",
    "IBAN_CODE",
    "BEARER_TOKEN",
    "JWT",
})
REDACTED = "[REDACTED]"
_PAYMENT_NAMES = r"card[ _-]*number|pan|cvv2?|cvc2?|csc|card[ _-]*pin|pin|security[ _-]*code|卡号|安全码"
_SECRET_NAMES = (
    r"vault[ _-]*secret|password|passwd|pwd|api[ _-]*key|secret|"
    r"client[ _-]*secret|(?:access|refresh)[ _-]*token|private[ _-]*key"
)
_SECRET_KEYS = frozenset({
    "cardnumber", "pan", "cvv", "cvv2", "cvc", "cvc2", "csc", "cardpin", "pin", "securitycode",
    "vaultsecret", "password", "passwd", "pwd", "apikey", "secret",
    "clientsecret", "accesstoken", "refreshtoken", "privatekey",
})
_ASSIGNMENT = r"(?<![\w-])(?:{names})['\"]?\s*[:=：]\s*"
_SECRET_VALUE = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;\]}}&"'，。；]+)"""
_PAYMENT_ASSIGNMENT = re.compile(
    _ASSIGNMENT.format(names=_PAYMENT_NAMES) + _SECRET_VALUE, re.IGNORECASE,
)
_SECRET_ASSIGNMENT = re.compile(
    _ASSIGNMENT.format(names=_SECRET_NAMES) + _SECRET_VALUE, re.IGNORECASE,
)
_PAN = re.compile(r"(?<![A-Za-z0-9_])(?:[0-9][ \u00a0-]?){12,18}[0-9](?![A-Za-z0-9_])")
_OPAQUE_HANDLE = re.compile(
    r"vault://[a-z0-9][a-z0-9._-]{0,63}/[a-z0-9][a-z0-9._-]{0,127}(?![\w.-])"
)


def _secret_key(name: str) -> bool:
    return name in {"卡号", "安全码"} or re.sub(r"[^a-z0-9]", "", name.lower()) in _SECRET_KEYS


def _card_spans(text: str):
    from .adapters import validate_luhn

    handles = [match.span() for match in _OPAQUE_HANDLE.finditer(text)]
    for match in _PAN.finditer(text):
        if any(start <= match.start() and match.end() <= end for start, end in handles):
            continue
        digits = re.sub(r"[^0-9]", "", match.group())
        if validate_luhn(digits):
            yield match.span()


def _redact_spans(text, spans):
    pieces = []
    cursor = 0
    for start, end in sorted(spans):
        if start >= cursor:
            pieces.extend((text[cursor:start], REDACTED))
        cursor = max(cursor, end)
    return "".join((*pieces, text[cursor:]))


def redact_secret_text(text: str, *, vault_literals: tuple[str, ...] = ()) -> str:
    """Remove secrets without creating any restorable placeholder."""
    _validate_text_input(text, allow_prefix=True)
    spans = list(_card_spans(text))
    for regex in (_PAYMENT_ASSIGNMENT, _SECRET_ASSIGNMENT):
        spans.extend(match.span() for match in regex.finditer(text))
    spans.extend(_credential_spans(text))
    for literal in vault_literals:
        if not literal:
            raise PrivacyRefusal("empty known value")
        spans.extend(match.span() for match in re.finditer(re.escape(literal), text))
    return _redact_spans(text, spans)


def _credential_spans(text):
    from .adapters import DEFAULT_REGEX_PATTERNS

    for label in ("API_KEY", "PRIVATE_KEY", "JWT", "BEARER_TOKEN"):
        yield from (match.span() for match in re.finditer(DEFAULT_REGEX_PATTERNS[label], text))


def redact_secret_payload(value: Any, *, vault_literals: tuple[str, ...] = ()) -> Any:
    """Prepare JSON data for an irreversible sink such as a Memory write."""
    if isinstance(value, str):
        return redact_secret_text(value, vault_literals=vault_literals)
    if type(value) in (int, float):
        if type(value) is float and not math.isfinite(value):
            raise PrivacyRefusal("unsupported numeric content")
        return REDACTED if redact_secret_text(str(value), vault_literals=vault_literals) != str(value) else value
    if value is None or type(value) is bool:
        return value
    if isinstance(value, list):
        return [redact_secret_payload(item, vault_literals=vault_literals) for item in value]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str) or redact_secret_text(key, vault_literals=vault_literals) != key:
                raise PrivacyRefusal("sensitive or invalid structural key")
            out[key] = REDACTED if _secret_key(key) else redact_secret_payload(item, vault_literals=vault_literals)
        return out
    raise PrivacyRefusal("unsupported content")


class SecretStreamRedactor:
    """Buffer one logical SSE text stream so a split secret cannot escape as a prefix."""

    def __init__(self, *, vault_literals: tuple[str, ...] = (), max_chars: int = 1024 * 1024):
        self._vault_literals = vault_literals
        self._max_chars = max_chars
        self._chunks: list[str] = []
        self._size = 0
        self._closed = False

    def feed(self, delta: str) -> str:
        if self._closed:
            raise PrivacyRefusal("stream closed")
        try:
            _validate_text_input(delta, allow_prefix=True)
            if self._size + len(delta) > self._max_chars:
                raise PrivacyRefusal("stream exceeds redaction bound")
        except PrivacyRefusal:
            self.cancel()
            raise
        if delta:
            self._chunks.append(delta)
            self._size += len(delta)
        return ""

    def flush(self) -> str:
        if self._closed:
            raise PrivacyRefusal("stream closed")
        text = "".join(self._chunks)
        self.cancel()
        return redact_secret_text(text, vault_literals=self._vault_literals)

    def cancel(self) -> None:
        self._closed = True
        self._chunks.clear()


def _validate_text_input(text: Any, *, allow_prefix: bool = False) -> str:
    """Validate text is decodable non-binary UTF-8 without NUL bytes or reserved token prefixes."""
    if not isinstance(text, str) or "\x00" in text:
        raise PrivacyRefusal("unconvertible binary or non-text content")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise PrivacyRefusal("unconvertible binary or non-text content") from None
    if not allow_prefix and PREFIX in text:
        raise PrivacyRefusal("invalid or reserved input text")
    return text


@dataclass(frozen=True)
class Scope:
    principal: str
    profile: str
    account: str
    lineage: str
    generation: int

    def __post_init__(self):
        if not all(isinstance(v, str) and v for v in (self.principal, self.profile, self.account, self.lineage)) or type(self.generation) is not int or self.generation < 0:
            raise PrivacyRefusal("invalid host scope")


@dataclass(frozen=True)
class Hit:
    start: int
    end: int
    label: str


@dataclass(frozen=True)
class Entry:
    label: str
    value: str = field(repr=False)


class Vault:
    """One host-owned scope, memory only. Not a grant or persistence authority."""
    def __init__(self, scope: Scope, max_entries: int = 4096):
        if type(max_entries) is not int or max_entries < 1:
            raise PrivacyRefusal("invalid vault bound")
        self.scope = scope
        self._limit = max_entries
        self._entries: dict[str, Entry] = {}
        self._by_value: dict[str, str] = {}
        self._closed = False
        self._lock = RLock()

    def _check(self, scope: Scope) -> None:
        if self._closed or scope != self.scope:
            raise PrivacyRefusal("inactive or mismatched scope")

    def close(self):
        with self._lock:
            self._closed = True
            self._entries.clear()
            self._by_value.clear()

    def issue(self, scope: Scope, label: str, value: str) -> str:
        with self._lock:
            self._check(scope)
            if not isinstance(value, str) or not value or PREFIX in value or not LABEL.fullmatch(label) or label in SECRET_LABELS:
                raise PrivacyRefusal("unsupported sensitive value")
            if value in self._by_value:
                return self._by_value[value]
            if len(self._entries) >= self._limit:
                raise PrivacyRefusal("vault capacity exhausted")
            token = f"{PREFIX}{label}:{secrets.token_hex(16)}>>"
            while token in self._entries:
                token = f"{PREFIX}{label}:{secrets.token_hex(16)}>>"
            self._entries[token] = Entry(label, value)
            self._by_value[value] = token
            return token

    def resolve(self, scope: Scope, token: str, allow: Callable[[str, str], bool]) -> str:
        """Trusted caller supplies its current, destination-specific policy."""
        with self._lock:
            self._check(scope)
            entry = self._entries.get(token)
            if entry is None or allow(token, entry.label) is not True:
                raise PrivacyRefusal("placeholder not authorized")
            self._check(scope)
            return entry.value

    def has_token(self, scope: Scope, token: str) -> bool:
        """Return True iff token exists in this active vault for scope (no secret exposure)."""
        with self._lock:
            self._check(scope)
            return token in self._entries

    def token_label(self, scope: Scope, token: str) -> str | None:
        """Return token label for an active vault entry, or None if absent."""
        with self._lock:
            self._check(scope)
            entry = self._entries.get(token)
            return entry.label if entry is not None else None


def _merge(text: str, hits: list[Hit]) -> list[Hit]:
    for h in hits:
        if type(h.start) is not int or type(h.end) is not int or not 0 <= h.start < h.end <= len(text) or not LABEL.fullmatch(h.label):
            raise PrivacyRefusal("invalid detection span")
        if h.label in SECRET_LABELS:
            raise PrivacyRefusal("credential requires secure input")
    merged: list[Hit] = []
    for h in sorted(hits, key=lambda v: (v.start, -v.end, v.label)):
        if merged and h.start < merged[-1].end:
            prev = merged[-1]
            merged[-1] = Hit(prev.start, max(prev.end, h.end), prev.label if prev.label == h.label else "PII")
        else:
            merged.append(h)
    return merged


class Gateway:
    def __init__(self, vault: Vault, detect: Callable, known: tuple[tuple[str, str], ...] = ()):
        self.vault = vault
        self.detect = detect
        self.known = tuple(known)

    async def mask_text(self, scope: Scope, text: str) -> str:
        self.vault._check(scope)
        _validate_text_input(text, allow_prefix=False)
        hits = []
        for label, value in self.known:
            if not value:
                raise PrivacyRefusal("empty known value")
            hits.extend(Hit(m.start(), m.end(), label) for m in re.finditer(re.escape(value), text))
        if (any(hit.label in SECRET_LABELS for hit in hits) or _SECRET_ASSIGNMENT.search(text)
                or next(_credential_spans(text), None) is not None):
            raise PrivacyRefusal("credential requires secure input")
        payment = [match.span() for match in _PAYMENT_ASSIGNMENT.finditer(text)]
        if payment:
            text = _redact_spans(text, payment)
            hits = [Hit(m.start(), m.end(), label)
                    for label, value in self.known for m in re.finditer(re.escape(value), text)]
        try:
            hits.extend(await self.detect(text))
        except Exception:
            raise PrivacyRefusal("detector failed; request not prepared") from None
        # Keep the established BANK_CARD placeholder for authorized display. When
        # the detector misses a PAN, suppress it without minting a placeholder.
        missed_cards = [(a, b) for a, b in _card_spans(text)
                        if not any(h.start <= a and b <= h.end and h.label in {"BANK_CARD", "CREDIT_CARD"}
                                   for h in hits)]
        if missed_cards:
            hits = [h for h in hits if all(h.end <= a or b <= h.start for a, b in missed_cards)]
        spans = _merge(text, hits)
        pieces, cursor = [], 0
        ordered = [(h.start, h.end, h.label) for h in spans] + [(a, b, None) for a, b in missed_cards]
        for start, end, label in sorted(ordered):
            replacement = REDACTED if label is None else self.vault.issue(scope, label, text[start:end])
            pieces.extend((text[cursor:start], replacement))
            cursor = end
        self.vault._check(scope)
        pieces.append(text[cursor:])
        return "".join(pieces)

    async def mask_text_idempotent(
        self,
        scope: Scope,
        text: str,
        is_known_token: Callable[[str], bool],
    ) -> str:
        """Mask raw text while preserving active vault-owned tokens; refuse forged/unknown tokens."""
        self.vault._check(scope)
        _validate_text_input(text, allow_prefix=True)
        pieces: list[str] = []
        cursor = 0
        for match in TOKEN.finditer(text):
            before = text[cursor:match.start()]
            if before:
                pieces.append(await self.mask_text(scope, before))
            token = match.group()
            if is_known_token(token) is not True:
                raise PrivacyRefusal("invalid or reserved input text")
            pieces.append(token)
            cursor = match.end()
        if cursor == 0:
            return await self.mask_text(scope, text)
        tail = text[cursor:]
        if tail:
            pieces.append(await self.mask_text(scope, tail))
        self.vault._check(scope)
        return "".join(pieces)

    def restore(self, scope: Scope, text: str, allow: Callable[[str, str], bool]) -> str:
        self.vault._check(scope)
        if PREFIX in TOKEN.sub("", text):
            raise PrivacyRefusal("malformed placeholder")
        return TOKEN.sub(lambda m: self.vault.resolve(scope, m.group(), allow), text)

    async def mask_json(self, scope: Scope, value: Any) -> Any:
        """Scan values, reject sensitive keys/numeric representations; never rewrite schema keys."""
        if isinstance(value, str):
            return await self.mask_text(scope, value)
        if value is None or type(value) is bool:
            return value
        if type(value) in (int, float):
            if isinstance(value, float) and not math.isfinite(value):
                raise PrivacyRefusal("unsupported numeric content")
            if await self.mask_text(scope, str(value)) != str(value):
                raise PrivacyRefusal("sensitive numeric field needs a typed adapter")
            return value
        if isinstance(value, list):
            return [await self.mask_json(scope, item) for item in value]
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                if not isinstance(key, str) or await self.mask_text(scope, key) != key:
                    raise PrivacyRefusal("sensitive or invalid structural key")
                out[key] = REDACTED if _secret_key(key) else await self.mask_json(scope, item)
            return out
        raise PrivacyRefusal("unsupported content")

    async def prepare_messages(self, scope: Scope, messages: list[dict]) -> list[dict]:
        """Narrow text-only Chat Completions candidate, not an outbound transport hook."""
        out = []
        for row in messages:
            if not isinstance(row, dict) or set(row) - {"role", "content", "tool_calls", "tool_call_id", "name"} or row.get("role") not in {"system", "developer", "user", "assistant", "tool"}:
                raise PrivacyRefusal("unsupported message envelope")
            copy = dict(row)
            for key in ("name", "tool_call_id"):
                if key in row and (not isinstance(row[key], str) or await self.mask_text(scope, row[key]) != row[key]):
                    raise PrivacyRefusal("sensitive structural identifier")
            if "content" in row:
                if row["content"] is not None:
                    if not isinstance(row["content"], str):
                        raise PrivacyRefusal("non-text content not supported")
                    copy["content"] = await self.mask_text(scope, row["content"])
            if "tool_calls" in row:
                calls = []
                for call in row["tool_calls"]:
                    if set(call) != {"id", "type", "function"} or call["type"] != "function" or set(call["function"]) != {"name", "arguments"}:
                        raise PrivacyRefusal("unsupported tool call envelope")
                    fn = call["function"]
                    for item in (call["id"], fn["name"]):
                        if not isinstance(item, str) or await self.mask_text(scope, item) != item:
                            raise PrivacyRefusal("sensitive tool identifier")
                    try:
                        args = json.loads(fn["arguments"], object_pairs_hook=_unique_pairs)
                    except (ValueError, TypeError):
                        raise PrivacyRefusal("invalid tool JSON") from None
                    if not isinstance(args, dict):
                        raise PrivacyRefusal("tool arguments must be an object")
                    calls.append({**call, "function": {"name": fn["name"], "arguments": json.dumps(await self.mask_json(scope, args), ensure_ascii=False, allow_nan=False)}})
                copy["tool_calls"] = calls
            out.append(copy)
        self.vault._check(scope)
        return out


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PrivacyRefusal("duplicate JSON key")
        result[key] = value
    return result
