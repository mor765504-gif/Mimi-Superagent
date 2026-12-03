"""Canonical PluginDescriptor, SourceRef, CapabilityDeclaration, CredentialRef, and UiEntry contracts.

Aligns with DSH `@deepseek-ai/dsh-package-manifest` & `@deepseek-ai/dsh-plugin-market-index`
(commit 4b399c39) and Mimi SEAM-V17P fail-closed validation rules.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from .errors import (
    CONTRACT_VERSION,
    MCP_APP_PROTOCOL_VERSION,
    PluginContractError,
    SECRET_FIELD_NAMES,
    check_json_value,
    contains_secret_literal,
    contains_shell_interpolation,
    freeze_value,
    has_path_traversal,
    require_bool,
    require_cond,
    require_mapping,
    require_nonblank_str,
    thaw_value,
)

SUPPORTED_SOURCE_KINDS = frozenset((
    "npm", "git", "tarball", "local", "remote_mcp", "first_party",
))
SUPPORTED_RUNTIME_KINDS = frozenset((
    "mcp", "dsh-native", "hermes-native", "external-agent",
))
SUPPORTED_PLATFORMS = frozenset((
    "darwin", "linux", "win32",
    "darwin-arm64", "darwin-x64",
    "linux-x64", "linux-arm64",
    "win32-x64",
))
SUPPORTED_CAPABILITY_KINDS = frozenset((
    "tool", "resource", "prompt", "mcp_app", "service",
))
SUPPORTED_GRANT_SCOPES = frozenset((
    "tool.invoke",
    "resource.read",
    "prompt.read",
    "network.egress",
    "fs.read",
    "fs.write",
    "credential.use",
    "ui.render",
    "process.spawn",
    "build.script",
))
SUPPORTED_AUTH_MODES = frozenset((
    "oauth", "api_key_ref", "bearer_ref", "mtls_ref", "session_broker",
))
SUPPORTED_HOST_FEATURES = frozenset((
    "mcp.stdio",
    "mcp.streamable_http",
    "mcp.apps",
    "dsh.cordis.minimal",
    "hermes.native_tool",
    "external_agent.port",
))
COMPATIBILITY_CLASSES = frozenset((
    "standard_mcp",
    "declarative_bundle",
    "tested_native_cordis",
    "hermes_native",
    "external_agent",
    "unsupported",
))

# Strict plugin slug: lowercase alnum segments separated by single '.', '-', or '_'.
# Disallows '/', '\\', '..', leading/trailing punctuation, whitespace, shell chars.
PLUGIN_ID_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_-]{0,62}[a-z0-9])?)*$"
)
PLUGIN_ID_MAX_LEN = 128

# DSH npm package name grammar (packages/util/plugin-market-index/src/index.ts).
NPM_PACKAGE_NAME_RE = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$"
)
NPM_PACKAGE_NAME_MAX_LEN = 214

# Exact SemVer 2.0.0 grammar matching DSH plugin-market-index.
_NUMERIC = r"(?:0|[1-9]\d*)"
_PRERELEASE_PART = rf"(?:{_NUMERIC}|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
SEMVER_RE = re.compile(
    rf"^{_NUMERIC}\.{_NUMERIC}\.{_NUMERIC}"
    rf"(?:-{_PRERELEASE_PART}(?:\.{_PRERELEASE_PART})*)?"
    rf"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)

# Bounded SemVer range comparator grammar (supports ||, ^, ~, >=, <=, >, <, =, x-ranges, *).
_SEMVER_COMPARATOR = (
    r"(?:>=|<=|>|<|=|\^|~)?"
    r"(?:\*|[0-9]+(?:\.(?:[0-9]+|x|X|\*)(?:\.(?:[0-9]+|x|X|\*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)?)?)"
)
SEMVER_RANGE_RE = re.compile(
    rf"^\s*(?:{_SEMVER_COMPARATOR}(?:\s+{_SEMVER_COMPARATOR})*)(?:\s*\|\|\s*{_SEMVER_COMPARATOR}(?:\s+{_SEMVER_COMPARATOR})*)*\s*$"
)

COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(
    r"^(?:sha256:[0-9a-f]{64}|sha512:[0-9a-f]{128}|sha256-[A-Za-z0-9+/]{43}=|sha512-[A-Za-z0-9+/]{86}==)$"
)
PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._@+-]+$")
RAW_CAPABILITY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
CREDENTIAL_REF_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")
UI_RESOURCE_URI_RE = re.compile(r"^ui://([a-zA-Z0-9._-]+)(/[^\s\x00-\x1f\x7f]*)?$")
MCP_APPS_MIME_RE = re.compile(r'^text/html\s*;\s*profile\s*=\s*"?mcp-app"?$', re.IGNORECASE)

_ALLOWED_UI_SANDBOX_TOKENS = frozenset(("allow-scripts",))
_FORBIDDEN_UI_SANDBOX_TOKENS = frozenset((
    "allow-same-origin",
    "allow-top-navigation",
    "allow-top-navigation-by-user-activation",
    "allow-popups",
    "allow-popups-to-escape-sandbox",
    "allow-modals",
    "allow-pointer-lock",
))
_LOOPBACK_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))

_JSON_SCHEMA_TYPES = frozenset(("object", "array", "string", "number", "integer", "boolean", "null"))


def validate_plugin_id(value: str, path: str = "$.plugin_id") -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=PLUGIN_ID_MAX_LEN)
    if has_path_traversal(text_val) or not PLUGIN_ID_RE.fullmatch(text_val):
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "plugin_id must match strict slug pattern without path traversal",
            path=path,
        )
    return text_val


def validate_semver(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=128)
    if not SEMVER_RE.fullmatch(text_val):
        raise PluginContractError("E_BAD_MANIFEST", "Expected exact SemVer 2.0.0 version", path=path)
    return text_val


def validate_semver_range(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=128)
    if text_val.strip().startswith("workspace:"):
        raise PluginContractError("E_BAD_MANIFEST", "workspace: ranges are forbidden", path=path)
    if not SEMVER_RANGE_RE.fullmatch(text_val):
        raise PluginContractError("E_BAD_MANIFEST", "Invalid SemVer range", path=path)
    return text_val.strip()


def _validate_relative_posix_path(value: str, path: str) -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=512)
    if has_path_traversal(text_val) or text_val.startswith("/"):
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "Relative POSIX path must not be absolute or contain '..' traversal",
            path=path,
        )
    segments = text_val.split("/")
    for seg in segments:
        if seg in ("", ".", "..") or not PATH_SEGMENT_RE.fullmatch(seg):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Path segments must be safe POSIX identifiers without '.' or '..'",
                path=path,
            )
    return text_val


def _validate_credential_free_url(
    value: str,
    path: str,
    *,
    allow_http_loopback: bool = False,
    allow_http: bool = False,
    forbid_query_fragment: bool = False,
) -> str:
    text_val = require_nonblank_str(value, path, code="E_BAD_MANIFEST", max_len=2048)
    if contains_shell_interpolation(text_val):
        raise PluginContractError("E_BAD_MANIFEST", "URL must not contain shell interpolation characters", path=path)
    if contains_secret_literal(text_val):
        raise PluginContractError("E_BAD_MANIFEST", "URL must not contain embedded secrets", path=path)
    parsed = urlsplit(text_val)
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme == "http" and allow_http_loopback and parsed.hostname in _LOOPBACK_HOSTS:
        pass
    elif parsed.scheme not in allowed_schemes:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"URL scheme {parsed.scheme!r} is not permitted",
            path=path,
        )
    if not parsed.hostname:
        raise PluginContractError("E_BAD_MANIFEST", "URL must include a hostname", path=path)
    if parsed.username is not None or parsed.password is not None:
        raise PluginContractError("E_BAD_MANIFEST", "URL must not contain credentials", path=path)
    if forbid_query_fragment and (parsed.query or parsed.fragment or "?" in text_val or "#" in text_val):
        raise PluginContractError("E_BAD_MANIFEST", "URL must not contain query or fragment", path=path)
    if has_path_traversal(parsed.path):
        raise PluginContractError("E_BAD_MANIFEST", "URL path must not contain '..' traversal", path=path)
    return text_val


def _validate_json_schema(schema, path: str) -> Mapping:
    obj = require_mapping(schema, path, code="E_BAD_MANIFEST")
    check_json_value(obj, path, code="E_BAD_MANIFEST")
    schema_type = obj.get("type")
    if schema_type is not None:
        if isinstance(schema_type, str):
            require_cond(
                schema_type in _JSON_SCHEMA_TYPES,
                "E_BAD_MANIFEST",
                f"Unknown JSON Schema type {schema_type!r}",
                path=f"{path}.type",
            )
        elif isinstance(schema_type, (list, tuple)) and schema_type:
            for idx, item in enumerate(schema_type):
                require_cond(
                    isinstance(item, str) and item in _JSON_SCHEMA_TYPES,
                    "E_BAD_MANIFEST",
                    "Unknown JSON Schema type in union",
                    path=f"{path}.type[{idx}]",
                )
        else:
            raise PluginContractError("E_BAD_MANIFEST", "Invalid JSON Schema type field", path=f"{path}.type")
    if "properties" in obj:
        props = require_mapping(obj["properties"], f"{path}.properties", code="E_BAD_MANIFEST")
        for prop_name, prop_schema in props.items():
            require_mapping(prop_schema, f"{path}.properties.{prop_name}", code="E_BAD_MANIFEST")
    if "required" in obj:
        req = obj["required"]
        require_cond(
            isinstance(req, (list, tuple)) and all(isinstance(x, str) and x.strip() for x in req),
            "E_BAD_MANIFEST",
            "JSON Schema required must be an array of non-empty strings",
            path=f"{path}.required",
        )
    return obj


def _scan_declarative_payload(value, path: str, *, forbid_shell: bool = True) -> None:
    if isinstance(value, str):
        if contains_secret_literal(value):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Declarative payload must not contain raw secret or token literals",
                path=path,
            )
        if forbid_shell and contains_shell_interpolation(value):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Declarative bundle must not contain shell or executable interpolation",
                path=path,
            )
        if has_path_traversal(value):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Declarative payload must not contain path traversal",
                path=path,
            )
        return
    if isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in SECRET_FIELD_NAMES:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Raw secret field {k!r} is forbidden in declarative configuration",
                    path=f"{path}.{k}",
                )
            _scan_declarative_payload(v, f"{path}.{k}", forbid_shell=forbid_shell)
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan_declarative_payload(item, f"{path}[{idx}]", forbid_shell=forbid_shell)


@dataclass(frozen=True)
class SourceRef:
    kind: str
    digest: str | None = None
    commit: str | None = None
    url: str | None = None
    package_name: str | None = None
    registry: str | None = None
    path: str | None = None
    lock_digest: str | None = None

    def __post_init__(self):
        self.validate()

    def validate(self, path: str = "$.source_ref") -> None:
        if not isinstance(self.kind, str) or self.kind not in SUPPORTED_SOURCE_KINDS:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported source_kind {self.kind!r}",
                path=f"{path}.kind",
            )
        if self.digest is not None:
            dig = require_nonblank_str(self.digest, f"{path}.digest", code="E_BAD_MANIFEST", max_len=256)
            require_cond(
                DIGEST_RE.fullmatch(dig) is not None,
                "E_BAD_MANIFEST",
                "digest must be a pinned sha256/sha512 hex or SRI integrity hash",
                path=f"{path}.digest",
            )
        if self.lock_digest is not None:
            ldig = require_nonblank_str(self.lock_digest, f"{path}.lock_digest", code="E_BAD_MANIFEST", max_len=256)
            require_cond(
                DIGEST_RE.fullmatch(ldig) is not None,
                "E_BAD_MANIFEST",
                "lock_digest must be a pinned sha256/sha512 hex or SRI integrity hash",
                path=f"{path}.lock_digest",
            )
        if self.commit is not None:
            commit_val = require_nonblank_str(self.commit, f"{path}.commit", code="E_BAD_MANIFEST", max_len=64)
            require_cond(
                COMMIT_SHA_RE.fullmatch(commit_val) is not None,
                "E_BAD_MANIFEST",
                "git commit must be a lowercase 40-hex-digit SHA (floating refs/heads are forbidden)",
                path=f"{path}.commit",
            )
        if self.package_name is not None:
            pkg = require_nonblank_str(
                self.package_name, f"{path}.package_name", code="E_BAD_MANIFEST", max_len=NPM_PACKAGE_NAME_MAX_LEN
            )
            require_cond(
                NPM_PACKAGE_NAME_RE.fullmatch(pkg) is not None,
                "E_BAD_MANIFEST",
                "package_name must be a valid npm package name",
                path=f"{path}.package_name",
            )
        if self.registry is not None:
            _validate_credential_free_url(
                self.registry, f"{path}.registry", allow_http=True, forbid_query_fragment=True
            )

        if self.kind == "npm":
            require_cond(self.digest is not None, "E_BAD_MANIFEST", "npm source requires immutable digest", path=f"{path}.digest")
            require_cond(self.package_name is not None, "E_BAD_MANIFEST", "npm source requires package_name", path=f"{path}.package_name")
        elif self.kind == "git":
            require_cond(self.commit is not None, "E_BAD_MANIFEST", "git source requires 40-hex commit SHA", path=f"{path}.commit")
            require_cond(self.url is not None, "E_BAD_MANIFEST", "git source requires canonical https URL", path=f"{path}.url")
            url_val = _validate_credential_free_url(self.url, f"{path}.url", allow_http=False, forbid_query_fragment=True)
            parsed = urlsplit(url_val)
            require_cond(
                re.fullmatch(r"(?:/[^/]+){2,}", parsed.path) is not None,
                "E_BAD_MANIFEST",
                "git URL must name a repository with at least two path segments",
                path=f"{path}.url",
            )
            require_cond(
                not re.search(r"\.(?:tgz|tar\.gz)$", parsed.path, re.IGNORECASE),
                "E_BAD_MANIFEST",
                "git URL must name a repository, not a tarball",
                path=f"{path}.url",
            )
            if self.path is not None:
                _validate_relative_posix_path(self.path, f"{path}.path")
        elif self.kind == "tarball":
            require_cond(self.digest is not None, "E_BAD_MANIFEST", "tarball source requires immutable digest", path=f"{path}.digest")
            require_cond(self.url is not None, "E_BAD_MANIFEST", "tarball source requires URL", path=f"{path}.url")
            _validate_credential_free_url(self.url, f"{path}.url", allow_http_loopback=True, forbid_query_fragment=False)
        elif self.kind == "local":
            require_cond(self.digest is not None, "E_BAD_MANIFEST", "local source requires immutable digest", path=f"{path}.digest")
            require_cond(self.path is not None, "E_BAD_MANIFEST", "local source requires path", path=f"{path}.path")
            p = require_nonblank_str(self.path, f"{path}.path", code="E_BAD_MANIFEST", max_len=1024)
            require_cond(not has_path_traversal(p), "E_BAD_MANIFEST", "local path must not contain '..' traversal", path=f"{path}.path")
            require_cond(
                not contains_shell_interpolation(p),
                "E_BAD_MANIFEST",
                "local path must not contain shell metacharacters",
                path=f"{path}.path",
            )
        elif self.kind == "remote_mcp":
            require_cond(self.url is not None, "E_BAD_MANIFEST", "remote_mcp source requires endpoint URL", path=f"{path}.url")
            _validate_credential_free_url(self.url, f"{path}.url", allow_http_loopback=True, forbid_query_fragment=False)
        elif self.kind == "first_party":
            require_cond(self.digest is not None, "E_BAD_MANIFEST", "first_party source requires immutable digest", path=f"{path}.digest")
            if self.path is not None:
                _validate_relative_posix_path(self.path, f"{path}.path")

    @classmethod
    def from_dict(cls, payload, path: str = "$.source_ref") -> "SourceRef":
        obj = require_mapping(payload, path, code="E_BAD_MANIFEST")
        allowed = {"kind", "digest", "commit", "url", "package_name", "registry", "path", "lock_digest"}
        unknown = set(obj.keys()) - allowed
        if "ref" in unknown:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Floating git ref field is forbidden; pin an immutable 40-hex commit SHA",
                path=f"{path}.ref",
            )
        if unknown:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"Unknown source_ref fields: {sorted(unknown)}",
                path=path,
            )
        return cls(
            kind=obj.get("kind"),
            digest=obj.get("digest"),
            commit=obj.get("commit"),
            url=obj.get("url"),
            package_name=obj.get("package_name"),
            registry=obj.get("registry"),
            path=obj.get("path"),
            lock_digest=obj.get("lock_digest"),
        )

    def to_dict(self) -> dict:
        out = {"kind": self.kind}
        for key in ("digest", "commit", "url", "package_name", "registry", "path", "lock_digest"):
            val = getattr(self, key)
            if val is not None:
                out[key] = val
        return out


@dataclass(frozen=True)
class CapabilityDeclaration:
    raw_name: str
    kind: str
    input_schema: Mapping
    display_alias: str | None = None
    description: str | None = None
    output_schema: Mapping | None = None
    required: bool = True
    mutating: bool = False

    def __post_init__(self):
        object.__setattr__(self, "input_schema", freeze_value(self.input_schema))
        if self.output_schema is not None:
            object.__setattr__(self, "output_schema", freeze_value(self.output_schema))
        self.validate()

    def validate(self, path: str = "$.capabilities[]") -> None:
        raw = require_nonblank_str(self.raw_name, f"{path}.raw_name", code="E_BAD_MANIFEST", max_len=128)
        require_cond(
            RAW_CAPABILITY_NAME_RE.fullmatch(raw) is not None and not has_path_traversal(raw),
            "E_BAD_MANIFEST",
            "Capability raw_name must be a valid identifier without traversal",
            path=f"{path}.raw_name",
        )
        require_bool(self.required, f"{path}.required", code="E_BAD_MANIFEST")
        require_bool(self.mutating, f"{path}.mutating", code="E_BAD_MANIFEST")
        if not isinstance(self.kind, str) or self.kind not in SUPPORTED_CAPABILITY_KINDS:
            if self.required:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Unsupported required capability kind {self.kind!r}",
                    path=f"{path}.kind",
                )
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported capability kind {self.kind!r}",
                path=f"{path}.kind",
            )
        if self.display_alias is not None:
            alias = require_nonblank_str(self.display_alias, f"{path}.display_alias", code="E_BAD_MANIFEST", max_len=128)
            require_cond(
                not contains_secret_literal(alias),
                "E_BAD_MANIFEST",
                "display_alias must not contain secret literals",
                path=f"{path}.display_alias",
            )
        if self.description is not None:
            require_nonblank_str(self.description, f"{path}.description", code="E_BAD_MANIFEST", max_len=1024)
        _validate_json_schema(self.input_schema, f"{path}.input_schema")
        if self.output_schema is not None:
            _validate_json_schema(self.output_schema, f"{path}.output_schema")

    @classmethod
    def from_dict(cls, payload, path: str = "$.capabilities[]") -> "CapabilityDeclaration":
        obj = require_mapping(payload, path, code="E_BAD_MANIFEST")
        allowed = {
            "raw_name", "kind", "input_schema", "display_alias",
            "description", "output_schema", "required", "mutating",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown capability fields: {sorted(unknown)}", path=path)
        return cls(
            raw_name=obj.get("raw_name"),
            kind=obj.get("kind"),
            input_schema=obj.get("input_schema"),
            display_alias=obj.get("display_alias"),
            description=obj.get("description"),
            output_schema=obj.get("output_schema"),
            required=obj.get("required", True),
            mutating=obj.get("mutating", False),
        )

    def to_dict(self) -> dict:
        out = {
            "raw_name": self.raw_name,
            "kind": self.kind,
            "input_schema": thaw_value(self.input_schema),
            "required": self.required,
            "mutating": self.mutating,
        }
        if self.display_alias is not None:
            out["display_alias"] = self.display_alias
        if self.description is not None:
            out["description"] = self.description
        if self.output_schema is not None:
            out["output_schema"] = thaw_value(self.output_schema)
        return out


@dataclass(frozen=True)
class CredentialRef:
    ref_id: str
    provider: str
    auth_mode: str
    scopes: tuple[str, ...] = ()
    required: bool = True

    def __post_init__(self):
        object.__setattr__(self, "scopes", tuple(self.scopes) if isinstance(self.scopes, (list, tuple)) else self.scopes)
        self.validate()

    def validate(self, path: str = "$.credential_refs[]") -> None:
        ref = require_nonblank_str(self.ref_id, f"{path}.ref_id", code="E_BAD_MANIFEST", max_len=128)
        require_cond(
            CREDENTIAL_REF_ID_RE.fullmatch(ref) is not None and not contains_secret_literal(ref),
            "E_BAD_MANIFEST",
            "credential ref_id must be a safe non-secret identifier",
            path=f"{path}.ref_id",
        )
        prov = require_nonblank_str(self.provider, f"{path}.provider", code="E_BAD_MANIFEST", max_len=128)
        require_cond(
            not contains_secret_literal(prov),
            "E_BAD_MANIFEST",
            "credential provider must not contain secret literals",
            path=f"{path}.provider",
        )
        if not isinstance(self.auth_mode, str) or self.auth_mode not in SUPPORTED_AUTH_MODES:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported credential auth_mode {self.auth_mode!r}",
                path=f"{path}.auth_mode",
            )
        require_cond(isinstance(self.scopes, tuple), "E_BAD_MANIFEST", "scopes must be an array", path=f"{path}.scopes")
        for idx, scope in enumerate(self.scopes):
            s = require_nonblank_str(scope, f"{path}.scopes[{idx}]", code="E_BAD_MANIFEST", max_len=256)
            require_cond(
                not contains_secret_literal(s),
                "E_BAD_MANIFEST",
                "scope must not contain secret literals",
                path=f"{path}.scopes[{idx}]",
            )
        require_bool(self.required, f"{path}.required", code="E_BAD_MANIFEST")

    @classmethod
    def from_dict(cls, payload, path: str = "$.credential_refs[]") -> "CredentialRef":
        obj = require_mapping(payload, path, code="E_BAD_MANIFEST")
        for key in obj.keys():
            if key.lower() in SECRET_FIELD_NAMES or key.lower() in ("value", "raw"):
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Raw secret field {key!r} is strictly forbidden in credential_refs",
                    path=f"{path}.{key}",
                )
        allowed = {"ref_id", "provider", "auth_mode", "scopes", "required"}
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown credential_ref fields: {sorted(unknown)}", path=path)
        return cls(
            ref_id=obj.get("ref_id"),
            provider=obj.get("provider"),
            auth_mode=obj.get("auth_mode"),
            scopes=tuple(obj.get("scopes", ())) if isinstance(obj.get("scopes", ()), (list, tuple)) else obj.get("scopes"),
            required=obj.get("required", True),
        )

    def to_dict(self) -> dict:
        return {
            "ref_id": self.ref_id,
            "provider": self.provider,
            "auth_mode": self.auth_mode,
            "scopes": list(self.scopes),
            "required": self.required,
        }


@dataclass(frozen=True)
class UiEntry:
    resource_uri: str
    mime_type: str = "text/html;profile=mcp-app"
    sandbox: str = "allow-scripts"
    protocol_version: str = MCP_APP_PROTOCOL_VERSION

    def __post_init__(self):
        self.validate()

    def validate(self, path: str = "$.ui_entry") -> None:
        uri = require_nonblank_str(self.resource_uri, f"{path}.resource_uri", code="E_BAD_MANIFEST", max_len=512)
        if uri.startswith(("file:", "/", "~", "\\")) or has_path_traversal(uri):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "ui_entry.resource_uri must be a safe ui:// URI without host paths or traversal",
                path=f"{path}.resource_uri",
            )
        require_cond(
            UI_RESOURCE_URI_RE.fullmatch(uri) is not None,
            "E_BAD_MANIFEST",
            "ui_entry.resource_uri must match ui://<host>[/<path>]",
            path=f"{path}.resource_uri",
        )
        mime = require_nonblank_str(self.mime_type, f"{path}.mime_type", code="E_BAD_MANIFEST", max_len=128)
        require_cond(
            MCP_APPS_MIME_RE.fullmatch(mime.strip()) is not None,
            "E_BAD_MANIFEST",
            "ui_entry.mime_type must be text/html;profile=mcp-app",
            path=f"{path}.mime_type",
        )
        sb = require_nonblank_str(self.sandbox, f"{path}.sandbox", code="E_BAD_MANIFEST", max_len=256)
        tokens = [t.strip().lower() for t in sb.split() if t.strip()]
        require_cond(bool(tokens), "E_BAD_MANIFEST", "ui_entry.sandbox must not be empty", path=f"{path}.sandbox")
        for tok in tokens:
            if tok in _FORBIDDEN_UI_SANDBOX_TOKENS:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Forbidden iframe sandbox directive {tok!r}",
                    path=f"{path}.sandbox",
                )
            if tok not in _ALLOWED_UI_SANDBOX_TOKENS:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Unsupported iframe sandbox directive {tok!r}",
                    path=f"{path}.sandbox",
                )
        proto = require_nonblank_str(self.protocol_version, f"{path}.protocol_version", code="E_BAD_MANIFEST", max_len=64)
        require_cond(
            proto == MCP_APP_PROTOCOL_VERSION,
            "E_UNSUPPORTED",
            f"Unsupported MCP Apps protocol version {proto!r}",
            path=f"{path}.protocol_version",
        )

    @classmethod
    def from_dict(cls, payload, path: str = "$.ui_entry") -> "UiEntry":
        obj = require_mapping(payload, path, code="E_BAD_MANIFEST")
        allowed = {"resource_uri", "mime_type", "sandbox", "protocol_version"}
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown ui_entry fields: {sorted(unknown)}", path=path)
        return cls(
            resource_uri=obj.get("resource_uri"),
            mime_type=obj.get("mime_type", "text/html;profile=mcp-app"),
            sandbox=obj.get("sandbox", "allow-scripts"),
            protocol_version=obj.get("protocol_version", MCP_APP_PROTOCOL_VERSION),
        )

    def to_dict(self) -> dict:
        return {
            "resource_uri": self.resource_uri,
            "mime_type": self.mime_type,
            "sandbox": self.sandbox,
            "protocol_version": self.protocol_version,
        }


def _derive_compatibility_class(runtime_kind: str, declarative_only: bool) -> str:
    if runtime_kind == "mcp":
        return "declarative_bundle" if declarative_only else "standard_mcp"
    if runtime_kind == "dsh-native":
        return "tested_native_cordis"
    if runtime_kind == "hermes-native":
        return "hermes_native"
    if runtime_kind == "external-agent":
        return "external_agent"
    return "unsupported"


@dataclass(frozen=True)
class PluginDescriptor:
    schema_version: str
    plugin_id: str
    version: str
    publisher: str
    source_kind: str
    source_ref: SourceRef
    runtime_kind: str
    platforms: tuple[str, ...]
    capabilities: tuple[CapabilityDeclaration, ...]
    required_grants: tuple[str, ...] = ()
    credential_refs: tuple[CredentialRef, ...] = ()
    engines_dsh: str | None = None
    ui_entry: UiEntry | None = None
    declarative_only: bool = False
    declarative_config: Mapping | None = None
    dependencies: Mapping[str, str] | None = None
    required_host_features: tuple[str, ...] = ()
    compatibility_class: str | None = None

    def __post_init__(self):
        if isinstance(self.platforms, list):
            object.__setattr__(self, "platforms", tuple(self.platforms))
        if isinstance(self.capabilities, list):
            object.__setattr__(self, "capabilities", tuple(self.capabilities))
        if isinstance(self.required_grants, list):
            object.__setattr__(self, "required_grants", tuple(self.required_grants))
        if isinstance(self.credential_refs, list):
            object.__setattr__(self, "credential_refs", tuple(self.credential_refs))
        if isinstance(self.required_host_features, list):
            object.__setattr__(self, "required_host_features", tuple(self.required_host_features))
        if self.declarative_config is not None:
            object.__setattr__(self, "declarative_config", freeze_value(self.declarative_config))
        if self.dependencies is not None:
            object.__setattr__(self, "dependencies", freeze_value(self.dependencies))
        if self.compatibility_class is None and isinstance(self.runtime_kind, str) and isinstance(self.declarative_only, bool):
            object.__setattr__(
                self,
                "compatibility_class",
                _derive_compatibility_class(self.runtime_kind, self.declarative_only),
            )
        self.validate()

    def validate(self) -> None:
        require_cond(
            self.schema_version == CONTRACT_VERSION,
            "E_BAD_MANIFEST",
            f"schema_version must equal {CONTRACT_VERSION!r}",
            path="$.schema_version",
        )
        validate_plugin_id(self.plugin_id, "$.plugin_id")
        validate_semver(self.version, "$.version")
        pub = require_nonblank_str(self.publisher, "$.publisher", code="E_BAD_MANIFEST", max_len=128)
        require_cond(
            not has_path_traversal(pub) and not contains_secret_literal(pub),
            "E_BAD_MANIFEST",
            "publisher contains forbidden traversal or secret content",
            path="$.publisher",
        )
        if not isinstance(self.source_kind, str) or self.source_kind not in SUPPORTED_SOURCE_KINDS:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported source_kind {self.source_kind!r}",
                path="$.source_kind",
            )
        require_cond(
            isinstance(self.source_ref, SourceRef),
            "E_BAD_MANIFEST",
            "source_ref must be a SourceRef",
            path="$.source_ref",
        )
        self.source_ref.validate("$.source_ref")
        require_cond(
            self.source_ref.kind == self.source_kind,
            "E_BAD_MANIFEST",
            "source_ref.kind must match source_kind",
            path="$.source_ref.kind",
        )
        if not isinstance(self.runtime_kind, str) or self.runtime_kind not in SUPPORTED_RUNTIME_KINDS:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported runtime_kind {self.runtime_kind!r}",
                path="$.runtime_kind",
            )
        require_bool(self.declarative_only, "$.declarative_only", code="E_BAD_MANIFEST")
        require_cond(
            isinstance(self.platforms, tuple) and len(self.platforms) > 0,
            "E_BAD_MANIFEST",
            "platforms must be a non-empty array",
            path="$.platforms",
        )
        for idx, plat in enumerate(self.platforms):
            if not isinstance(plat, str) or plat not in SUPPORTED_PLATFORMS:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Unsupported platform {plat!r}",
                    path=f"$.platforms[{idx}]",
                )
        if self.engines_dsh is not None:
            validate_semver_range(self.engines_dsh, "$.engines_dsh")
        require_cond(
            isinstance(self.capabilities, tuple) and len(self.capabilities) > 0,
            "E_BAD_MANIFEST",
            "capabilities must be a non-empty array",
            path="$.capabilities",
        )
        seen_raw_names = set()
        for idx, cap in enumerate(self.capabilities):
            require_cond(
                isinstance(cap, CapabilityDeclaration),
                "E_BAD_MANIFEST",
                "capabilities entry must be CapabilityDeclaration",
                path=f"$.capabilities[{idx}]",
            )
            cap.validate(f"$.capabilities[{idx}]")
            if cap.raw_name in seen_raw_names:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Duplicate capability raw_name {cap.raw_name!r}",
                    path=f"$.capabilities[{idx}].raw_name",
                )
            seen_raw_names.add(cap.raw_name)
        require_cond(
            isinstance(self.required_grants, tuple),
            "E_BAD_MANIFEST",
            "required_grants must be an array",
            path="$.required_grants",
        )
        for idx, grant in enumerate(self.required_grants):
            if not isinstance(grant, str) or grant not in SUPPORTED_GRANT_SCOPES:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Unsupported required_grant {grant!r}",
                    path=f"$.required_grants[{idx}]",
                )
        require_cond(
            isinstance(self.credential_refs, tuple),
            "E_BAD_MANIFEST",
            "credential_refs must be an array",
            path="$.credential_refs",
        )
        seen_cred_refs = set()
        for idx, cred in enumerate(self.credential_refs):
            require_cond(
                isinstance(cred, CredentialRef),
                "E_BAD_MANIFEST",
                "credential_refs entry must be CredentialRef",
                path=f"$.credential_refs[{idx}]",
            )
            cred.validate(f"$.credential_refs[{idx}]")
            if cred.ref_id in seen_cred_refs:
                raise PluginContractError(
                    "E_BAD_MANIFEST",
                    f"Duplicate credential ref_id {cred.ref_id!r}",
                    path=f"$.credential_refs[{idx}].ref_id",
                )
            seen_cred_refs.add(cred.ref_id)
        if self.ui_entry is not None:
            require_cond(isinstance(self.ui_entry, UiEntry), "E_BAD_MANIFEST", "ui_entry must be UiEntry", path="$.ui_entry")
            self.ui_entry.validate("$.ui_entry")
        if self.declarative_config is not None:
            require_mapping(self.declarative_config, "$.declarative_config", code="E_BAD_MANIFEST")
            check_json_value(self.declarative_config, "$.declarative_config", code="E_BAD_MANIFEST")
            _scan_declarative_payload(
                self.declarative_config,
                "$.declarative_config",
                forbid_shell=True,
            )
        if self.dependencies is not None:
            deps = require_mapping(self.dependencies, "$.dependencies", code="E_BAD_MANIFEST")
            for dep_name, dep_ver in deps.items():
                require_cond(
                    len(dep_name) <= NPM_PACKAGE_NAME_MAX_LEN and NPM_PACKAGE_NAME_RE.fullmatch(dep_name) is not None,
                    "E_BAD_MANIFEST",
                    f"Invalid dependency package name {dep_name!r}",
                    path=f"$.dependencies.{dep_name}",
                )
                validate_semver_range(dep_ver, f"$.dependencies.{dep_name}")
        require_cond(
            isinstance(self.required_host_features, tuple),
            "E_BAD_MANIFEST",
            "required_host_features must be an array",
            path="$.required_host_features",
        )
        for idx, feat in enumerate(self.required_host_features):
            if not isinstance(feat, str) or feat not in SUPPORTED_HOST_FEATURES:
                raise PluginContractError(
                    "E_UNSUPPORTED",
                    f"Unsupported required_host_feature {feat!r}",
                    path=f"$.required_host_features[{idx}]",
                )
        if self.compatibility_class not in COMPATIBILITY_CLASSES:
            raise PluginContractError(
                "E_UNSUPPORTED",
                f"Unsupported compatibility_class {self.compatibility_class!r}",
                path="$.compatibility_class",
            )

    @classmethod
    def from_dict(cls, payload) -> "PluginDescriptor":
        obj = require_mapping(payload, "$", code="E_BAD_MANIFEST")
        check_json_value(obj, "$", code="E_BAD_MANIFEST")
        allowed = {
            "schema_version", "plugin_id", "version", "publisher",
            "source_kind", "source_ref", "runtime_kind", "platforms",
            "engines_dsh", "capabilities", "required_grants", "credential_refs",
            "ui_entry", "declarative_only", "declarative_config",
            "dependencies", "required_host_features", "compatibility_class",
        }
        unknown = set(obj.keys()) - allowed
        if unknown:
            raise PluginContractError("E_BAD_MANIFEST", f"Unknown PluginDescriptor fields: {sorted(unknown)}", path="$")
        raw_caps = obj.get("capabilities")
        require_cond(isinstance(raw_caps, (list, tuple)), "E_BAD_MANIFEST", "capabilities must be an array", path="$.capabilities")
        caps = tuple(CapabilityDeclaration.from_dict(item, f"$.capabilities[{i}]") for i, item in enumerate(raw_caps))
        raw_creds = obj.get("credential_refs", ())
        require_cond(isinstance(raw_creds, (list, tuple)), "E_BAD_MANIFEST", "credential_refs must be an array", path="$.credential_refs")
        creds = tuple(CredentialRef.from_dict(item, f"$.credential_refs[{i}]") for i, item in enumerate(raw_creds))
        raw_plats = obj.get("platforms")
        require_cond(isinstance(raw_plats, (list, tuple)), "E_BAD_MANIFEST", "platforms must be an array", path="$.platforms")
        raw_grants = obj.get("required_grants", ())
        require_cond(isinstance(raw_grants, (list, tuple)), "E_BAD_MANIFEST", "required_grants must be an array", path="$.required_grants")
        raw_feats = obj.get("required_host_features", ())
        require_cond(isinstance(raw_feats, (list, tuple)), "E_BAD_MANIFEST", "required_host_features must be an array", path="$.required_host_features")
        ui_raw = obj.get("ui_entry")
        ui_entry = UiEntry.from_dict(ui_raw, "$.ui_entry") if ui_raw is not None else None
        return cls(
            schema_version=obj.get("schema_version"),
            plugin_id=obj.get("plugin_id"),
            version=obj.get("version"),
            publisher=obj.get("publisher"),
            source_kind=obj.get("source_kind"),
            source_ref=SourceRef.from_dict(obj.get("source_ref"), "$.source_ref"),
            runtime_kind=obj.get("runtime_kind"),
            platforms=tuple(raw_plats),
            engines_dsh=obj.get("engines_dsh"),
            capabilities=caps,
            required_grants=tuple(raw_grants),
            credential_refs=creds,
            ui_entry=ui_entry,
            declarative_only=obj.get("declarative_only", False),
            declarative_config=obj.get("declarative_config"),
            dependencies=obj.get("dependencies"),
            required_host_features=tuple(raw_feats),
            compatibility_class=obj.get("compatibility_class"),
        )

    def to_dict(self) -> dict:
        out = {
            "schema_version": self.schema_version,
            "plugin_id": self.plugin_id,
            "version": self.version,
            "publisher": self.publisher,
            "source_kind": self.source_kind,
            "source_ref": self.source_ref.to_dict(),
            "runtime_kind": self.runtime_kind,
            "platforms": list(self.platforms),
            "capabilities": [cap.to_dict() for cap in self.capabilities],
            "required_grants": list(self.required_grants),
            "credential_refs": [cred.to_dict() for cred in self.credential_refs],
            "declarative_only": self.declarative_only,
            "required_host_features": list(self.required_host_features),
            "compatibility_class": self.compatibility_class,
        }
        if self.engines_dsh is not None:
            out["engines_dsh"] = self.engines_dsh
        if self.ui_entry is not None:
            out["ui_entry"] = self.ui_entry.to_dict()
        if self.declarative_config is not None:
            out["declarative_config"] = thaw_value(self.declarative_config)
        if self.dependencies is not None:
            out["dependencies"] = thaw_value(self.dependencies)
        return out


def validate_plugin_descriptor(payload) -> PluginDescriptor:
    return PluginDescriptor.from_dict(payload)
