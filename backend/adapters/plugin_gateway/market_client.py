"""Deterministic Python Gateway client for DSH format-1 Plugin Market discovery (V17P-W08).

Delegates all URL normalization, format-1 index parsing, fuzzy/CJK search, host compatibility
evaluation (`engines.dsh` 0.2.3-alpha.2, `engines.node`, `platform`, `arch`), and deterministic
pinned install target extraction to `runtime/plugin-host/market/cli.mjs` over a scrubbed headless
subprocess (`stdin=subprocess.DEVNULL`) with clean JSON I/O.

Never reimplements DSH market validation or SemVer precedence in Python, never executes plugin
code during discovery, and derives plugin installation status solely from canonical host state.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

DEFAULT_DSH_VERSION = "0.2.3-alpha.2"
DEFAULT_MAX_INDEX_BYTES = 5 * 1024 * 1024  # 5 MiB
DEFAULT_TIMEOUT_MS = 10_000
DEFAULT_CACHE_TTL_MS = 300_000
_INLINE_ARGV_JSON_LIMIT = 32 * 1024

_SAFE_ENV_KEYS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "SystemRoot",
)


class MarketClientError(RuntimeError):
    """Base structured error returned or raised by MarketClient."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "PLUGIN_MARKET_FAILED",
        state: str = "malformed",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.state = state
        self.details = dict(details or {})


class MarketUrlError(MarketClientError):
    """Invalid, forbidden, or unsupported market index URL."""


class MarketFetchError(MarketClientError):
    """Unreachable, timed-out, oversized, or unsupported market source."""


class MarketValidationError(MarketClientError):
    """Malformed UTF-8, invalid JSON, or format-1 schema violation."""


class MarketNotFoundError(MarketClientError):
    """Requested plugin or version does not exist in the validated index."""


class MarketCompatibilityError(MarketClientError):
    """Requested plugin or version is incompatible with the host configuration."""


class MarketSubprocessError(MarketClientError):
    """Node runtime missing, CLI invocation failed, or subprocess timed out."""


@dataclass(frozen=True)
class HostCompatibilityConfig:
    """Host environment parameters evaluated against plugin requirements."""

    dsh_version: str = DEFAULT_DSH_VERSION
    node_version: str | None = None
    platform: str | None = None
    arch: str | None = None
    allow_dsh_client_modules: bool = False
    os_release: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "dshVersion": self.dsh_version,
            "allowDshClientModules": bool(self.allow_dsh_client_modules),
        }
        if self.node_version is not None:
            payload["nodeVersion"] = self.node_version
        if self.platform is not None:
            payload["platform"] = self.platform
        if self.arch is not None:
            payload["arch"] = self.arch
        if self.os_release is not None:
            payload["osRelease"] = self.os_release
        return payload


