"""Read-only personal workspace scanner with strict allowed-root & privacy boundaries (V17M-W02).

Guarantees:
- Strictly READ-ONLY (`os.O_RDONLY`); NEVER modifies source clients, files, or directories.
- Rejects symlink escapes and `..` traversals outside `allowed_roots` on EVERY path component.
- Rejects non-regular files (FIFOs, sockets, device nodes) without blocking.
- NEVER captures raw tokens, API keys, passwords, cookies, or private keys (`scrub_config_object`).
- NEVER executes scanned scripts, binaries, or build hooks (`subprocess` is not even imported).
- Preserves unmigratable proprietary capabilities & unknown configs in coverage denominator.
- Explicitly distinguishes resumable native agent histories (`resumable_native`) vs
  read-only artifact/summary imports (`readonly_artifact_summary`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tomllib
from typing import Any

from adapters.plugin_gateway.contracts import contains_shell_interpolation

from .models import (
    BlockedPathRecord,
    MIGRATION_SCOPES,
    MigrationItem,
    PersonalMigrationError,
    ScanReport,
    SymlinkEscapeError,
    build_migrated_plugin_id,
    canonical_json_sha256,
    compute_coverage_summary,
    normalize_semver_or_default,
    scrub_config_object,
    scrub_inline_secrets,
    slugify_plugin_segment,
    utc_now_iso,
)

_IGNORED_DIRS = frozenset((
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
))

_INSTRUCTION_FILENAMES = frozenset((
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
))

CREDENTIAL_FILENAMES = frozenset((".credentials.json", "auth.json", "credentials.json", "cookies.txt", ".env"))

_KNOWN_JSON_FILENAMES = frozenset((
    "claude_desktop_config.json",
    ".claude.json",
    ".mcp.json",
    "mcp.json",
    "settings.json",
    "codex.json",
    "config.json",
    "mimi.json",
    "mimi_mcp.json",
    "routines.json",
    "schedules.json",
    "jobs.json",
    "agents.json",
    "sessions.json",
    "conversations.json",
    "chat_history.json",
    "materials.json",
    "workspace_summary.json",
    "proprietary.json",
))

_KNOWN_TOML_FILENAMES = frozenset((
    "config.toml",
    "codex.toml",
))

_NATIVE_RESUMABLE_HARNESSES = frozenset((
    "codex",
    "claude",
    "claude-code",
    "claude_code",
    "oar",
))

_INFERENCE_ONLY_CLIS = frozenset((
    "agy",
))


def canonicalize_allowed_roots(allowed_roots: Sequence[Path | str]) -> tuple[Path, ...]:
    if not isinstance(allowed_roots, (list, tuple)) or len(allowed_roots) == 0:
        raise PersonalMigrationError(
            "E_BAD_MANIFEST",
            "allowed_roots must be a non-empty list of explicit scan root paths",
            path="$.allowed_roots",
        )
    resolved: list[Path] = []
    for idx, raw_root in enumerate(allowed_roots):
        if not isinstance(raw_root, (str, Path)) or not str(raw_root).strip():
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                "Each allowed_root must be a non-empty path",
                path=f"$.allowed_roots[{idx}]",
            )
        p = Path(raw_root).expanduser()
        if not p.is_absolute():
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"allowed_root must be an absolute path: {raw_root!r}",
                path=f"$.allowed_roots[{idx}]",
            )
        try:
            real_root = Path(os.path.realpath(p))
        except OSError as exc:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"Cannot resolve allowed_root: {exc}",
                path=f"$.allowed_roots[{idx}]",
            ) from exc
        if not real_root.exists() or not real_root.is_dir():
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                f"allowed_root does not exist or is not a directory: {real_root}",
                path=f"$.allowed_roots[{idx}]",
            )
        if real_root not in resolved:
            resolved.append(real_root)
    return tuple(resolved)


def _is_within_any_root(real_path: Path, allowed_roots: Sequence[Path]) -> Path | None:
    for root in allowed_roots:
        if real_path == root or real_path.is_relative_to(root):
            return root
    return None


def validate_path_within_roots(
    candidate: Path | str,
    allowed_roots: Sequence[Path],
) -> tuple[Path, Path]:
    """Validate that `candidate` and every symlink/ancestor along its path remain inside `allowed_roots`.

    Returns `(resolved_real_path, matched_root)` or raises `SymlinkEscapeError`.
    """
    raw_str = str(candidate or "")
    if not raw_str.strip() or "\x00" in raw_str:
        raise SymlinkEscapeError("Candidate path is empty or contains NUL byte", path=raw_str)

    cand_path = Path(raw_str).expanduser()
    if not cand_path.is_absolute():
        raise SymlinkEscapeError("Candidate scan path must be absolute", path=raw_str)

    # Check lexical `..` segments before touching filesystem
    if ".." in cand_path.parts:
        raise SymlinkEscapeError("Path traversal '..' is forbidden in scan paths", path=raw_str)

    # Find lexical root match if possible, then verify every intermediate component's realpath
    real_target = Path(os.path.realpath(cand_path))
    matched_root = _is_within_any_root(real_target, allowed_roots)
    if matched_root is None:
        raise SymlinkEscapeError(
            "Target resolves outside allowed scan roots",
            path=raw_str,
        )

    # Also walk every prefix from the lexical anchor down to `cand_path` to ensure no intermediate
    # symlink bounces out of `allowed_roots` and back in!
    lexical_root = _is_within_any_root(cand_path, allowed_roots)
    if lexical_root is None:
        # Lexical path might start with a macOS `/tmp` -> `/private/tmp` alias; check real parent chain
        cur = Path(cand_path.anchor)
        started_inside = False
        for part in cand_path.parts[1:]:
            cur = cur / part
            cur_real = Path(os.path.realpath(cur))
            if _is_within_any_root(cur_real, allowed_roots) is not None:
                started_inside = True
            elif started_inside:
                raise SymlinkEscapeError(
                    "Symlink component escapes allowed scan roots",
                    path=str(cur),
                )
        if not started_inside:
            raise SymlinkEscapeError("Path is outside allowed scan roots", path=raw_str)
    else:
        rel_parts = cand_path.relative_to(lexical_root).parts
        cur = lexical_root
        for part in rel_parts:
            cur = cur / part
            try:
                st = os.lstat(cur)
            except OSError as exc:
                raise SymlinkEscapeError(f"Unreadable path component: {exc}", path=str(cur)) from exc
            if stat.S_ISLNK(st.st_mode):
                hop_real = Path(os.path.realpath(cur))
                if _is_within_any_root(hop_real, allowed_roots) is None:
                    raise SymlinkEscapeError(
                        "Symlink target escapes allowed scan roots",
                        path=str(cur),
                    )

    return real_target, matched_root


def _relative_locator(real_path: Path, root: Path) -> str:
    try:
        rel = real_path.relative_to(root).as_posix()
        return f"{root.name}/{rel}" if rel != "." else root.name
    except ValueError:
        return real_path.name


def safe_read_text_readonly(
    target_path: Path | str,
    allowed_roots: Sequence[Path],
    *,
    max_bytes: int = 512 * 1024,
) -> tuple[str, str, str]:
    """Safely read a regular UTF-8 file strictly inside `allowed_roots` in `O_RDONLY` mode.

    Returns `(content_text, sha256_digest, relative_locator)`.
    """
    raw_bytes, locator = safe_read_bytes_readonly(target_path, allowed_roots, max_bytes=max_bytes)
    digest = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
    return raw_bytes.decode("utf-8", errors="replace"), digest, locator


def safe_read_bytes_readonly(
    target_path: Path | str,
    allowed_roots: Sequence[Path],
    *,
    max_bytes: int,
) -> tuple[bytes, str]:
    """Open the validated canonical path with descriptor-relative, no-follow reads."""
    real_path, matched_root = validate_path_within_roots(target_path, allowed_roots)
    for path in (Path(target_path), real_path):
        name = path.name.lower()
        if name in CREDENTIAL_FILENAMES or name.startswith(".env.") or path.suffix.lower() in (".pem", ".key", ".p12", ".pfx"):
            raise PersonalMigrationError("E_GRANT_DENIED", "Credential stores cannot be imported")
    try:
        st = os.lstat(real_path)
    except OSError as exc:
        raise PersonalMigrationError("E_SCAN_READ_FAILED", f"Cannot stat file: {exc}", path=str(real_path)) from exc

    if not stat.S_ISREG(st.st_mode):
        raise PersonalMigrationError(
            "E_UNSUPPORTED",
            "Refusing to read non-regular file (FIFO/socket/device/dir)",
            path=str(real_path),
        )
    if st.st_size > max_bytes:
        raise PersonalMigrationError(
            "E_FILE_TOO_LARGE",
            f"File exceeds max_file_bytes ({st.st_size} > {max_bytes})",
            path=str(real_path),
        )

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with ExitStack() as stack:
            parent_fd = os.open(real_path.anchor, flags | os.O_DIRECTORY)
            stack.callback(os.close, parent_fd)
            for part in real_path.parts[1:-1]:
                parent_fd = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent_fd)
                stack.callback(os.close, parent_fd)
            fd = os.open(real_path.name, flags, dir_fd=parent_fd)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise PersonalMigrationError("E_UNSUPPORTED", "Opened descriptor is not a regular file")
                raw_bytes = stream.read(max_bytes + 1)
    except OSError as exc:
        raise PersonalMigrationError("E_SCAN_READ_FAILED", "Could not open the authorized import file") from exc

    if len(raw_bytes) > max_bytes:
        raise PersonalMigrationError("E_FILE_TOO_LARGE", "File grew beyond max_file_bytes during read")

    return raw_bytes, _relative_locator(real_path, matched_root)


def _infer_source_client(locator: str, data: Mapping[str, Any] | None = None) -> str:
    lower = locator.lower()
    if isinstance(data, Mapping) and isinstance(data.get("source_client"), str) and data["source_client"].strip():
        return slugify_plugin_segment(data["source_client"], fallback="custom", max_len=24)
    if "claude" in lower:
        return "claude"
    if "codex" in lower:
        return "codex"
    if "cursor" in lower:
        return "cursor"
    if "gemini" in lower:
        return "gemini"
    if "mimi" in lower:
        return "mimi"
    return "workspace"


def _infer_scope(locator: str, explicit_scope: str | None) -> str:
    if explicit_scope in MIGRATION_SCOPES:
        return explicit_scope
    lower = locator.lower()
    if "profile" in lower:
        return "profile"
    if any(tok in lower for tok in ("agents.md", "claude.md", "gemini.md", ".cursor", ".mcp.json", "project")):
        return "project"
    return "user"


def _make_item_id(source_client: str, scope: str, kind: str, name: str, locator: str) -> str:
    short_hash = hashlib.sha256(f"{source_client}:{scope}:{kind}:{name}:{locator}".encode("utf-8")).hexdigest()[:10]
    slug = slugify_plugin_segment(name, fallback=kind, max_len=36)
    return f"item:{source_client}:{scope}:{kind}:{slug}:{short_hash}"


def _parse_yaml_frontmatter(markdown_text: str) -> dict[str, str]:
    lines = markdown_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict[str, str] = {}
    for line in lines[1:60]:
        stripped = line.strip()
        if stripped == "---":
            break
        if ":" in stripped and not stripped.startswith("#"):
            k, v = stripped.split(":", 1)
            key = k.strip().lower()
            val = v.strip().strip("\"'")
            if key and val:
                out[key] = scrub_inline_secrets(val)
    return out


def _parse_mcp_server_entry(
    *,
    server_name: str,
    raw_entry: Any,
    source_client: str,
    source_host: str,
    scope: str,
    account: str | None,
    project_ref: str | None,
    profile_ref: str | None,
    locator: str,
) -> MigrationItem:
    item_id = _make_item_id(source_client, scope, "mcp_server", server_name, locator)
    if not isinstance(raw_entry, Mapping):
        return MigrationItem(
            item_id=item_id,
            source_client=source_client,
            source_host=source_host,
            kind="mcp_server",
            name=server_name,
            version="0.0.0",
            scope=scope,
            account=account,
            project_ref=project_ref,
            profile_ref=profile_ref,
            provider=server_name,
            capabilities=(),
            auth_requirement="none",
            migration_method="unsupported",
            status="unmigratable",
            blocker="Malformed MCP server entry (expected JSON/TOML table)",
            rollback="none_source_untouched",
            source_locator=locator,
        )

    sanitized_cfg, redacted_keys, _ = scrub_config_object(raw_entry, path=f"$.mcpServers.{server_name}")
    transport_hint = str(raw_entry.get("transport") or raw_entry.get("type") or "").strip().lower()
    raw_cmd = sanitized_cfg.get("command")
    raw_args = sanitized_cfg.get("args")
    raw_url = sanitized_cfg.get("url") or sanitized_cfg.get("serverUrl") or sanitized_cfg.get("httpUrl")
    version = normalize_semver_or_default(raw_entry.get("version"), default="1.0.0")
    provider = str(sanitized_cfg.get("provider") or server_name).strip() or server_name
    alias = str(sanitized_cfg.get("alias") or sanitized_cfg.get("display_alias") or "").strip() or None
    declared_tools = tuple(
        str(t)
        for t in (sanitized_cfg.get("tools") or sanitized_cfg.get("capabilities") or ())
        if isinstance(t, str) and t.strip()
    )

    # Reject proprietary or unsupported transports honestly
    if transport_hint in ("proprietary_ipc", "ide_internal", "chrome_extension", "websocket_proprietary") or (
        isinstance(raw_url, str) and raw_url.startswith(("ws://", "wss://", "cursor://", "claude-internal://"))
    ):
        return MigrationItem(
            item_id=item_id,
            source_client=source_client,
            source_host=source_host,
            kind="mcp_server",
            name=server_name,
            alias=alias,
            version=version,
            scope=scope,
            account=account,
            project_ref=project_ref,
            profile_ref=profile_ref,
            provider=provider,
            capabilities=declared_tools,
            auth_requirement="reauth_required" if redacted_keys else "none",
            migration_method="unsupported_proprietary_transport",
            status="unmigratable",
            blocker=f"Unsupported proprietary or non-standard MCP transport ({transport_hint or raw_url})",
            rollback="none_source_untouched",
            sanitized_config=sanitized_cfg if isinstance(sanitized_cfg, dict) else {},
            redacted_secret_keys=tuple(redacted_keys),
            source_locator=locator,
        )

    command_vec: list[str] = []
    if isinstance(raw_cmd, str) and raw_cmd.strip():
        command_vec.append(raw_cmd.strip())
        if isinstance(raw_args, (list, tuple)):
            command_vec.extend(str(a) for a in raw_args if isinstance(a, (str, int, float)))
    elif isinstance(raw_cmd, (list, tuple)):
        command_vec.extend(str(a) for a in raw_cmd if isinstance(a, (str, int, float)))

    if any(contains_shell_interpolation(seg) for seg in command_vec):
        return MigrationItem(
            item_id=item_id,
            source_client=source_client,
            source_host=source_host,
            kind="mcp_server",
            name=server_name,
            alias=alias,
            version=version,
            scope=scope,
            account=account,
            project_ref=project_ref,
            profile_ref=profile_ref,
            provider=provider,
            capabilities=declared_tools,
            auth_requirement="reauth_required" if redacted_keys else "none",
            migration_method="unsupported_shell_command",
            status="unmigratable",
            blocker="MCP stdio command contains unsafe shell interpolation characters",
            rollback="none_source_untouched",
            sanitized_config=sanitized_cfg if isinstance(sanitized_cfg, dict) else {},
            redacted_secret_keys=tuple(redacted_keys),
            source_locator=locator,
        )

    has_http = isinstance(raw_url, str) and raw_url.startswith(("https://", "http://"))
    has_stdio = len(command_vec) > 0
    if not has_http and not has_stdio:
        return MigrationItem(
            item_id=item_id,
            source_client=source_client,
            source_host=source_host,
            kind="mcp_server",
            name=server_name,
            alias=alias,
            version=version,
            scope=scope,
            account=account,
            project_ref=project_ref,
            profile_ref=profile_ref,
            provider=provider,
            capabilities=declared_tools,
            auth_requirement="none",
            migration_method="unsupported",
            status="unmigratable",
            blocker="MCP server entry lacks both a valid stdio command and HTTP/HTTPS URL",
            rollback="none_source_untouched",
            sanitized_config=sanitized_cfg if isinstance(sanitized_cfg, dict) else {},
            redacted_secret_keys=tuple(redacted_keys),
            source_locator=locator,
        )

    effective_transport = "streamable_http" if has_http else "stdio"

    if redacted_keys or bool(raw_entry.get("oauth")) or bool(raw_entry.get("requires_auth")):
        auth_req = "reauth_required"
    else:
        auth_req = "none"

    normalized_mcp_cfg: dict[str, Any] = {
        "runtime_kind": "mcp",
        "transport": effective_transport,
        "raw_provider_id": "mcp",
        "raw_server_id": slugify_plugin_segment(server_name, fallback="mcp-srv", max_len=48),
        **({"url": str(raw_url)} if has_http else {"command": command_vec}),
        **({"cwd": str(sanitized_cfg["cwd"])} if isinstance(sanitized_cfg.get("cwd"), str) and sanitized_cfg["cwd"] else {}),
        **({"display_alias": alias} if alias else {}),
    }

    target_pid = build_migrated_plugin_id(source_client, scope, "mcp_server", server_name)
    return MigrationItem(
        item_id=item_id,
        source_client=source_client,
        source_host=source_host,
        kind="mcp_server",
        name=server_name,
        alias=alias,
        version=version,
        scope=scope,
        account=account,
        project_ref=project_ref,
        profile_ref=profile_ref,
        provider=provider,
        capabilities=declared_tools or (f"mcp:{server_name}",),
        auth_requirement=auth_req,
        migration_method="w01_plugin_gateway_mcp",
        status="importable",
        blocker=None,
        rollback=f"gateway.remove({target_pid}) preserving pre-existing connections",
        target_plugin_id=target_pid,
        sanitized_config=normalized_mcp_cfg,
        redacted_secret_keys=tuple(redacted_keys),
        source_locator=locator,
    )


def _parse_structured_document(
    *,
    doc: Any,
    source_client: str,
    source_host: str,
    scope: str,
    account: str | None,
    project_ref: str | None,
    profile_ref: str | None,
    locator: str,
    digest: str,
) -> list[MigrationItem]:
    items: list[MigrationItem] = []
    if not isinstance(doc, Mapping):
        items.append(
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "unknown_config", Path(locator).name, locator),
                source_client=source_client,
                source_host=source_host,
                kind="unknown_config",
                name=Path(locator).name,
                version="0.0.0",
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=(),
                auth_requirement="none",
                migration_method="unsupported",
                status="unmigratable",
                blocker="Top-level configuration is not a JSON/TOML object",
                rollback="none_source_untouched",
                source_locator=locator,
            )
        )
        return items

    recognized_any = False

    # 1. MCP Servers (`mcpServers`, `mcp_servers`, `servers`)
    for mcp_key in ("mcpServers", "mcp_servers"):
        mcp_block = doc.get(mcp_key)
        if isinstance(mcp_block, Mapping):
            recognized_any = True
            for srv_name, srv_cfg in sorted(mcp_block.items(), key=lambda kv: str(kv[0])):
                items.append(
                    _parse_mcp_server_entry(
                        server_name=str(srv_name),
                        raw_entry=srv_cfg,
                        source_client=source_client,
                        source_host=source_host,
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        locator=locator,
                    )
                )

    # 2. Model Provider Profiles (`model_providers`, `provider_profiles`, `models`, top-level `model` + `provider`)
    for mp_key in ("model_providers", "provider_profiles", "models"):
        mp_block = doc.get(mp_key)
        if isinstance(mp_block, Mapping):
            recognized_any = True
            for prof_name, prof_cfg in sorted(mp_block.items(), key=lambda kv: str(kv[0])):
                if not isinstance(prof_cfg, Mapping):
                    continue
                clean_cfg, redacted, _ = scrub_config_object(prof_cfg, path=f"$.{mp_key}.{prof_name}")
                provider_name = str(clean_cfg.get("provider") or prof_name).strip()
                is_local_mlx = provider_name.lower() in ("mlx", "local_mlx", "ollama", "local")
                auth_req = (
                    "reauth_required"
                    if redacted or (not is_local_mlx and bool(prof_cfg.get("requires_auth")))
                    else "none"
                )
                target_pid = build_migrated_plugin_id(source_client, scope, "model_profile", str(prof_name))
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "model_profile", str(prof_name), locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="model_profile",
                        name=str(prof_name),
                        version=normalize_semver_or_default(clean_cfg.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref or str(prof_name),
                        provider=provider_name,
                        capabilities=(f"model:{clean_cfg.get('model') or prof_name}",),
                        auth_requirement=auth_req,
                        migration_method="hermes_model_profile",
                        status="importable",
                        rollback=f"gateway.remove({target_pid}) preserving existing model routing",
                        target_plugin_id=target_pid,
                        sanitized_config={
                            "migration_kind": "model_profile",
                            "model": clean_cfg.get("model") or str(prof_name),
                            "provider": provider_name,
                            "base_url": clean_cfg.get("base_url") or clean_cfg.get("endpoint"),
                            "note": "Model routing profile only; subscriptions and raw tokens are never transferred automatically",
                        },
                        redacted_secret_keys=tuple(redacted),
                        source_locator=locator,
                    )
                )

    if isinstance(doc.get("model"), str) and doc["model"].strip():
        recognized_any = True
        model_name = doc["model"].strip()
        clean_top, redacted_top, _ = scrub_config_object(
            {k: doc[k] for k in ("model", "model_provider", "provider", "reasoning_effort", "credential_ref", "api_key") if k in doc},
            path="$.model_config",
        )
        prov = str(clean_top.get("model_provider") or clean_top.get("provider") or source_client)
        target_pid = build_migrated_plugin_id(source_client, scope, "model_profile", model_name)
        items.append(
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "model_profile", model_name, locator),
                source_client=source_client,
                source_host=source_host,
                kind="model_profile",
                name=model_name,
                version="1.0.0",
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=prov,
                capabilities=(f"model:{model_name}",),
                auth_requirement="reauth_required" if redacted_top else "none",
                migration_method="hermes_model_profile",
                status="importable",
                rollback=f"gateway.remove({target_pid})",
                target_plugin_id=target_pid,
                sanitized_config={
                    "migration_kind": "model_profile",
                    **clean_top,
                },
                redacted_secret_keys=tuple(redacted_top),
                source_locator=locator,
            )
        )

    # 3. Agent Harnesses (`agents` / `agent_harnesses`)
    raw_agents = doc.get("agents") or doc.get("agent_harnesses")
    if isinstance(raw_agents, (list, Mapping)):
        recognized_any = True
        agent_entries = (
            [{"name": k, **v} if isinstance(v, Mapping) else {"name": k} for k, v in raw_agents.items()]
            if isinstance(raw_agents, Mapping)
            else [a for a in raw_agents if isinstance(a, Mapping)]
        )
        for ag in agent_entries:
            ag_name = str(ag.get("name") or ag.get("binary") or "agent").strip()
            clean_ag, redacted_ag, _ = scrub_config_object(ag, path=f"$.agents.{ag_name}")
            lower_ag = ag_name.lower()
            if lower_ag in _INFERENCE_ONLY_CLIS or bool(ag.get("inference_only")):
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "agent_harness", ag_name, locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="agent_harness",
                        name=ag_name,
                        version=normalize_semver_or_default(ag.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        provider=ag_name,
                        capabilities=("inference_only",),
                        auth_requirement="none",
                        migration_method="unsupported_inference_only_cli",
                        status="unmigratable",
                        blocker=f"CLI {ag_name!r} is inference-only and cannot be promoted as a full autonomous Agent harness",
                        rollback="none_source_untouched",
                        sanitized_config=clean_ag if isinstance(clean_ag, dict) else {},
                        redacted_secret_keys=tuple(redacted_ag),
                        source_locator=locator,
                    )
                )
            else:
                target_pid = build_migrated_plugin_id(source_client, scope, "agent_harness", ag_name)
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "agent_harness", ag_name, locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="agent_harness",
                        name=ag_name,
                        version=normalize_semver_or_default(ag.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        provider=str(clean_ag.get("provider") or ag_name),
                        capabilities=tuple(clean_ag.get("capabilities") or ("agent.execute",)),
                        auth_requirement="reauth_required" if redacted_ag else "none",
                        migration_method="w03_native_agent_ref",
                        status="importable",
                        rollback=f"gateway.remove({target_pid})",
                        target_plugin_id=target_pid,
                        sanitized_config={"migration_kind": "agent_harness", **clean_ag},
                        redacted_secret_keys=tuple(redacted_ag),
                        source_locator=locator,
                    )
                )

    # 4. Agent Histories / Sessions (`sessions`, `conversations`, `histories`)
    for hist_key in ("sessions", "conversations", "histories", "agent_histories"):
        hist_block = doc.get(hist_key)
        if isinstance(hist_block, list):
            recognized_any = True
            for idx, entry in enumerate(hist_block):
                if not isinstance(entry, Mapping):
                    continue
                sid = str(entry.get("native_session_id") or entry.get("session_id") or entry.get("id") or f"session-{idx}")
                title = scrub_inline_secrets(str(entry.get("title") or sid))
                harness = str(entry.get("harness") or entry.get("executor") or source_client).lower()
                supports_native_resume = bool(
                    entry.get("resumable") is True
                    or (
                        entry.get("resumable") is not False
                        and bool(entry.get("native_session_id"))
                        and harness in _NATIVE_RESUMABLE_HARNESSES
                    )
                )
                history_mode = "resumable_native" if supports_native_resume else "readonly_artifact_summary"
                method = "native_session_ref" if supports_native_resume else "readonly_artifact_import"
                clean_hist, redacted_hist, _ = scrub_config_object(entry, path=f"$.{hist_key}[{idx}]")
                target_pid = build_migrated_plugin_id(source_client, scope, "agent_history", sid)
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "agent_history", sid, locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="agent_history",
                        name=title,
                        alias=sid,
                        version=normalize_semver_or_default(entry.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref or clean_hist.get("cwd"),
                        profile_ref=profile_ref,
                        provider=harness,
                        capabilities=("session.resume",) if supports_native_resume else ("artifact.read",),
                        auth_requirement="none",
                        migration_method=method,
                        status="importable",
                        history_mode=history_mode,
                        rollback=f"gateway.remove({target_pid})",
                        target_plugin_id=target_pid,
                        sanitized_config={
                            "migration_kind": "agent_history",
                            "session_ref": sid,
                            "harness": harness,
                            "history_mode": history_mode,
                            "resumable": supports_native_resume,
                            "note": (
                                "Resumable native agent session reference"
                                if supports_native_resume
                                else "Read-only historical transcript/summary import; live native session resume unsupported"
                            ),
                            "source_digest": digest,
                        },
                        redacted_secret_keys=tuple(redacted_hist),
                        source_locator=locator,
                    )
                )

    # 5. Persistent Routines / Continuous Delegations (`routines`, `schedules`, `jobs`)
    for rt_key in ("routines", "schedules", "jobs"):
        rt_block = doc.get(rt_key)
        if isinstance(rt_block, (list, Mapping)):
            recognized_any = True
            rt_entries = (
                [{"name": k, **v} if isinstance(v, Mapping) else {"name": k} for k, v in rt_block.items()]
                if isinstance(rt_block, Mapping)
                else [r for r in rt_block if isinstance(r, Mapping)]
            )
            for idx, rt in enumerate(rt_entries):
                rt_name = str(rt.get("name") or rt.get("job_id") or rt.get("id") or f"routine-{idx}").strip()
                clean_rt, redacted_rt, _ = scrub_config_object(rt, path=f"$.{rt_key}.{rt_name}")
                schedule = str(clean_rt.get("schedule") or clean_rt.get("cron") or clean_rt.get("interval") or "").strip()
                if not schedule and not clean_rt.get("trigger"):
                    items.append(
                        MigrationItem(
                            item_id=_make_item_id(source_client, scope, "routine", rt_name, locator),
                            source_client=source_client,
                            source_host=source_host,
                            kind="routine",
                            name=rt_name,
                            version="1.0.0",
                            scope=scope,
                            account=account,
                            project_ref=project_ref,
                            profile_ref=profile_ref,
                            provider=source_client,
                            capabilities=("routine.schedule",),
                            auth_requirement="none",
                            migration_method="unsupported",
                            status="unmigratable",
                            blocker="Routine definition is missing both schedule and trigger specification",
                            rollback="none_source_untouched",
                            source_locator=locator,
                        )
                    )
                    continue
                target_pid = build_migrated_plugin_id(source_client, scope, "routine", rt_name)
                source_enabled = bool(clean_rt.get("enabled", True))
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "routine", rt_name, locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="routine",
                        name=rt_name,
                        version=normalize_semver_or_default(clean_rt.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        provider=str(clean_rt.get("provider") or source_client),
                        capabilities=("routine.handoff",),
                        auth_requirement="reauth_required" if redacted_rt else "none",
                        migration_method="single_owner_routine_handoff",
                        status="importable",
                        rollback=f"disable_and_remove_staged_routine({target_pid}) without dual-scheduler activation",
                        target_plugin_id=target_pid,
                        sanitized_config={
                            "migration_kind": "routine",
                            "job_id": str(clean_rt.get("job_id") or clean_rt.get("id") or rt_name),
                            "schedule": schedule,
                            "timezone": str(clean_rt.get("timezone") or "UTC"),
                            "trigger": clean_rt.get("trigger") or {"kind": "cron", "expression": schedule},
                            "conditions": clean_rt.get("conditions") or [],
                            "deadline": clean_rt.get("deadline") or clean_rt.get("expires_at"),
                            "last_receipt": clean_rt.get("last_receipt")
                            or (
                                {
                                    "run_id": clean_rt.get("last_run_id"),
                                    "status": clean_rt.get("last_status") or "succeeded",
                                    "terminal_at": clean_rt.get("last_run_at"),
                                    "receipt_ref": clean_rt.get("last_receipt_ref") or clean_rt.get("last_result_ref"),
                                }
                                if (clean_rt.get("last_run_at") or clean_rt.get("last_receipt_ref") or clean_rt.get("last_status"))
                                else None
                            ),
                            "source_scheduler_active": source_enabled,
                            "target_scheduler_enabled": False,
                            "active_owner": "source" if source_enabled else "paused_none",
                        },
                        redacted_secret_keys=tuple(redacted_rt),
                        source_locator=locator,
                    )
                )

    # 6. Workspace Material Summaries (`materials`, `workspace_materials`)
    for mat_key in ("materials", "workspace_materials"):
        mat_block = doc.get(mat_key)
        if isinstance(mat_block, list):
            recognized_any = True
            for idx, mat in enumerate(mat_block):
                if not isinstance(mat, Mapping):
                    continue
                mname = scrub_inline_secrets(str(mat.get("title") or mat.get("name") or f"material-{idx}"))
                clean_mat, redacted_mat, _ = scrub_config_object(mat, path=f"$.{mat_key}[{idx}]")
                target_pid = build_migrated_plugin_id(source_client, scope, "workspace_material", mname)
                items.append(
                    MigrationItem(
                        item_id=_make_item_id(source_client, scope, "workspace_material", mname, locator),
                        source_client=source_client,
                        source_host=source_host,
                        kind="workspace_material",
                        name=mname,
                        version=normalize_semver_or_default(clean_mat.get("version"), "1.0.0"),
                        scope=scope,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        provider=source_client,
                        capabilities=("material.reference",),
                        auth_requirement="none",
                        migration_method="core_material_ref",
                        status="importable",
                        rollback=f"gateway.remove({target_pid})",
                        target_plugin_id=target_pid,
                        sanitized_config={
                            "migration_kind": "workspace_material",
                            "title": mname,
                            "checksum": clean_mat.get("checksum") or digest,
                            "summary": scrub_inline_secrets(str(clean_mat.get("summary") or ""))[:500],
                        },
                        redacted_secret_keys=tuple(redacted_mat),
                        source_locator=locator,
                    )
                )

    # 7. Proprietary / Closed Capabilities (explicitly retained in denominator as `unmigratable`!)
    for prop_key in ("proprietary_capabilities", "proprietary_extensions", "cursorTab", "shadowWorkspace", "claudeDesktopInternal"):
        if prop_key not in doc or not doc.get(prop_key):
            continue
        recognized_any = True
        prop_val = doc.get(prop_key)
        entries = prop_val if isinstance(prop_val, list) else [prop_val]
        for idx, p_entry in enumerate(entries):
            if isinstance(p_entry, Mapping):
                default_pname = prop_key if not isinstance(prop_val, list) else f"{prop_key}-{idx}"
                pname = str(p_entry.get("name") or default_pname)
                reason = str(
                    p_entry.get("blocker")
                    or p_entry.get("reason")
                    or f"Proprietary host-locked capability ({pname}) has no open export/runtime contract"
                )
                clean_p, redacted_p, _ = scrub_config_object(p_entry, path=f"$.{prop_key}[{idx}]")
            else:
                pname = prop_key if len(entries) == 1 else f"{prop_key}-{idx}"
                reason = f"Proprietary capability {pname!r} is locked to {source_client} client internals"
                clean_p, redacted_p = {"feature": pname}, []
            items.append(
                MigrationItem(
                    item_id=_make_item_id(source_client, scope, "proprietary_capability", pname, locator),
                    source_client=source_client,
                    source_host=source_host,
                    kind="proprietary_capability",
                    name=pname,
                    version="0.0.0",
                    scope=scope,
                    account=account,
                    project_ref=project_ref,
                    profile_ref=profile_ref,
                    provider=source_client,
                    capabilities=(f"proprietary:{pname}",),
                    auth_requirement="none",
                    migration_method="unsupported_proprietary",
                    status="unmigratable",
                    blocker=scrub_inline_secrets(reason),
                    rollback="none_source_untouched",
                    sanitized_config=clean_p if isinstance(clean_p, dict) else {},
                    redacted_secret_keys=tuple(redacted_p),
                    source_locator=locator,
                )
            )

    if not recognized_any:
        clean_unknown, redacted_unk, _ = scrub_config_object(doc, path="$")
        items.append(
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "unknown_config", Path(locator).name, locator),
                source_client=source_client,
                source_host=source_host,
                kind="unknown_config",
                name=Path(locator).name,
                version="0.0.0",
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=(),
                auth_requirement="none",
                migration_method="unsupported_unknown_schema",
                status="unmigratable",
                blocker=f"Unrecognized configuration schema in {locator} (keys: {', '.join(sorted(list(doc.keys()))[:6]) or 'empty'})",
                rollback="none_source_untouched",
                sanitized_config={"top_keys": sorted(str(k) for k in list(doc.keys())[:12]), "digest": digest},
                redacted_secret_keys=tuple(redacted_unk),
                source_locator=locator,
            )
        )

    return items


def _scan_single_file(
    *,
    file_path: Path,
    allowed_roots: Sequence[Path],
    source_client_override: str | None,
    source_host: str,
    scope_override: str | None,
    account: str | None,
    project_ref: str | None,
    profile_ref: str | None,
    max_file_bytes: int,
) -> list[MigrationItem]:
    content, digest, locator = safe_read_text_readonly(
        file_path,
        allowed_roots,
        max_bytes=max_file_bytes,
    )
    fname = file_path.name
    source_client = (
        slugify_plugin_segment(source_client_override, fallback="workspace", max_len=24)
        if source_client_override
        else _infer_source_client(locator)
    )
    scope = _infer_scope(locator, scope_override)

    # Case A: Skill (`SKILL.md`) — static read ONLY, never executes companion scripts!
    if fname == "SKILL.md":
        fm = _parse_yaml_frontmatter(content)
        skill_dir = file_path.parent
        skill_name = fm.get("name") or skill_dir.name or "skill"
        scripts_dir = skill_dir / "scripts"
        script_files: list[str] = []
        if scripts_dir.exists():
            try:
                st_scripts = os.lstat(scripts_dir)
                if stat.S_ISDIR(st_scripts.st_mode) and not stat.S_ISLNK(st_scripts.st_mode):
                    for entry in sorted(os.listdir(scripts_dir))[:25]:
                        script_files.append(entry)
            except OSError:
                pass
        target_pid = build_migrated_plugin_id(source_client, scope, "skill", skill_name)
        return [
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "skill", skill_name, locator),
                source_client=source_client,
                source_host=source_host,
                kind="skill",
                name=skill_name,
                version=normalize_semver_or_default(fm.get("version"), "1.0.0"),
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=(f"skill:{skill_name}",),
                auth_requirement="none",
                migration_method="declarative_skill_bundle",
                status="importable",
                rollback=f"gateway.remove({target_pid})",
                target_plugin_id=target_pid,
                sanitized_config={
                    "migration_kind": "skill",
                    "description": fm.get("description") or f"Imported skill {skill_name}",
                    "license": fm.get("license") or "preserved_source",
                    "checksum": digest,
                    "has_companion_scripts": len(script_files) > 0,
                    "companion_script_names": script_files,
                    "script_execution_policy": "never_auto_execute",
                },
                source_locator=locator,
            )
        ]

    # Case B: Project / Agent Instructions (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursorrules`, `*.mdc`)
    if fname in _INSTRUCTION_FILENAMES or fname.endswith(".mdc"):
        inst_scope = scope_override if scope_override in MIGRATION_SCOPES else "project"
        target_pid = build_migrated_plugin_id(source_client, inst_scope, "instruction", fname)
        _, redacted_inline, _ = scrub_config_object({"preview": content[:400]}, path="$.instruction")
        return [
            MigrationItem(
                item_id=_make_item_id(source_client, inst_scope, "instruction", fname, locator),
                source_client=source_client,
                source_host=source_host,
                kind="instruction",
                name=fname,
                version="1.0.0",
                scope=inst_scope,
                account=account,
                project_ref=project_ref or str(file_path.parent.name),
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=("instruction.context",),
                auth_requirement="none",
                migration_method="project_instruction_ref",
                status="importable",
                rollback=f"gateway.remove({target_pid})",
                target_plugin_id=target_pid,
                sanitized_config={
                    "migration_kind": "instruction",
                    "filename": fname,
                    "checksum": digest,
                    "byte_length": len(content.encode("utf-8")),
                    "summary": scrub_inline_secrets(content[:240]).strip(),
                },
                redacted_secret_keys=tuple(redacted_inline),
                source_locator=locator,
            )
        ]

    # Case C: Markdown chat export (`chat_export*.md` / `conversation*.md`) -> read-only artifact summary
    if fname.endswith(".md"):
        title = fname[:-3]
        target_pid = build_migrated_plugin_id(source_client, scope, "agent_history", title)
        return [
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "agent_history", title, locator),
                source_client=source_client,
                source_host=source_host,
                kind="agent_history",
                name=title,
                version="1.0.0",
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=("artifact.read",),
                auth_requirement="none",
                migration_method="readonly_artifact_import",
                status="importable",
                history_mode="readonly_artifact_summary",
                rollback=f"gateway.remove({target_pid})",
                target_plugin_id=target_pid,
                sanitized_config={
                    "migration_kind": "agent_history",
                    "history_mode": "readonly_artifact_summary",
                    "resumable": False,
                    "checksum": digest,
                    "note": "Markdown transcript imported as read-only summary; not a live resumable native session",
                },
                source_locator=locator,
            )
        ]

    # Case D: TOML config (`config.toml` / `codex.toml`)
    if fname.endswith(".toml"):
        try:
            parsed_toml = tomllib.loads(content)
        except Exception as exc:
            return [
                MigrationItem(
                    item_id=_make_item_id(source_client, scope, "unknown_config", fname, locator),
                    source_client=source_client,
                    source_host=source_host,
                    kind="unknown_config",
                    name=fname,
                    version="0.0.0",
                    scope=scope,
                    account=account,
                    project_ref=project_ref,
                    profile_ref=profile_ref,
                    provider=source_client,
                    capabilities=(),
                    auth_requirement="none",
                    migration_method="unsupported",
                    status="unmigratable",
                    blocker=f"Malformed TOML configuration: {scrub_inline_secrets(str(exc))}",
                    rollback="none_source_untouched",
                    source_locator=locator,
                )
            ]
        return _parse_structured_document(
            doc=parsed_toml,
            source_client=source_client_override or _infer_source_client(locator, parsed_toml),
            source_host=source_host,
            scope=scope,
            account=account,
            project_ref=project_ref,
            profile_ref=profile_ref,
            locator=locator,
            digest=digest,
        )

    # Case E: JSON config
    try:
        parsed_json = json.loads(content)
    except Exception as exc:
        return [
            MigrationItem(
                item_id=_make_item_id(source_client, scope, "unknown_config", fname, locator),
                source_client=source_client,
                source_host=source_host,
                kind="unknown_config",
                name=fname,
                version="0.0.0",
                scope=scope,
                account=account,
                project_ref=project_ref,
                profile_ref=profile_ref,
                provider=source_client,
                capabilities=(),
                auth_requirement="none",
                migration_method="unsupported",
                status="unmigratable",
                blocker=f"Malformed JSON configuration: {scrub_inline_secrets(str(exc))}",
                rollback="none_source_untouched",
                source_locator=locator,
            )
        ]

    eff_client = source_client_override or _infer_source_client(
        locator,
        parsed_json if isinstance(parsed_json, Mapping) else None,
    )
    return _parse_structured_document(
        doc=parsed_json,
        source_client=eff_client,
        source_host=source_host,
        scope=scope,
        account=account,
        project_ref=project_ref,
        profile_ref=profile_ref,
        locator=locator,
        digest=digest,
    )


def _is_discoverable_filename(file_path: Path) -> bool:
    name = file_path.name
    if name == "SKILL.md" or name in _INSTRUCTION_FILENAMES:
        return True
    if name in _KNOWN_JSON_FILENAMES or name in _KNOWN_TOML_FILENAMES:
        return True
    if name.endswith(".mdc") and ".cursor" in file_path.parts:
        return True
    if name.startswith(("chat_export", "conversation_export")) and name.endswith((".md", ".json")):
        return True
    return False


def scan_personal_workspace(
    *,
    allowed_roots: Sequence[Path | str],
    client_specs: Sequence[Mapping[str, Any]] | None = None,
    host_label: str = "local-host",
    default_scope: str = "user",
    default_account: str | None = None,
    fail_on_symlink_escape: bool = False,
    max_file_bytes: int = 512 * 1024,
    max_files: int = 2000,
) -> ScanReport:
    """Perform a strictly read-only personal AI workspace scan inside `allowed_roots`.

    - Rejects symlink escapes outside `allowed_roots` (records in `blocked_paths`, and raises
      `SymlinkEscapeError` immediately when `fail_on_symlink_escape=True` or when an explicit
      `client_specs` path escapes `allowed_roots`).
    - Scrubs all raw tokens, API keys, passwords, cookies, and private credentials.
    - Never executes any discovered scripts or binaries.
    """
    if default_scope not in MIGRATION_SCOPES:
        raise PersonalMigrationError("E_BAD_MANIFEST", f"Unsupported default_scope {default_scope!r}")

    roots = canonicalize_allowed_roots(allowed_roots)
    discovered_items: list[MigrationItem] = []
    blocked_paths: list[BlockedPathRecord] = []
    seen_real_files: set[Path] = set()
    scanned_files_count = 0

    # 1. Explicit client_specs (if supplied): fail closed on any path escaping `allowed_roots`
    if client_specs is not None:
        for idx, spec in enumerate(client_specs):
            if not isinstance(spec, Mapping) or not spec.get("path"):
                raise PersonalMigrationError(
                    "E_BAD_MANIFEST",
                    "Each client_spec must be an object with a non-empty 'path'",
                    path=f"$.client_specs[{idx}]",
                )
            spec_path = Path(str(spec["path"])).expanduser()
            real_path, _ = validate_path_within_roots(spec_path, roots)
            st = os.lstat(real_path)
            spec_client = str(spec["source_client"]) if spec.get("source_client") else None
            spec_scope = str(spec["scope"]) if spec.get("scope") else None
            spec_account = str(spec["account"]) if spec.get("account") else default_account
            spec_project = str(spec["project_ref"]) if spec.get("project_ref") else None
            spec_profile = str(spec["profile_ref"]) if spec.get("profile_ref") else None

            if stat.S_ISREG(st.st_mode):
                if real_path not in seen_real_files:
                    seen_real_files.add(real_path)
                    scanned_files_count += 1
                    discovered_items.extend(
                        _scan_single_file(
                            file_path=real_path,
                            allowed_roots=roots,
                            source_client_override=spec_client,
                            source_host=host_label,
                            scope_override=spec_scope,
                            account=spec_account,
                            project_ref=spec_project,
                            profile_ref=spec_profile,
                            max_file_bytes=max_file_bytes,
                        )
                    )
            elif stat.S_ISDIR(st.st_mode):
                _walk_directory_readonly(
                    start_dir=real_path,
                    allowed_roots=roots,
                    source_client_override=spec_client,
                    source_host=host_label,
                    scope_override=spec_scope,
                    account=spec_account,
                    project_ref=spec_project,
                    profile_ref=spec_profile,
                    fail_on_symlink_escape=fail_on_symlink_escape,
                    max_file_bytes=max_file_bytes,
                    max_files=max_files,
                    seen_real_files=seen_real_files,
                    discovered_items=discovered_items,
                    blocked_paths=blocked_paths,
                    counter_box=[scanned_files_count],
                )
                scanned_files_count = len(seen_real_files)

    # 2. Walk `allowed_roots` if `client_specs` was omitted (or walk roots for general discovery when requested)
    if client_specs is None:
        counter_box = [scanned_files_count]
        for root in roots:
            _walk_directory_readonly(
                start_dir=root,
                allowed_roots=roots,
                source_client_override=None,
                source_host=host_label,
                scope_override=None,
                account=default_account,
                project_ref=None,
                profile_ref=None,
                fail_on_symlink_escape=fail_on_symlink_escape,
                max_file_bytes=max_file_bytes,
                max_files=max_files,
                seen_real_files=seen_real_files,
                discovered_items=discovered_items,
                blocked_paths=blocked_paths,
                counter_box=counter_box,
            )

    # Deterministic sort by (source_client, scope, kind, name, item_id)
    sorted_items = tuple(
        sorted(
            discovered_items,
            key=lambda it: (it.source_client, it.scope, it.kind, it.name, it.item_id),
        )
    )
    sorted_blocked = tuple(sorted(blocked_paths, key=lambda b: (b.locator, b.code)))
    coverage = compute_coverage_summary(sorted_items)
    scan_digest = canonical_json_sha256({
        "allowed_roots": [str(r) for r in roots],
        "items": [it.to_dict() for it in sorted_items],
        "blocked_paths": [b.to_dict() for b in sorted_blocked],
    })
    return ScanReport(
        scan_id=f"scan-{scan_digest[7:19]}",
        scanned_at=utc_now_iso(),
        host_label=host_label,
        allowed_roots=tuple(str(r) for r in roots),
        items=sorted_items,
        blocked_paths=sorted_blocked,
        coverage=coverage,
        scan_digest=scan_digest,
    )


def _walk_directory_readonly(
    *,
    start_dir: Path,
    allowed_roots: Sequence[Path],
    source_client_override: str | None,
    source_host: str,
    scope_override: str | None,
    account: str | None,
    project_ref: str | None,
    profile_ref: str | None,
    fail_on_symlink_escape: bool,
    max_file_bytes: int,
    max_files: int,
    seen_real_files: set[Path],
    discovered_items: list[MigrationItem],
    blocked_paths: list[BlockedPathRecord],
    counter_box: list[int],
) -> None:
    for cur_root_str, dirnames, filenames in os.walk(start_dir, topdown=True, followlinks=False):
        cur_dir = Path(cur_root_str)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname in _IGNORED_DIRS:
                continue
            cand_dir = cur_dir / dname
            try:
                lst = os.lstat(cand_dir)
            except OSError:
                continue
            if stat.S_ISLNK(lst.st_mode):
                try:
                    validate_path_within_roots(cand_dir, allowed_roots)
                except SymlinkEscapeError as exc:
                    if fail_on_symlink_escape:
                        raise
                    blocked_paths.append(
                        BlockedPathRecord(
                            locator=dname,
                            reason=exc.message,
                            code=exc.code,
                        )
                    )
                    continue
                # Even for in-root directory symlinks, do not recurse via symlink to avoid cycles
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if counter_box[0] >= max_files:
                return
            cand_file = cur_dir / fname
            try:
                lst = os.lstat(cand_file)
            except OSError:
                continue

            if stat.S_ISLNK(lst.st_mode):
                try:
                    real_target, _ = validate_path_within_roots(cand_file, allowed_roots)
                except SymlinkEscapeError as exc:
                    if fail_on_symlink_escape:
                        raise
                    blocked_paths.append(
                        BlockedPathRecord(
                            locator=fname,
                            reason=exc.message,
                            code=exc.code,
                        )
                    )
                    continue
                if not _is_discoverable_filename(cand_file):
                    continue
                cand_to_read = real_target
            else:
                if not stat.S_ISREG(lst.st_mode):
                    continue
                if not _is_discoverable_filename(cand_file):
                    continue
                cand_to_read = cand_file

            if cand_to_read in seen_real_files:
                continue
            seen_real_files.add(cand_to_read)
            counter_box[0] += 1

            try:
                discovered_items.extend(
                    _scan_single_file(
                        file_path=cand_to_read,
                        allowed_roots=allowed_roots,
                        source_client_override=source_client_override,
                        source_host=source_host,
                        scope_override=scope_override,
                        account=account,
                        project_ref=project_ref,
                        profile_ref=profile_ref,
                        max_file_bytes=max_file_bytes,
                    )
                )
            except SymlinkEscapeError as exc:
                if fail_on_symlink_escape:
                    raise
                blocked_paths.append(
                    BlockedPathRecord(locator=fname, reason=exc.message, code=exc.code)
                )
            except PersonalMigrationError as exc:
                blocked_paths.append(
                    BlockedPathRecord(locator=fname, reason=exc.message, code=exc.code)
                )
