"""Typed data models, secret scrubbing, and coverage invariants for V17M-W02 Personal Migration.

Strictly enforces:
- Read-only discovery item states:
  `{"discovered", "importable", "configured", "authorized", "probed", "verified", "unmigratable"}`
- Scopes: `{"user", "project", "profile"}`
- Auth requirements: `{"none", "reauth_required", "credential_ref"}` (ZERO raw tokens/keys/passwords)
- Honest coverage denominator retaining all unmigratable proprietary capabilities and unknown configs
- Explicit distinction between resumable native agent histories (`resumable_native`) and
  read-only artifact/summary imports (`readonly_artifact_summary`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    SECRET_FIELD_NAMES,
    contains_secret_literal,
    redact_secrets,
    sanitize_error_message,
    validate_plugin_id,
)
from adapters.plugin_gateway.contracts.manifest import CREDENTIAL_REF_ID_RE, SEMVER_RE

MIGRATION_CONTRACT_VERSION = "v17m-personal-migration/1"

MIGRATION_STATUSES = frozenset((
    "discovered",
    "importable",
    "configured",
    "authorized",
    "probed",
    "verified",
    "unmigratable",
))

MIGRATION_SCOPES = frozenset(("user", "project", "profile"))

AUTH_REQUIREMENTS = frozenset(("none", "reauth_required", "credential_ref"))

HISTORY_MODES = frozenset(("none", "resumable_native", "readonly_artifact_summary"))

DESTINATION_ROUTES = frozenset((
    "chat_history",
    "library",
    "memory_management",
    "capability_center",
))

MEMORY_LAYERS = frozenset((
    "layer_a_source",
    "layer_b_reading_record",
    "layer_c_derived_knowledge",
    "layer_d_published_skill",
))

ITEM_KINDS = frozenset((
    "mcp_server",
    "skill",
    "instruction",
    "memory_entry",
    "model_profile",
    "agent_harness",
    "agent_history",
    "workspace_material",
    "attachment",
    "routine",
    "proprietary_capability",
    "plugin",
    "unknown_config",
))


def resolve_destination_route(kind: str, sanitized_config: Mapping[str, Any] | None = None) -> str:
    """Route by the item kind and keep legacy instructions with classified entries in Memory."""
    if kind == "memory_entry":
        return "memory_management"
    if kind == "attachment":
        return "library"
    if kind == "agent_history":
        return "chat_history"
    if kind == "instruction" and isinstance(sanitized_config, Mapping) and sanitized_config.get("memory_entries"):
        return "memory_management"
    return "capability_center"


def build_dsh_resource_ref(
    resource_kind: str,
    identifier: str,
    filename: str,
) -> str:
    """Emit a canonical DSH preview URI (`mimi-resource://file/...` or `mimi-resource://artifact/...`)."""
    kind_seg = "artifact" if resource_kind == "artifact" else "file"
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "-", str(identifier or "item")).strip("-") or "item"
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path_name_only(filename)).strip("._") or "attachment"
    return f"mimi-resource://{kind_seg}/{safe_id}/{safe_name}"


def Path_name_only(raw: str) -> str:
    text = str(raw or "").replace("\\", "/")
    return text.rsplit("/", 1)[-1] or "attachment"

_EXTRA_SECRET_KEY_SUFFIXES = (
    "_key",
    "_token",
    "_secret",
    "_password",
    "_passwd",
    "_pwd",
    "_cookie",
    "_session",
    "_bearer",
    "_pat",
    "_jwt",
    "_credential",
    "_credentials",
)

_SAFE_KEY_ALLOWLIST = frozenset((
    "credential_ref",
    "credential_ref_id",
    "connection_key",
    "scope_key",
    "request_key",
    "idempotency_key",
    "identity_key",
    "dedup_tuple_key",
    "dedup_key",
    "subject_key",
    "group_key",
    "tool_key",
    "owner_key",
    "presentation_key",
    "item_id",
    "plugin_id",
    "session_id",
    "native_session_id",
    "external_session_id",
    "public_key_id",
))

_EXTRA_SECRET_VALUE_PATTERNS = (
    re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{12,})\b"),
    re.compile(r"\b(?:xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{20,})\b"),
    re.compile(r"\b(?:ntn_[A-Za-z0-9]{10,}|secret_[A-Za-z0-9]{10,}|glpat-[A-Za-z0-9_-]{10,})\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\bBasic\s+[A-Za-z0-9+/=]{12,}", re.IGNORECASE),
    re.compile(r"-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END\s+[A-Z0-9 ]*PRIVATE KEY-----|\Z)"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
)

_INLINE_CREDENTIAL = re.compile(
    r"""(?ix)\b(?:authorization|(?:set[-_])?cookies?|(?:x[-_])?api[-_]?key|"""
    r"""(?:access[-_]?|refresh[-_]?|id[-_]?|session[-_]?|auth[-_]?)token|"""
    r"""credential[-_]?(?:ref(?:[-_]?id)?|s)?|client[-_]?secret|private[-_]?key|"""
    r"""password|passwd|pwd|secret|passcode|otp|totp)\b["']?\s*[:=]"""
    r"""(?!\s*null\s*[,}])[ \t]*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\r\n,;}]+)"""
)
_INLINE_URL = re.compile(r"(?:https?|wss?)://[^\s\"'<>]+", re.IGNORECASE)
_CREDENTIAL_QUERY_KEYS = frozenset({"auth", "key", "sig", "signature", "x-amz-signature", "x-goog-signature"})


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def canonical_json_sha256(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


class PersonalMigrationError(ValueError):
    """Sanitized fail-closed error for personal workspace migration operations."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        safe_msg = sanitize_error_message(scrub_inline_secrets(str(message)), max_len=320)
        super().__init__(safe_msg)
        self.code = str(code or "E_MIGRATION_INVALID")
        self.message = safe_msg
        self.path = sanitize_error_message(scrub_inline_secrets(path), max_len=160) if path else None
        self.details = redact_secrets(dict(details)) if isinstance(details, Mapping) else {}

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.path:
            out["path"] = self.path
        if self.details:
            out["details"] = self.details
        return out


class SymlinkEscapeError(PersonalMigrationError):
    """Raised when a scan root or candidate path escapes the allowed scan roots."""

    def __init__(self, message: str, *, path: str | None = None, details: Mapping[str, Any] | None = None) -> None:
        super().__init__("E_SYMLINK_ESCAPE", message, path=path, details=details)


def is_secret_field_name(key: str) -> bool:
    if not isinstance(key, str) or not key:
        return False
    norm = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key.strip()).lower().replace("-", "_")
    if norm in _SAFE_KEY_ALLOWLIST:
        return False
    if norm in SECRET_FIELD_NAMES:
        return True
    if norm in ("x_api_key", "anthropic_auth_token", "openai_api_key", "anthropic_api_key", "gemini_api_key", "deepseek_api_key", "github_personal_access_token"):
        return True
    return any(norm.endswith(sfx) for sfx in _EXTRA_SECRET_KEY_SUFFIXES)


def has_raw_secret(value: Any) -> bool:
    if isinstance(value, str):
        if not value:
            return False
        if contains_secret_literal(value) or _INLINE_CREDENTIAL.search(value):
            return True
        if any(p.search(value) is not None for p in _EXTRA_SECRET_VALUE_PATTERNS):
            return True
        for url in _INLINE_URL.findall(value):
            try:
                parsed = urlsplit(url)
                if parsed.username or parsed.password:
                    return True
                for qk, qv in parse_qsl(parsed.query, keep_blank_values=True):
                    if (is_secret_field_name(qk) or qk.lower() in _CREDENTIAL_QUERY_KEYS) and qv:
                        return True
            except ValueError:
                return True
        return False
    if isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str) and (has_raw_secret(k) or (is_secret_field_name(k) and v not in (None, "", False))):
                return True
            if has_raw_secret(v):
                return True
        return False
    if isinstance(value, (list, tuple)):
        return any(has_raw_secret(v) for v in value)
    return False


def scrub_inline_secrets(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    out = text
    for pat in _EXTRA_SECRET_VALUE_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    # Scrub URL userinfo or secret query parameters if embedded in text
    def _clean_url_match(match: re.Match[str]) -> str:
        raw_url = match.group(0)
        cleaned, _ = scrub_url(raw_url)
        return cleaned

    out = _INLINE_URL.sub(_clean_url_match, out)
    return _INLINE_CREDENTIAL.sub("[REDACTED]", out)


def scrub_url(url: str) -> tuple[str, list[str]]:
    """Strip embedded credentials and secret query parameters from a URL."""
    if not isinstance(url, str) or not url.strip():
        return ("", [])
    redacted_keys: list[str] = []
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return ("[REDACTED_URL]", ["url"])

    netloc = parsed.hostname or ""
    if ":" in netloc:
        netloc = f"[{netloc}]"
    if port is not None:
        netloc = f"{netloc}:{port}"
    if parsed.username is not None or parsed.password is not None:
        redacted_keys.append("url.userinfo")

    clean_query_pairs: list[tuple[str, str]] = []
    for qk, qv in parse_qsl(parsed.query, keep_blank_values=True):
        if has_raw_secret(qk):
            redacted_keys.append("url.query.[REDACTED]")
        elif is_secret_field_name(qk) or qk.lower() in _CREDENTIAL_QUERY_KEYS or has_raw_secret(qv):
            redacted_keys.append(f"url.query.{qk}")
        else:
            clean_query_pairs.append((qk, qv))

    clean_query = urlencode(clean_query_pairs)
    if parsed.fragment:
        redacted_keys.append("url.fragment")
    rebuilt = urlunsplit((parsed.scheme, netloc, parsed.path, clean_query, ""))
    if has_raw_secret(rebuilt):
        return ("[REDACTED_URL]", redacted_keys or ["url"])
    return (rebuilt, redacted_keys)


def is_valid_credential_ref(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        return False
    if has_raw_secret(value):
        return False
    return CREDENTIAL_REF_ID_RE.fullmatch(value) is not None


def scrub_config_object(
    raw: Any,
    *,
    path: str = "$",
) -> tuple[Any, list[str], str | None]:
    """Recursively strip source credentials, including source credential handles.

    The third return value is always None, preserving the public tuple shape.
    NEVER includes any raw secret key or secret value in `sanitized_value`.
    """
    redacted_paths: list[str] = []

    def _walk(val: Any, cur_path: str) -> Any:
        if val is None or isinstance(val, (bool, int, float)):
            return val
        if isinstance(val, str):
            if "://" in val and val.strip().startswith(("http://", "https://", "ws://", "wss://")):
                cleaned_url, url_redacted = scrub_url(val)
                for rk in url_redacted:
                    redacted_paths.append(f"{cur_path}.{rk}")
                return cleaned_url
            if has_raw_secret(val):
                redacted_paths.append(cur_path)
                return "[REDACTED]"
            return val
        if isinstance(val, (list, tuple)):
            out_list = []
            i = 0
            while i < len(val):
                item = val[i]
                # Scrub CLI flags like `--api-key sk-...` or `--token=...`
                if isinstance(item, str):
                    eq_idx = item.find("=")
                    if item.startswith("-") and eq_idx != -1:
                        flag_name = item[:eq_idx].lstrip("-")
                        flag_val = item[eq_idx + 1:]
                        if is_secret_field_name(flag_name) or has_raw_secret(flag_val):
                            redacted_paths.append(f"{cur_path}[{i}].{flag_name}")
                            i += 1
                            continue
                    elif item.startswith("-") and is_secret_field_name(item.lstrip("-")):
                        redacted_paths.append(f"{cur_path}[{i}].{item.lstrip('-')}")
                        # Skip both the secret flag and its following argument value if present
                        if i + 1 < len(val) and isinstance(val[i + 1], str) and not str(val[i + 1]).startswith("-"):
                            i += 2
                        else:
                            i += 1
                        continue
                if isinstance(item, str) and has_raw_secret(item):
                    redacted_paths.append(f"{cur_path}[{i}]")
                else:
                    out_list.append(_walk(item, f"{cur_path}[{i}]"))
                i += 1
            return out_list
        if isinstance(val, Mapping):
            out_map: dict[str, Any] = {}
            for raw_k, raw_v in val.items():
                if not isinstance(raw_k, str):
                    continue
                if has_raw_secret(raw_k):
                    redacted_paths.append(f"{cur_path}.[REDACTED]")
                    continue
                if raw_k in ("__proto__", "constructor", "prototype", "runtime_state"):
                    continue
                sub_path = f"{cur_path}.{raw_k}" if cur_path != "$" else raw_k
                normalized_key = re.sub(r"[-_]", "", raw_k).lower()
                if normalized_key in ("credentialref", "credentialrefid", "headers", "env", "explicitenvallowlist"):
                    if raw_v:
                        redacted_paths.append(sub_path)
                    continue
                if is_secret_field_name(raw_k):
                    if raw_v not in (None, "", False, [], {}):
                        redacted_paths.append(sub_path)
                    continue
                if isinstance(raw_v, str) and has_raw_secret(raw_v):
                    if "://" in raw_v and raw_v.strip().startswith(("http://", "https://")):
                        cleaned_url, url_redacted = scrub_url(raw_v)
                        for rk in url_redacted:
                            redacted_paths.append(f"{sub_path}.{rk}")
                        out_map[raw_k] = cleaned_url
                    else:
                        redacted_paths.append(sub_path)
                    continue
                out_map[raw_k] = _walk(raw_v, sub_path)
            return out_map
        return scrub_inline_secrets(str(val))

    sanitized = _walk(raw, path)
    return sanitized, sorted(set(redacted_paths)), None


def assert_zero_secrets(value: Any, path: str = "$") -> None:
    """Fail closed if any field name or string literal in `value` carries a raw secret."""
    if isinstance(value, str):
        if has_raw_secret(value):
            raise PersonalMigrationError(
                "E_SECRET_LEAK_BLOCKED",
                "Raw secret or token literal is strictly forbidden in migration records",
                path=path,
            )
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if has_raw_secret(k):
                raise PersonalMigrationError("E_SECRET_LEAK_BLOCKED", "Secret literal in migration field name", path=path)
            if isinstance(k, str) and is_secret_field_name(k):
                raise PersonalMigrationError(
                    "E_SECRET_LEAK_BLOCKED",
                    f"Secret field {k!r} is strictly forbidden in migration records",
                    path=f"{path}.{k}",
                )
            assert_zero_secrets(v, f"{path}.{k}")
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            assert_zero_secrets(item, f"{path}[{idx}]")


def normalize_semver_or_default(raw_version: Any, default: str = "1.0.0") -> str:
    if isinstance(raw_version, str):
        cand = raw_version.strip().lstrip("vV")
        if SEMVER_RE.fullmatch(cand):
            return cand
        parts = re.findall(r"\d+", cand)
        if len(parts) >= 3:
            rebuilt = f"{int(parts[0])}.{int(parts[1])}.{int(parts[2])}"
            if SEMVER_RE.fullmatch(rebuilt):
                return rebuilt
        if len(parts) == 2:
            return f"{int(parts[0])}.{int(parts[1])}.0"
        if len(parts) == 1:
            return f"{int(parts[0])}.0.0"
    return default


def slugify_plugin_segment(raw: str, *, fallback: str = "item", max_len: int = 40) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").strip().lower())
    cleaned = re.sub(r"[-_]{2,}", "-", cleaned).strip("-_")
    if not cleaned:
        cleaned = fallback
    if not cleaned[0].isalnum():
        cleaned = f"x{cleaned}"
    cleaned = cleaned[:max_len].rstrip("-_")
    if not cleaned or not cleaned[-1].isalnum():
        cleaned = f"{cleaned}0" if cleaned else fallback
    if len(cleaned) == 1 and not cleaned.isalnum():
        cleaned = fallback
    return cleaned


def build_migrated_plugin_id(
    source_client: str,
    scope: str,
    kind: str,
    name: str,
) -> str:
    """Build a canonical W01-compatible `plugin_id` (`mig.<client>.<scope>.<slug>`)."""
    client_seg = slugify_plugin_segment(source_client, fallback="host", max_len=20)
    scope_seg = slugify_plugin_segment(scope, fallback="user", max_len=12)
    kind_prefix = {
        "mcp_server": "mcp",
        "skill": "skill",
        "instruction": "inst",
        "model_profile": "model",
        "agent_harness": "agent",
        "agent_history": "hist",
        "workspace_material": "mat",
        "routine": "routine",
        "plugin": "pkg",
    }.get(kind, "item")
    name_seg = slugify_plugin_segment(f"{kind_prefix}-{name}", fallback=kind_prefix, max_len=48)
    candidate = f"mig.{client_seg}.{scope_seg}.{name_seg}"
    return validate_plugin_id(candidate, "$.target_plugin_id")


def _identity_key(principal: str, profile: str) -> str:
    return ":".join(part.replace("%", "%25").replace(":", "%3A") for part in (principal, profile))


def resolve_caller_identity(identity: Any) -> dict[str, Any]:
    """Fail-closed normalization of caller identity (supports UI26 request.auth dicts and HostIdentity)."""
    if identity is None:
        raise PersonalMigrationError("E_AUTH_REQUIRED", "Authenticated host identity is required")

    if isinstance(identity, Mapping):
        if identity.get("authenticated") is not True:
            raise PersonalMigrationError("E_AUTH_REQUIRED", "Host session is not authenticated")
        principal = str(identity.get("principal") or "").strip()
        profile = str(identity.get("profile") or "").strip()
        if not principal or not profile:
            raise PersonalMigrationError("E_AUTH_REQUIRED", "Authenticated principal and profile are required")
        account = str(identity.get("account") or profile).strip()
        task_scope = str(identity.get("task_scope") or "default").strip()
        gen_raw = identity.get("generation", 1)
        generation = int(gen_raw) if isinstance(gen_raw, int) and not isinstance(gen_raw, bool) and gen_raw >= 1 else 1
        return {
            "principal": principal,
            "profile": profile,
            "account": account,
            "task_scope": task_scope,
            "generation": generation,
            "identity_key": _identity_key(principal, profile),
        }

    principal = str(getattr(identity, "principal", "") or "").strip()
    profile = str(getattr(identity, "profile", "") or "").strip()
    if principal and profile:
        account = str(getattr(identity, "account", "") or profile).strip()
        task_scope = str(getattr(identity, "task_scope", "") or "default").strip()
        gen_raw = getattr(identity, "generation", 1)
        generation = int(gen_raw) if isinstance(gen_raw, int) and not isinstance(gen_raw, bool) and gen_raw >= 1 else 1
        return {
            "principal": principal,
            "profile": profile,
            "account": account,
            "task_scope": task_scope,
            "generation": generation,
            "identity_key": _identity_key(principal, profile),
        }

    raise PersonalMigrationError("E_AUTH_REQUIRED", "Unsupported or unauthenticated host identity")


@dataclass(frozen=True)
class MigrationItem:
    item_id: str
    source_client: str
    kind: str
    name: str
    version: str
    scope: str
    provider: str
    capabilities: tuple[str, ...]
    auth_requirement: str
    migration_method: str
    status: str
    blocker: str | None = None
    rollback: str = "remove_created_binding_preserve_existing"
    source_host: str = "local-host"
    alias: str | None = None
    account: str | None = None
    project_ref: str | None = None
    profile_ref: str | None = None
    credential_ref: str | None = None
    history_mode: str = "none"
    target_plugin_id: str | None = None
    sanitized_config: dict[str, Any] = field(default_factory=dict)
    redacted_secret_keys: tuple[str, ...] = ()
    source_locator: str | None = None
    config_fingerprint: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.capabilities, list):
            object.__setattr__(self, "capabilities", tuple(str(c) for c in self.capabilities))
        if isinstance(self.redacted_secret_keys, list):
            object.__setattr__(self, "redacted_secret_keys", tuple(str(k) for k in self.redacted_secret_keys))
        if not isinstance(self.item_id, str) or not self.item_id.strip():
            raise PersonalMigrationError("E_BAD_MANIFEST", "item_id must be a non-empty string", path="$.item_id")
        if self.scope not in MIGRATION_SCOPES:
            raise PersonalMigrationError("E_BAD_MANIFEST", f"Invalid scope {self.scope!r}", path="$.scope")
        if self.auth_requirement not in AUTH_REQUIREMENTS:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Invalid auth_requirement {self.auth_requirement!r}",
                path="$.auth_requirement",
            )
        if self.status not in MIGRATION_STATUSES:
            raise PersonalMigrationError("E_BAD_MANIFEST", f"Invalid status {self.status!r}", path="$.status")
        if self.history_mode not in HISTORY_MODES:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Invalid history_mode {self.history_mode!r}",
                path="$.history_mode",
            )
        if self.kind not in ITEM_KINDS:
            raise PersonalMigrationError("E_BAD_MANIFEST", f"Invalid item kind {self.kind!r}", path="$.kind")
        if self.status == "unmigratable" and (not self.blocker or not str(self.blocker).strip()):
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                "Unmigratable items must carry an explicit non-empty blocker",
                path="$.blocker",
            )
        if self.credential_ref is not None and not is_valid_credential_ref(self.credential_ref):
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                "credential_ref must be a safe non-secret identifier",
                path="$.credential_ref",
            )
        assert_zero_secrets(self.sanitized_config, "$.sanitized_config")
        if self.blocker:
            assert_zero_secrets(self.blocker, "$.blocker")
        if not self.config_fingerprint:
            fp = canonical_json_sha256({
                "kind": self.kind,
                "provider": self.provider,
                "name": self.name,
                "version": self.version,
                "capabilities": list(self.capabilities),
                "auth_requirement": self.auth_requirement,
                "credential_ref": self.credential_ref,
                "history_mode": self.history_mode,
                "sanitized_config": self.sanitized_config,
            })
            object.__setattr__(self, "config_fingerprint", fp)

    def with_status(
        self,
        status: str,
        *,
        blocker: str | None = None,
        credential_ref: str | None = None,
        auth_requirement: str | None = None,
        rollback: str | None = None,
    ) -> "MigrationItem":
        return MigrationItem(
            item_id=self.item_id,
            source_client=self.source_client,
            kind=self.kind,
            name=self.name,
            version=self.version,
            scope=self.scope,
            provider=self.provider,
            capabilities=self.capabilities,
            auth_requirement=auth_requirement if auth_requirement is not None else self.auth_requirement,
            migration_method=self.migration_method,
            status=status,
            blocker=blocker if blocker is not None else self.blocker,
            rollback=rollback if rollback is not None else self.rollback,
            source_host=self.source_host,
            alias=self.alias,
            account=self.account,
            project_ref=self.project_ref,
            profile_ref=self.profile_ref,
            credential_ref=credential_ref if credential_ref is not None else self.credential_ref,
            history_mode=self.history_mode,
            target_plugin_id=self.target_plugin_id,
            sanitized_config=dict(self.sanitized_config),
            redacted_secret_keys=self.redacted_secret_keys,
            source_locator=self.source_locator,
            config_fingerprint=self.config_fingerprint,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "item_id": self.item_id,
            "source_client": self.source_client,
            "source_host": self.source_host,
            "kind": self.kind,
            "name": self.name,
            "alias": self.alias,
            "version": self.version,
            "scope": self.scope,
            "account": self.account,
            "project_ref": self.project_ref,
            "profile_ref": self.profile_ref,
            "provider": self.provider,
            "capabilities": list(self.capabilities),
            "auth_requirement": self.auth_requirement,
            "credential_ref": self.credential_ref,
            "migration_method": self.migration_method,
            "status": self.status,
            "blocker": self.blocker,
            "rollback": self.rollback,
            "history_mode": self.history_mode,
            "target_plugin_id": self.target_plugin_id,
            "sanitized_config": dict(self.sanitized_config),
            "redacted_secret_keys": list(self.redacted_secret_keys),
            "source_locator": self.source_locator,
            "config_fingerprint": self.config_fingerprint,
        }
        assert_zero_secrets(payload, f"$.items[{self.item_id}]")
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "MigrationItem":
        if not isinstance(payload, Mapping):
            raise PersonalMigrationError("E_BAD_MANIFEST", "MigrationItem must be a JSON object")
        clean_cfg, _, _ = scrub_config_object(payload.get("sanitized_config") or {}, path="$.sanitized_config")
        return cls(
            item_id=str(payload.get("item_id") or ""),
            source_client=str(payload.get("source_client") or "unknown"),
            source_host=str(payload.get("source_host") or "local-host"),
            kind=str(payload.get("kind") or "unknown_config"),
            name=str(payload.get("name") or ""),
            alias=payload.get("alias"),
            version=str(payload.get("version") or "0.0.0"),
            scope=str(payload.get("scope") or "user"),
            account=payload.get("account"),
            project_ref=payload.get("project_ref"),
            profile_ref=payload.get("profile_ref"),
            provider=str(payload.get("provider") or "unknown"),
            capabilities=tuple(payload.get("capabilities") or ()),
            auth_requirement=str(payload.get("auth_requirement") or "none"),
            credential_ref=payload.get("credential_ref"),
            migration_method=str(payload.get("migration_method") or "unsupported"),
            status=str(payload.get("status") or "discovered"),
            blocker=payload.get("blocker"),
            rollback=str(payload.get("rollback") or "remove_created_binding_preserve_existing"),
            history_mode=str(payload.get("history_mode") or "none"),
            target_plugin_id=payload.get("target_plugin_id"),
            sanitized_config=clean_cfg if isinstance(clean_cfg, dict) else {},
            redacted_secret_keys=tuple(payload.get("redacted_secret_keys") or ()),
            source_locator=payload.get("source_locator"),
            config_fingerprint=str(payload.get("config_fingerprint") or ""),
        )


@dataclass(frozen=True)
class BlockedPathRecord:
    locator: str
    reason: str
    code: str = "E_SYMLINK_ESCAPE"

    def to_dict(self) -> dict[str, str]:
        return {
            "locator": self.locator,
            "reason": self.reason,
            "code": self.code,
        }


@dataclass(frozen=True)
class CoverageSummary:
    total_discovered: int
    coverage_denominator: int
    migratable_count: int
    unmigratable_count: int
    reauth_required_count: int
    resumable_native_histories: int
    readonly_artifact_histories: int
    verified_count: int
    migratable_ratio: float
    status_counts: dict[str, int]
    unmigratable_gaps: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_discovered": self.total_discovered,
            "coverage_denominator": self.coverage_denominator,
            "migratable_count": self.migratable_count,
            "unmigratable_count": self.unmigratable_count,
            "reauth_required_count": self.reauth_required_count,
            "resumable_native_histories": self.resumable_native_histories,
            "readonly_artifact_histories": self.readonly_artifact_histories,
            "verified_count": self.verified_count,
            "migratable_ratio": round(self.migratable_ratio, 6),
            "status_counts": dict(self.status_counts),
            "unmigratable_gaps": [dict(g) for g in self.unmigratable_gaps],
        }


def compute_coverage_summary(items: Sequence[MigrationItem]) -> CoverageSummary:
    """Compute honest coverage metrics without ever hiding or dropping unmigratable items."""
    status_counts = {st: 0 for st in sorted(MIGRATION_STATUSES)}
    unmigratable_gaps: list[dict[str, Any]] = []
    reauth_count = 0
    resumable_count = 0
    readonly_hist_count = 0
    verified_count = 0

    for item in items:
        status_counts[item.status] = status_counts.get(item.status, 0) + 1
        if item.auth_requirement == "reauth_required":
            reauth_count += 1
        if item.history_mode == "resumable_native":
            resumable_count += 1
        elif item.history_mode == "readonly_artifact_summary":
            readonly_hist_count += 1
        if item.status == "verified":
            verified_count += 1
        if item.status == "unmigratable":
            unmigratable_gaps.append({
                "item_id": item.item_id,
                "source_client": item.source_client,
                "kind": item.kind,
                "name": item.name,
                "scope": item.scope,
                "provider": item.provider,
                "blocker": item.blocker,
            })

    total = len(items)
    # Invariant: unmigratable items ALWAYS stay in coverage_denominator!
    denominator = total
    unmigratable_count = len(unmigratable_gaps)
    migratable_count = total - unmigratable_count
    ratio = (migratable_count / denominator) if denominator > 0 else 1.0

    return CoverageSummary(
        total_discovered=total,
        coverage_denominator=denominator,
        migratable_count=migratable_count,
        unmigratable_count=unmigratable_count,
        reauth_required_count=reauth_count,
        resumable_native_histories=resumable_count,
        readonly_artifact_histories=readonly_hist_count,
        verified_count=verified_count,
        migratable_ratio=ratio,
        status_counts=status_counts,
        unmigratable_gaps=tuple(unmigratable_gaps),
    )


@dataclass(frozen=True)
class ScanReport:
    scan_id: str
    scanned_at: str
    host_label: str
    allowed_roots: tuple[str, ...]
    items: tuple[MigrationItem, ...]
    blocked_paths: tuple[BlockedPathRecord, ...]
    coverage: CoverageSummary
    scan_digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_version": MIGRATION_CONTRACT_VERSION,
            "scan_id": self.scan_id,
            "scanned_at": self.scanned_at,
            "host_label": self.host_label,
            "allowed_roots": list(self.allowed_roots),
            "items": [item.to_dict() for item in self.items],
            "blocked_paths": [b.to_dict() for b in self.blocked_paths],
            "coverage": self.coverage.to_dict(),
            "scan_digest": self.scan_digest,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ScanReport":
        if not isinstance(payload, Mapping):
            raise PersonalMigrationError("E_BAD_MANIFEST", "ScanReport must be a JSON object")
        items = tuple(MigrationItem.from_dict(raw) for raw in (payload.get("items") or ()))
        blocked = tuple(
            BlockedPathRecord(
                locator=str(b.get("locator") or ""),
                reason=str(b.get("reason") or "blocked"),
                code=str(b.get("code") or "E_SYMLINK_ESCAPE"),
            )
            for b in (payload.get("blocked_paths") or ())
            if isinstance(b, Mapping)
        )
        cov = compute_coverage_summary(items)
        digest = str(payload.get("scan_digest") or canonical_json_sha256([i.to_dict() for i in items]))
        return cls(
            scan_id=str(payload.get("scan_id") or f"scan-{digest[7:19]}"),
            scanned_at=str(payload.get("scanned_at") or utc_now_iso()),
            host_label=str(payload.get("host_label") or "local-host"),
            allowed_roots=tuple(str(r) for r in (payload.get("allowed_roots") or ())),
            items=items,
            blocked_paths=blocked,
            coverage=cov,
            scan_digest=digest,
        )
