"""Isolated text privacy candidate. No runtime registration or external I/O."""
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
        try:
            hits.extend(await self.detect(text))
        except Exception:
            raise PrivacyRefusal("detector failed; request not prepared") from None
        spans = _merge(text, hits)
        pieces, cursor = [], 0
        for h in spans:
            pieces.extend((text[cursor:h.start], self.vault.issue(scope, h.label, text[h.start:h.end])))
            cursor = h.end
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
                out[key] = await self.mask_json(scope, item)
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