@dataclass(frozen=True)
class PinnedInstallTarget:
    """Deterministic pinned installation target resolved from market metadata."""

    package_name: str
    version: str
    source_type: str  # "npm" | "git" | "tarball"
    spec: str
    digest: str | None
    commit: str | None
    registry: str | None
    repository_url: str | None
    tarball_url: str | None
    subpath: str | None
    pinned: bool
    requires_digest_resolution: bool
    trusted: bool
    trust_status: str
    requires_approval: bool

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PinnedInstallTarget:
        if not isinstance(raw, dict):
            raise MarketValidationError("Target payload must be an object", code="INVALID_TARGET_PAYLOAD")
        return cls(
            package_name=str(raw["packageName"]),
            version=str(raw["version"]),
            source_type=str(raw["sourceType"]),
            spec=str(raw["spec"]),
            digest=raw.get("digest"),
            commit=raw.get("commit"),
            registry=raw.get("registry"),
            repository_url=raw.get("repositoryUrl"),
            tarball_url=raw.get("tarballUrl"),
            subpath=raw.get("subpath"),
            pinned=bool(raw.get("pinned", False)),
            requires_digest_resolution=bool(raw.get("requiresDigestResolution", False)),
            trusted=bool(raw.get("trusted", False)),
            trust_status=str(raw.get("trustStatus", "unsigned_pinned")),
            requires_approval=bool(raw.get("requiresApproval", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "packageName": self.package_name,
            "version": self.version,
            "sourceType": self.source_type,
            "spec": self.spec,
            "digest": self.digest,
            "commit": self.commit,
            "registry": self.registry,
            "repositoryUrl": self.repository_url,
            "tarballUrl": self.tarball_url,
            "subpath": self.subpath,
            "pinned": self.pinned,
            "requiresDigestResolution": self.requires_digest_resolution,
            "trusted": self.trusted,
            "trustStatus": self.trust_status,
            "requiresApproval": self.requires_approval,
        }


def _default_cli_path() -> Path:
    return Path(__file__).resolve().parents[2] / "runtime" / "plugin-host" / "market" / "cli.mjs"


def _scrubbed_subprocess_env() -> dict[str, str]:
    """Build minimal environment without ambient credentials or tokens."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env["NO_COLOR"] = "1"
    env["NODE_NO_WARNINGS"] = "1"
    return env


def _normalize_host_payload(
    host_config: HostCompatibilityConfig | dict[str, Any] | None,
) -> dict[str, Any] | None:
    if host_config is None:
        return None
    if isinstance(host_config, HostCompatibilityConfig):
        return host_config.to_dict()
    if isinstance(host_config, dict):
        return dict(host_config)
    raise TypeError("host_config must be a HostCompatibilityConfig, dict, or None")


def _raise_for_response(response: dict[str, Any]) -> None:
    state = str(response.get("state") or "malformed")
    code = str(response.get("code") or "PLUGIN_MARKET_FAILED")
    message = str(response.get("message") or code)
    if code in ("INVALID_INDEX_URL", "UNSUPPORTED_INDEX_SOURCE"):
        raise MarketUrlError(message, code=code, state=state, details=response)
    if state in ("unreachable", "oversized") or code in ("PLUGIN_MARKET_FETCH_FAILED", "PLUGIN_MARKET_OVERSIZED"):
        raise MarketFetchError(message, code=code, state=state, details=response)
    if state == "not_found" or code in ("PLUGIN_MARKET_PLUGIN_NOT_FOUND", "PLUGIN_MARKET_VERSION_NOT_FOUND"):
        raise MarketNotFoundError(message, code=code, state=state, details=response)
    if state in ("incompatible", "unsupported") and code == "PLUGIN_INCOMPATIBLE":
        raise MarketCompatibilityError(message, code=code, state=state, details=response)
    if state == "unsupported":
        raise MarketFetchError(message, code=code, state=state, details=response)
    raise MarketValidationError(message, code=code, state=state, details=response)


class MarketClient:
    """Thin deterministic wrapper invoking `runtime/plugin-host/market/cli.mjs`."""

    def __init__(
        self,
        *,
        node_bin: str | None = None,
        cli_path: Path | str | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        cache_dir: Path | str | None = None,
        cache_ttl_ms: int = DEFAULT_CACHE_TTL_MS,
        max_bytes: int = DEFAULT_MAX_INDEX_BYTES,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        git_timeout_ms: int = 30_000,
        allow_fixture_file: bool = False,
        subprocess_grace_seconds: float = 5.0,
    ) -> None:
        resolved_node = node_bin or shutil.which("node")
        if not resolved_node:
            raise MarketSubprocessError(
                "Node.js runtime binary not found on PATH",
                code="NODE_RUNTIME_MISSING",
                state="unsupported",
            )
        resolved_cli = Path(cli_path).resolve() if cli_path is not None else _default_cli_path()
        if not resolved_cli.is_file():
            raise MarketSubprocessError(
                f"Market CLI entry point not found: {resolved_cli}",
                code="MARKET_CLI_MISSING",
                state="unsupported",
            )
        self.node_bin = resolved_node
        self.cli_path = resolved_cli
        self.host_config = _normalize_host_payload(host_config)
        self.cache_dir = str(Path(cache_dir).resolve()) if cache_dir is not None else None
        self.cache_ttl_ms = int(cache_ttl_ms)
        self.max_bytes = int(max_bytes)
        self.timeout_ms = int(timeout_ms)
        self.git_timeout_ms = int(git_timeout_ms)
        self.allow_fixture_file = bool(allow_fixture_file)
        self.subprocess_grace_seconds = float(subprocess_grace_seconds)

    def _build_options(
        self,
        *,
        installed_state: dict[str, Any] | list[dict[str, Any]] | None = None,
        refresh: bool = False,
        allow_stale: bool = True,
        allow_fixture_file: bool | None = None,
        max_bytes: int | None = None,
        timeout_ms: int | None = None,
        git_timeout_ms: int | None = None,
        cache_ttl_ms: int | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        require_compatible: bool | None = None,
    ) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "maxBytes": int(max_bytes if max_bytes is not None else self.max_bytes),
            "timeoutMs": int(timeout_ms if timeout_ms is not None else self.timeout_ms),
            "gitTimeoutMs": int(git_timeout_ms if git_timeout_ms is not None else self.git_timeout_ms),
            "cacheTtlMs": int(cache_ttl_ms if cache_ttl_ms is not None else self.cache_ttl_ms),
            "refresh": bool(refresh),
            "allowStale": bool(allow_stale),
            "allowFixtureFile": bool(
                self.allow_fixture_file if allow_fixture_file is None else allow_fixture_file
            ),
        }
        if self.cache_dir is not None:
            opts["cacheDir"] = self.cache_dir
        effective_host = _normalize_host_payload(host_config) if host_config is not None else self.host_config
        if effective_host is not None:
            opts["hostConfig"] = effective_host
        if installed_state is not None:
            opts["installedState"] = installed_state
        if require_compatible is not None:
            opts["requireCompatible"] = bool(require_compatible)
        return opts

    def _invoke(self, request_payload: dict[str, Any], *, deadline_seconds: float | None = None) -> dict[str, Any]:
        serialized = json.dumps(request_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        opts = request_payload.get("options") or {}
        op_timeout_ms = max(
            int(opts.get("timeoutMs", self.timeout_ms)),
            int(opts.get("gitTimeoutMs", self.git_timeout_ms)) if str(request_payload.get("url", "")).startswith("git+") else 0,
        )
        proc_timeout = (
            float(deadline_seconds)
            if deadline_seconds is not None
            else (op_timeout_ms / 1000.0) + self.subprocess_grace_seconds
        )

        tmp_req_path: str | None = None
        try:
            if len(serialized.encode("utf-8")) <= _INLINE_ARGV_JSON_LIMIT:
                cmd = [self.node_bin, str(self.cli_path), "--request-json", serialized]
            else:
                fd, tmp_req_path = tempfile.mkstemp(prefix="assisthub-mkt-req-", suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    os.fchmod(handle.fileno(), 0o600)
                    handle.write(serialized)
                cmd = [self.node_bin, str(self.cli_path), "--request-file", tmp_req_path]

            completed = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=proc_timeout,
                env=_scrubbed_subprocess_env(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MarketSubprocessError(
                f"Market host CLI timed out after {proc_timeout:.2f}s",
                code="MARKET_SUBPROCESS_TIMEOUT",
                state="unreachable",
            ) from exc
        except OSError as exc:
            raise MarketSubprocessError(
                f"Failed to execute market host CLI: {exc}",
                code="MARKET_SUBPROCESS_OSERROR",
                state="unsupported",
            ) from exc
        finally:
            if tmp_req_path is not None and os.path.exists(tmp_req_path):
                try:
                    os.unlink(tmp_req_path)
                except OSError:
                    pass

        stdout = (completed.stdout or "").strip()
        if not stdout:
            stderr = (completed.stderr or "").strip()
            raise MarketSubprocessError(
                f"Market host CLI exited ({completed.returncode}) with empty stdout: {stderr}",
                code="MARKET_SUBPROCESS_EMPTY",
                state="malformed",
            )

        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise MarketSubprocessError(
                f"Market host CLI emitted invalid JSON: {exc}",
                code="MARKET_SUBPROCESS_BAD_JSON",
                state="malformed",
            ) from exc

        if not isinstance(parsed, dict):
            raise MarketSubprocessError(
                "Market host CLI response must be a JSON object",
                code="MARKET_SUBPROCESS_BAD_JSON",
                state="malformed",
            )
        return parsed

    def get_host_info(
        self,
        *,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return the resolved host compatibility configuration from Node."""
        resp = self._invoke(
            {
                "action": "host-info",
                "options": self._build_options(host_config=host_config),
            }
        )
        if not resp.get("ok"):
            _raise_for_response(resp)
        return dict(resp["host"])

    def normalize_index_url(self, url: str, *, allow_fixture_file: bool | None = None) -> str:
        """Validate and canonicalize a market index URL (`http:`, `https:`, `git+`, or fixture `file:`)."""
        resp = self._invoke(
            {
                "action": "normalize-url",
                "url": url,
                "options": self._build_options(allow_fixture_file=allow_fixture_file),
            }
        )
        if not resp.get("ok"):
            _raise_for_response(resp)
        return str(resp["url"])

    def discover(
        self,
        url: str,
        *,
        installed_state: dict[str, Any] | list[dict[str, Any]] | None = None,
        refresh: bool = False,
        allow_stale: bool = True,
        allow_fixture_file: bool | None = None,
        max_bytes: int | None = None,
        timeout_ms: int | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Fetch, validate, and annotate all entries in a format-1 market index."""
        resp = self._invoke(
            {
                "action": "discover",
                "url": url,
                "options": self._build_options(
                    installed_state=installed_state,
                    refresh=refresh,
                    allow_stale=allow_stale,
                    allow_fixture_file=allow_fixture_file,
                    max_bytes=max_bytes,
                    timeout_ms=timeout_ms,
                    host_config=host_config,
                ),
            }
        )
        if raise_on_error and not resp.get("ok"):
            _raise_for_response(resp)
        return resp

    def search(
        self,
        url: str,
        *,
        text: str = "",
        category: str | None = None,
        labels: list[str] | None = None,
        sort: dict[str, Any] | None = None,
        offset: int = 0,
        limit: int = 50,
        installed_state: dict[str, Any] | list[dict[str, Any]] | None = None,
        refresh: bool = False,
        allow_stale: bool = True,
        allow_fixture_file: bool | None = None,
        max_bytes: int | None = None,
        timeout_ms: int | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Search, filter, sort, and paginate a format-1 market index."""
        query: dict[str, Any] = {
            "text": text,
            "offset": int(offset),
            "limit": int(limit),
        }
        if category is not None:
            query["category"] = category
        if labels is not None:
            query["labels"] = list(labels)
        if sort is not None:
            query["sort"] = dict(sort)

        resp = self._invoke(
            {
                "action": "search",
                "url": url,
                "query": query,
                "options": self._build_options(
                    installed_state=installed_state,
                    refresh=refresh,
                    allow_stale=allow_stale,
                    allow_fixture_file=allow_fixture_file,
                    max_bytes=max_bytes,
                    timeout_ms=timeout_ms,
                    host_config=host_config,
                ),
            }
        )
        if raise_on_error and not resp.get("ok"):
            _raise_for_response(resp)
        return resp

    def inspect_plugin(
        self,
        url: str,
        package_name: str,
        *,
        version: str | None = None,
        installed_state: dict[str, Any] | list[dict[str, Any]] | None = None,
        refresh: bool = False,
        allow_stale: bool = True,
        allow_fixture_file: bool | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """Inspect one plugin entry, its compatibility, canonical install state, and targets."""
        req: dict[str, Any] = {
            "action": "inspect",
            "url": url,
            "packageName": package_name,
            "options": self._build_options(
                installed_state=installed_state,
                refresh=refresh,
                allow_stale=allow_stale,
                allow_fixture_file=allow_fixture_file,
                host_config=host_config,
            ),
        }
        if version is not None:
            req["version"] = version
        resp = self._invoke(req)
        if raise_on_error and not resp.get("ok"):
            _raise_for_response(resp)
        return resp

    def plan_install_target(
        self,
        url: str,
        package_name: str,
        *,
        version: str | None = None,
        allow_fixture_file: bool | None = None,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
        require_compatible: bool = True,
    ) -> PinnedInstallTarget:
        """Resolve an exact, compatible, deterministic PinnedInstallTarget for installation."""
        req: dict[str, Any] = {
            "action": "plan-target",
            "url": url,
            "packageName": package_name,
            "options": self._build_options(
                allow_fixture_file=allow_fixture_file,
                host_config=host_config,
                require_compatible=require_compatible,
            ),
        }
        if version is not None:
            req["version"] = version
        resp = self._invoke(req)
        if not resp.get("ok"):
            _raise_for_response(resp)
        return PinnedInstallTarget.from_dict(resp["target"])

    def evaluate_compatibility(
        self,
        manifest: dict[str, Any],
        *,
        host_config: HostCompatibilityConfig | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate a plugin `package.json` manifest or version record against host constraints."""
        resp = self._invoke(
            {
                "action": "compatibility",
                "manifest": manifest,
                "options": self._build_options(host_config=host_config),
            }
        )
        if not resp.get("ok"):
            _raise_for_response(resp)
        return dict(resp["compatibility"])

    def resolve_target(self, descriptor: dict[str, Any]) -> PinnedInstallTarget:
        """Validate and normalize a standalone npm/git/tarball target descriptor."""
        resp = self._invoke(
            {
                "action": "resolve-target",
                "descriptor": descriptor,
            }
        )
        if not resp.get("ok"):
            _raise_for_response(resp)
        return PinnedInstallTarget.from_dict(resp["target"])
