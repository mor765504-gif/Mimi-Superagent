"""Blueprint P0 MCP-First Vertical Workflow & Engine (V17P-W11 / Gate P16).

Provides:
- Validated first-party `PluginDescriptor` (`source_kind="first_party"`, `runtime_kind="mcp"`)
- Real read-only Git repository inspection (`BlueprintEngine`) at fixed commits/refs
- Evidence-backed `feature_inventory`, `target_gap_spec`, and executable `acceptance_requirements`
- Durable stage checkpoints (`stage1_inventory`, `stage2_gaps`, `stage3_spec`) under
  `PluginStoreLayout.domain_dir_for("mimi.vertical.blueprint")` with per-stage execution counters
  proving zero duplicate work across interruption and restart/resume
- `BlueprintWorkflowClient` driving the real stdio MCP server via `CanonicalMcpManager` (W05)
  + `HostAuthorityAdapter` (W07)
"""
from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    CapabilityDeclaration,
    CapabilityGrant,
    HostIdentityRef,
    MIMI_UI_CONTRACT,
    PluginCapabilityBinding,
    PluginContractError,
    PluginDescriptor,
    PluginInvocationResult,
    PluginUiEvent,
    SourceRef,
    validate_plugin_descriptor,
)
from adapters.plugin_gateway.mcp import (
    CanonicalMcpManager,
    McpInvocationContext,
    McpServerConfig,
    OwnerKey,
)
from adapters.plugin_gateway.security import HostAuthorityAdapter

from .storage import DomainStateStore, sha256_bytes, sha256_file, utc_now_iso, validate_safe_key

BLUEPRINT_PLUGIN_ID = "mimi.vertical.blueprint"
BLUEPRINT_VERSION = "1.0.0"
BLUEPRINT_PROVIDER_ID = "mcp-first-party"
BLUEPRINT_SERVER_ID = "mimi-vertical-blueprint"
BLUEPRINT_STAGES = ("stage1_inventory", "stage2_gaps", "stage3_spec")

BLUEPRINT_SERVER_SCRIPT = Path(__file__).resolve().with_name("blueprint_mcp_server.py")

MAX_INSPECT_FILE_BYTES = 512 * 1024
TEXT_EXTENSIONS = frozenset((
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".json", ".yaml", ".yml", ".toml", ".md", ".txt",
    ".sh", ".sql", ".css", ".html", ".swift", ".go", ".rs",
))

_JS_SYMBOL_PATTERNS = (
    ("function", re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")),
    ("class", re.compile(r"^\s*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)\b")),
    ("const", re.compile(r"^\s*export\s+(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=")),
)
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_GIT_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


def blueprint_tool_definitions() -> list[dict[str, Any]]:
    """Canonical MCP tool definitions shared by descriptor and stdio MCP server."""
    return [
        {
            "name": "blueprint_inspect_repos",
            "description": (
                "Stage 1: Inspect two authorized local Git repositories at fixed commits/refs "
                "and persist an evidence-backed feature_inventory checkpoint."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "source_repo": {"type": "string"},
                    "source_ref": {"type": "string"},
                    "target_repo": {"type": "string"},
                    "target_ref": {"type": "string"},
                },
                "required": ["job_id", "source_repo", "source_ref", "target_repo", "target_ref"],
            },
        },
        {
            "name": "blueprint_diff_inventory",
            "description": (
                "Stage 2: Compute target_gap_spec from a committed stage1_inventory checkpoint "
                "without re-executing stage 1."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                },
                "required": ["job_id"],
            },
        },
        {
            "name": "blueprint_generate_spec",
            "description": (
                "Stage 3: Generate blueprint_spec and executable acceptance_requirements from "
                "a committed stage2_gaps checkpoint."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                },
                "required": ["job_id"],
            },
        },
        {
            "name": "blueprint_resume_job",
            "description": (
                "Resume a persisted Blueprint job from disk, executing only uncommitted stages "
                "(supports optional stop_after_stage boundary interruption)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "source_repo": {"type": "string"},
                    "source_ref": {"type": "string"},
                    "target_repo": {"type": "string"},
                    "target_ref": {"type": "string"},
                    "stop_after_stage": {"type": "string"},
                },
                "required": ["job_id"],
            },
        },
    ]


def build_blueprint_plugin_descriptor() -> PluginDescriptor:
    """Build and validate the first-party MCP PluginDescriptor for Blueprint P0."""
    digest = f"sha256:{sha256_file(BLUEPRINT_SERVER_SCRIPT)}" if BLUEPRINT_SERVER_SCRIPT.is_file() else (
        f"sha256:{sha256_bytes(b'blueprint_mcp_server.py')}"
    )
    caps = tuple(
        CapabilityDeclaration(
            raw_name=tool["name"],
            kind="tool",
            input_schema=tool["inputSchema"],
            display_alias=f"blueprint.{tool['name']}",
            description=tool["description"],
            mutating=False,
        )
        for tool in blueprint_tool_definitions()
    )
    descriptor = PluginDescriptor(
        schema_version=CONTRACT_VERSION,
        plugin_id=BLUEPRINT_PLUGIN_ID,
        version=BLUEPRINT_VERSION,
        publisher="mimi-first-party",
        source_kind="first_party",
        source_ref=SourceRef(
            kind="first_party",
            digest=digest,
            path="adapters/plugin_gateway/verticals/blueprint_mcp_server.py",
        ),
        runtime_kind="mcp",
        platforms=("darwin", "linux"),
        capabilities=caps,
        required_grants=("tool.invoke", "fs.read"),
        required_host_features=("mcp.stdio",),
    )
    return validate_plugin_descriptor(descriptor.to_dict())


def _is_within_allowed_roots(target: Path, allowed_roots: Sequence[Path]) -> bool:
    if not allowed_roots:
        return False
    real_target = Path(os.path.realpath(str(target)))
    for root in allowed_roots:
        real_root = Path(os.path.realpath(str(root)))
        try:
            real_target.relative_to(real_root)
            return True
        except ValueError:
            continue
    return False


def _run_git_readonly(repo_dir: Path, args: Sequence[str], *, text: bool = True) -> str | bytes:
    cmd = ["git", "-C", str(repo_dir), "--no-pager", *args]
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Read-only git command failed ({' '.join(args)}): {err or proc.returncode}",
        )
    if text:
        return proc.stdout.decode("utf-8", errors="replace")
    return proc.stdout


def _extract_symbols(rel_path: str, content: str) -> list[dict[str, Any]]:
    ext = Path(rel_path).suffix.lower()
    symbols: list[dict[str, Any]] = []

    if ext == ".py":
        try:
            tree = ast.parse(content, filename=rel_path)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    methods = [
                        child.name
                        for child in node.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    symbols.append({
                        "name": node.name,
                        "kind": "class",
                        "line": int(node.lineno),
                        "methods": methods,
                    })
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append({
                        "name": node.name,
                        "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                        "line": int(node.lineno),
                        "args": [arg.arg for arg in node.args.args],
                    })
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id.isupper():
                            symbols.append({
                                "name": target.id,
                                "kind": "constant",
                                "line": int(node.lineno),
                            })
            return symbols

    if ext in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"):
        for lineno, line in enumerate(content.splitlines(), start=1):
            for kind, pat in _JS_SYMBOL_PATTERNS:
                m = pat.match(line)
                if m:
                    symbols.append({
                        "name": m.group(1),
                        "kind": kind,
                        "line": lineno,
                    })
                    break
        return symbols

    if ext == ".md":
        for lineno, line in enumerate(content.splitlines(), start=1):
            m = _MD_HEADING_RE.match(line)
            if m:
                symbols.append({
                    "name": m.group(2).strip(),
                    "kind": f"heading_h{len(m.group(1))}",
                    "line": lineno,
                })
        return symbols

    if ext == ".json":
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                for key in sorted(parsed.keys()):
                    symbols.append({"name": str(key), "kind": "json_key", "line": 1})
        except json.JSONDecodeError:
            pass
    return symbols


def _inspect_single_git_repo(repo_path: Path, ref: str) -> dict[str, Any]:
    if not repo_path.is_dir():
        raise PluginContractError("E_BAD_MANIFEST", f"Repository directory does not exist: {repo_path.name}")
    commit_sha = str(_run_git_readonly(repo_path, ["rev-parse", "--verify", f"{ref}^{{commit}}"])).strip()
    if not _GIT_COMMIT_RE.fullmatch(commit_sha):
        raise PluginContractError("E_BAD_MANIFEST", f"Resolved ref {ref!r} is not a valid git commit SHA")

    meta_raw = str(_run_git_readonly(repo_path, ["log", "-1", "--format=%H\x1f%s\x1f%cI", commit_sha])).strip()
    meta_parts = meta_raw.split("\x1f")
    commit_subject = meta_parts[1] if len(meta_parts) > 1 else ""
    committed_at = meta_parts[2] if len(meta_parts) > 2 else ""

    tree_raw = _run_git_readonly(repo_path, ["ls-tree", "-r", "-z", commit_sha], text=False)
    assert isinstance(tree_raw, bytes)
    files: dict[str, dict[str, Any]] = {}
    all_symbols: list[dict[str, Any]] = []

    for entry in tree_raw.split(b"\x00"):
        if not entry:
            continue
        header, _, raw_rel = entry.partition(b"\t")
        if not raw_rel:
            continue
        header_parts = header.decode("utf-8", errors="replace").split()
        if len(header_parts) < 3 or header_parts[1] != "blob":
            continue
        blob_sha = header_parts[2]
        rel_path = raw_rel.decode("utf-8", errors="replace")

        raw_bytes = _run_git_readonly(repo_path, ["show", f"{commit_sha}:{rel_path}"], text=False)
        assert isinstance(raw_bytes, bytes)
        file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        is_binary = b"\x00" in raw_bytes[:4096]
        symbols: list[dict[str, Any]] = []
        line_count = 0

        if not is_binary and len(raw_bytes) <= MAX_INSPECT_FILE_BYTES:
            text_val = raw_bytes.decode("utf-8", errors="replace")
            line_count = len(text_val.splitlines())
            if Path(rel_path).suffix.lower() in TEXT_EXTENSIONS or not Path(rel_path).suffix:
                symbols = _extract_symbols(rel_path, text_val)

        files[rel_path] = {
            "path": rel_path,
            "git_blob_sha": blob_sha,
            "sha256": file_sha256,
            "bytes": len(raw_bytes),
            "line_count": line_count,
            "is_binary": is_binary,
            "symbols": symbols,
        }
        for sym in symbols:
            all_symbols.append({
                "file": rel_path,
                "name": sym["name"],
                "kind": sym["kind"],
                "line": sym["line"],
                "commit": commit_sha,
            })

    return {
        "repo_path": str(Path(os.path.realpath(str(repo_path)))),
        "repo_name": repo_path.name,
        "requested_ref": ref,
        "commit": commit_sha,
        "commit_subject": commit_subject,
        "committed_at": committed_at,
        "file_count": len(files),
        "symbol_count": len(all_symbols),
        "files": files,
        "symbols": all_symbols,
    }


class BlueprintEngine:
    """Durable, checkpointed Blueprint P0 workflow engine backed by `DomainStateStore`."""

    def __init__(self, state_root: str | Path, *, allowed_roots: Sequence[str | Path]) -> None:
        self.store = DomainStateStore(state_root, BLUEPRINT_PLUGIN_ID)
        self.allowed_roots = tuple(Path(os.path.realpath(str(p))) for p in allowed_roots)

    def _job_segments(self, job_id: str) -> tuple[str, str]:
        safe_id = validate_safe_key(job_id, "$.job_id")
        return ("jobs", f"{safe_id}.json")

    def load_job(self, job_id: str) -> dict[str, Any] | None:
        return self.store.read_json(*self._job_segments(job_id))

    def _save_job(self, job: dict[str, Any]) -> tuple[Path, str]:
        job["updated_at"] = utc_now_iso()
        return self.store.write_json(job, *self._job_segments(job["job_id"]))

    def _authorize_repo(self, repo_str: str, field_name: str) -> Path:
        if not isinstance(repo_str, str) or not repo_str.strip():
            raise PluginContractError("E_BAD_MANIFEST", f"{field_name} must be a non-empty path", path=f"$.{field_name}")
        p = Path(repo_str)
        if not p.is_absolute():
            raise PluginContractError("E_BAD_MANIFEST", f"{field_name} must be an absolute path", path=f"$.{field_name}")
        real_p = Path(os.path.realpath(str(p)))
        if not _is_within_allowed_roots(real_p, self.allowed_roots):
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Repository path for {field_name} is outside authorized local roots",
                path=f"$.{field_name}",
            )
        return real_p

    def _init_or_load_job(
        self,
        job_id: str,
        *,
        source_repo: str | None = None,
        source_ref: str | None = None,
        target_repo: str | None = None,
        target_ref: str | None = None,
    ) -> dict[str, Any]:
        safe_id = validate_safe_key(job_id, "$.job_id")
        existing = self.load_job(safe_id)
        if existing is not None:
            return existing
        if not (source_repo and source_ref and target_repo and target_ref):
            raise PluginContractError(
                "E_NOT_INSTALLED",
                f"Blueprint job {safe_id!r} does not exist and repository inputs were not provided",
            )
        src_path = self._authorize_repo(source_repo, "source_repo")
        tgt_path = self._authorize_repo(target_repo, "target_repo")
        now = utc_now_iso()
        job: dict[str, Any] = {
            "schema_version": "v17p-blueprint-job/1",
            "plugin_id": BLUEPRINT_PLUGIN_ID,
            "version": BLUEPRINT_VERSION,
            "job_id": safe_id,
            "status": "initialized",
            "created_at": now,
            "updated_at": now,
            "inputs": {
                "source_repo": str(src_path),
                "source_ref": str(source_ref),
                "target_repo": str(tgt_path),
                "target_ref": str(target_ref),
            },
            "stage_executions": {
                "stage1_inventory": 0,
                "stage2_gaps": 0,
                "stage3_spec": 0,
            },
            "completed_stages": [],
            "checkpoints": {
                "stage1_inventory": None,
                "stage2_gaps": None,
                "stage3_spec": None,
            },
        }
        self._save_job(job)
        return job

    def inspect_repos(
        self,
        *,
        job_id: str,
        source_repo: str,
        source_ref: str,
        target_repo: str,
        target_ref: str,
    ) -> dict[str, Any]:
        """Stage 1 (`stage1_inventory`): inspect both Git repos at fixed commits/refs."""
        job = self._init_or_load_job(
            job_id,
            source_repo=source_repo,
            source_ref=source_ref,
            target_repo=target_repo,
            target_ref=target_ref,
        )
        src_path = self._authorize_repo(source_repo, "source_repo")
        tgt_path = self._authorize_repo(target_repo, "target_repo")

        # Never re-execute an already-committed stage1_inventory with matching inputs!
        if (
            "stage1_inventory" in job["completed_stages"]
            and isinstance(job["checkpoints"].get("stage1_inventory"), dict)
            and job["inputs"]["source_repo"] == str(src_path)
            and job["inputs"]["source_ref"] == str(source_ref)
            and job["inputs"]["target_repo"] == str(tgt_path)
            and job["inputs"]["target_ref"] == str(target_ref)
        ):
            ckpt_path = self.store.resolve_path(*self._job_segments(job["job_id"]))
            return {
                "job_id": job["job_id"],
                "stage": "stage1_inventory",
                "reused_checkpoint": True,
                "status": job["status"],
                "completed_stages": list(job["completed_stages"]),
                "stage_executions": dict(job["stage_executions"]),
                "feature_inventory": job["checkpoints"]["stage1_inventory"],
                "checkpoint_path": str(ckpt_path),
            }

        source_inv = _inspect_single_git_repo(src_path, str(source_ref))
        target_inv = _inspect_single_git_repo(tgt_path, str(target_ref))
        feature_inventory = {
            "inspected_at": utc_now_iso(),
            "source": source_inv,
            "target": target_inv,
        }

        job["stage_executions"]["stage1_inventory"] = int(job["stage_executions"]["stage1_inventory"]) + 1
        job["checkpoints"]["stage1_inventory"] = feature_inventory
        if "stage1_inventory" not in job["completed_stages"]:
            job["completed_stages"].append("stage1_inventory")
        job["status"] = "stage1_committed"
        ckpt_path, ckpt_digest = self._save_job(job)

        return {
            "job_id": job["job_id"],
            "stage": "stage1_inventory",
            "reused_checkpoint": False,
            "status": job["status"],
            "completed_stages": list(job["completed_stages"]),
            "stage_executions": dict(job["stage_executions"]),
            "feature_inventory": feature_inventory,
            "checkpoint_path": str(ckpt_path),
            "checkpoint_digest": ckpt_digest,
        }

    def diff_inventory(self, *, job_id: str) -> dict[str, Any]:
        """Stage 2 (`stage2_gaps`): compute target_gap_spec from committed stage1_inventory."""
        job = self.load_job(job_id)
        if job is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Blueprint job {job_id!r} not found")
        inv = job["checkpoints"].get("stage1_inventory")
        if "stage1_inventory" not in job["completed_stages"] or not isinstance(inv, dict):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Stage 1 (stage1_inventory) must be committed before running stage 2 (stage2_gaps)",
            )

        if "stage2_gaps" in job["completed_stages"] and isinstance(job["checkpoints"].get("stage2_gaps"), dict):
            ckpt_path = self.store.resolve_path(*self._job_segments(job["job_id"]))
            return {
                "job_id": job["job_id"],
                "stage": "stage2_gaps",
                "reused_checkpoint": True,
                "status": job["status"],
                "completed_stages": list(job["completed_stages"]),
                "stage_executions": dict(job["stage_executions"]),
                "target_gap_spec": job["checkpoints"]["stage2_gaps"],
                "checkpoint_path": str(ckpt_path),
            }

        src = inv["source"]
        tgt = inv["target"]
        src_files: dict[str, dict[str, Any]] = src["files"]
        tgt_files: dict[str, dict[str, Any]] = tgt["files"]
        src_commit = src["commit"]
        tgt_commit = tgt["commit"]

        missing_files: list[dict[str, Any]] = []
        missing_symbols: list[dict[str, Any]] = []
        modified_files: list[dict[str, Any]] = []
        matched_files: list[dict[str, Any]] = []
        target_only_files: list[dict[str, Any]] = []

        for rel_path in sorted(src_files.keys()):
            sf = src_files[rel_path]
            tf = tgt_files.get(rel_path)
            if tf is None:
                missing_files.append({
                    "path": rel_path,
                    "source_commit": src_commit,
                    "target_commit": tgt_commit,
                    "source_sha256": sf["sha256"],
                    "source_blob_sha": sf["git_blob_sha"],
                    "source_symbols": [s["name"] for s in sf["symbols"]],
                })
                for sym in sf["symbols"]:
                    missing_symbols.append({
                        "path": rel_path,
                        "symbol": sym["name"],
                        "kind": sym["kind"],
                        "source_line": sym["line"],
                        "source_commit": src_commit,
                        "target_commit": tgt_commit,
                        "reason": "file_missing_in_target",
                    })
                continue

            if sf["sha256"] == tf["sha256"]:
                matched_files.append({
                    "path": rel_path,
                    "sha256": sf["sha256"],
                    "source_commit": src_commit,
                    "target_commit": tgt_commit,
                })
                continue

            src_sym_map = {(s["name"], s["kind"]): s for s in sf["symbols"]}
            tgt_sym_keys = {(s["name"], s["kind"]) for s in tf["symbols"]}
            missing_in_file = []
            for key, sym in sorted(src_sym_map.items()):
                if key not in tgt_sym_keys:
                    missing_in_file.append(sym["name"])
                    missing_symbols.append({
                        "path": rel_path,
                        "symbol": sym["name"],
                        "kind": sym["kind"],
                        "source_line": sym["line"],
                        "source_commit": src_commit,
                        "target_commit": tgt_commit,
                        "reason": "symbol_missing_in_modified_file",
                    })
            added_in_target = sorted(
                name for (name, kind) in (tgt_sym_keys - set(src_sym_map.keys()))
            )
            modified_files.append({
                "path": rel_path,
                "source_commit": src_commit,
                "target_commit": tgt_commit,
                "source_sha256": sf["sha256"],
                "target_sha256": tf["sha256"],
                "missing_in_target_symbols": missing_in_file,
                "added_in_target_symbols": added_in_target,
            })

        for rel_path in sorted(set(tgt_files.keys()) - set(src_files.keys())):
            tf = tgt_files[rel_path]
            target_only_files.append({
                "path": rel_path,
                "target_commit": tgt_commit,
                "target_sha256": tf["sha256"],
                "target_symbols": [s["name"] for s in tf["symbols"]],
            })

        target_gap_spec = {
            "computed_at": utc_now_iso(),
            "source_commit": src_commit,
            "target_commit": tgt_commit,
            "summary": {
                "missing_files_count": len(missing_files),
                "missing_symbols_count": len(missing_symbols),
                "modified_files_count": len(modified_files),
                "matched_files_count": len(matched_files),
                "target_only_files_count": len(target_only_files),
            },
            "missing_files_in_target": missing_files,
            "missing_symbols_in_target": missing_symbols,
            "modified_files": modified_files,
            "matched_files": matched_files,
            "target_only_files": target_only_files,
        }

        job["stage_executions"]["stage2_gaps"] = int(job["stage_executions"]["stage2_gaps"]) + 1
        job["checkpoints"]["stage2_gaps"] = target_gap_spec
        if "stage2_gaps" not in job["completed_stages"]:
            job["completed_stages"].append("stage2_gaps")
        job["status"] = "stage2_committed"
        ckpt_path, ckpt_digest = self._save_job(job)

        return {
            "job_id": job["job_id"],
            "stage": "stage2_gaps",
            "reused_checkpoint": False,
            "status": job["status"],
            "completed_stages": list(job["completed_stages"]),
            "stage_executions": dict(job["stage_executions"]),
            "target_gap_spec": target_gap_spec,
            "checkpoint_path": str(ckpt_path),
            "checkpoint_digest": ckpt_digest,
        }

    def generate_spec(self, *, job_id: str) -> dict[str, Any]:
        """Stage 3 (`stage3_spec`): emit blueprint_spec and executable acceptance_requirements."""
        job = self.load_job(job_id)
        if job is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Blueprint job {job_id!r} not found")
        inv = job["checkpoints"].get("stage1_inventory")
        gaps = job["checkpoints"].get("stage2_gaps")
        if (
            "stage2_gaps" not in job["completed_stages"]
            or not isinstance(inv, dict)
            or not isinstance(gaps, dict)
        ):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Stage 2 (stage2_gaps) must be committed before running stage 3 (stage3_spec)",
            )

        if "stage3_spec" in job["completed_stages"] and isinstance(job["checkpoints"].get("stage3_spec"), dict):
            ckpt_path = self.store.resolve_path(*self._job_segments(job["job_id"]))
            saved = job["checkpoints"]["stage3_spec"]
            return {
                "job_id": job["job_id"],
                "stage": "stage3_spec",
                "reused_checkpoint": True,
                "status": job["status"],
                "completed_stages": list(job["completed_stages"]),
                "stage_executions": dict(job["stage_executions"]),
                "blueprint_spec": saved["blueprint_spec"],
                "acceptance_requirements": saved["acceptance_requirements"],
                "checkpoint_path": str(ckpt_path),
            }

        src = inv["source"]
        tgt = inv["target"]
        requirements: list[dict[str, Any]] = []
        req_idx = 0

        for mf in gaps["missing_files_in_target"]:
            req_idx += 1
            requirements.append({
                "req_id": f"BP-REQ-{req_idx:03d}",
                "category": "missing_file",
                "title": f"Implement missing file {mf['path']} in target repository",
                "source_evidence": {
                    "repo": src["repo_name"],
                    "commit": src["commit"],
                    "file_path": mf["path"],
                    "sha256": mf["source_sha256"],
                    "symbols": mf["source_symbols"],
                },
                "target_baseline": {
                    "repo": tgt["repo_name"],
                    "commit": tgt["commit"],
                    "file_path": mf["path"],
                    "present": False,
                },
                "executable_check": {
                    "kind": "file_and_symbols_present",
                    "target_path": mf["path"],
                    "required_symbols": mf["source_symbols"],
                    "source_commit": src["commit"],
                    "target_commit": tgt["commit"],
                },
            })

        for mod in gaps["modified_files"]:
            req_idx += 1
            requirements.append({
                "req_id": f"BP-REQ-{req_idx:03d}",
                "category": "symbol_or_behavior_divergence",
                "title": f"Reconcile divergence in {mod['path']} against source commit {src['commit'][:10]}",
                "source_evidence": {
                    "repo": src["repo_name"],
                    "commit": src["commit"],
                    "file_path": mod["path"],
                    "sha256": mod["source_sha256"],
                },
                "target_baseline": {
                    "repo": tgt["repo_name"],
                    "commit": tgt["commit"],
                    "file_path": mod["path"],
                    "sha256": mod["target_sha256"],
                    "missing_symbols": mod["missing_in_target_symbols"],
                    "added_symbols": mod["added_in_target_symbols"],
                },
                "executable_check": {
                    "kind": "symbol_parity_check",
                    "target_path": mod["path"],
                    "required_symbols": mod["missing_in_target_symbols"],
                    "source_sha256": mod["source_sha256"],
                    "target_sha256": mod["target_sha256"],
                    "source_commit": src["commit"],
                    "target_commit": tgt["commit"],
                },
            })

        if not requirements:
            req_idx += 1
            requirements.append({
                "req_id": f"BP-REQ-{req_idx:03d}",
                "category": "parity_verified",
                "title": "Confirm zero feature file/symbol gaps between pinned source and target commits",
                "source_evidence": {"repo": src["repo_name"], "commit": src["commit"]},
                "target_baseline": {"repo": tgt["repo_name"], "commit": tgt["commit"]},
                "executable_check": {
                    "kind": "zero_gap_assertion",
                    "source_commit": src["commit"],
                    "target_commit": tgt["commit"],
                },
            })

        blueprint_spec = {
            "spec_version": "v17p-blueprint-spec/1",
            "generated_at": utc_now_iso(),
            "job_id": job["job_id"],
            "source_repo": {
                "name": src["repo_name"],
                "path": src["repo_path"],
                "requested_ref": src["requested_ref"],
                "commit": src["commit"],
                "commit_subject": src["commit_subject"],
                "file_count": src["file_count"],
                "symbol_count": src["symbol_count"],
            },
            "target_repo": {
                "name": tgt["repo_name"],
                "path": tgt["repo_path"],
                "requested_ref": tgt["requested_ref"],
                "commit": tgt["commit"],
                "commit_subject": tgt["commit_subject"],
                "file_count": tgt["file_count"],
                "symbol_count": tgt["symbol_count"],
            },
            "gap_summary": dict(gaps["summary"]),
            "cited_source_files": sorted(src["files"].keys()),
            "cited_target_files": sorted(tgt["files"].keys()),
            "acceptance_requirement_count": len(requirements),
        }

        stage3_payload = {
            "blueprint_spec": blueprint_spec,
            "acceptance_requirements": requirements,
        }

        job["stage_executions"]["stage3_spec"] = int(job["stage_executions"]["stage3_spec"]) + 1
        job["checkpoints"]["stage3_spec"] = stage3_payload
        if "stage3_spec" not in job["completed_stages"]:
            job["completed_stages"].append("stage3_spec")
        job["status"] = "completed"
        ckpt_path, ckpt_digest = self._save_job(job)

        return {
            "job_id": job["job_id"],
            "stage": "stage3_spec",
            "reused_checkpoint": False,
            "status": job["status"],
            "completed_stages": list(job["completed_stages"]),
            "stage_executions": dict(job["stage_executions"]),
            "blueprint_spec": blueprint_spec,
            "acceptance_requirements": requirements,
            "checkpoint_path": str(ckpt_path),
            "checkpoint_digest": ckpt_digest,
        }

    def resume_job(
        self,
        *,
        job_id: str,
        source_repo: str | None = None,
        source_ref: str | None = None,
        target_repo: str | None = None,
        target_ref: str | None = None,
        stop_after_stage: str | None = None,
    ) -> dict[str, Any]:
        """Resume a Blueprint job from durable checkpoints, running only uncommitted stages."""
        if stop_after_stage is not None and stop_after_stage not in BLUEPRINT_STAGES:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                f"stop_after_stage must be one of {BLUEPRINT_STAGES}",
                path="$.stop_after_stage",
            )

        job = self._init_or_load_job(
            job_id,
            source_repo=source_repo,
            source_ref=source_ref,
            target_repo=target_repo,
            target_ref=target_ref,
        )
        inputs = job["inputs"]
        executed_this_call: list[str] = []
        reused_stages: list[str] = []

        # Stage 1
        if "stage1_inventory" in job["completed_stages"]:
            reused_stages.append("stage1_inventory")
        else:
            res1 = self.inspect_repos(
                job_id=job["job_id"],
                source_repo=inputs["source_repo"],
                source_ref=inputs["source_ref"],
                target_repo=inputs["target_repo"],
                target_ref=inputs["target_ref"],
            )
            if not res1["reused_checkpoint"]:
                executed_this_call.append("stage1_inventory")
            job = self.load_job(job["job_id"]) or job

        if stop_after_stage == "stage1_inventory":
            job["status"] = "paused_after_stage1"
            ckpt_path, _ = self._save_job(job)
            return self._build_resume_response(job, executed_this_call, reused_stages, ckpt_path)

        # Stage 2
        if "stage2_gaps" in job["completed_stages"]:
            reused_stages.append("stage2_gaps")
        else:
            res2 = self.diff_inventory(job_id=job["job_id"])
            if not res2["reused_checkpoint"]:
                executed_this_call.append("stage2_gaps")
            job = self.load_job(job["job_id"]) or job

        if stop_after_stage == "stage2_gaps":
            job["status"] = "paused_after_stage2"
            ckpt_path, _ = self._save_job(job)
            return self._build_resume_response(job, executed_this_call, reused_stages, ckpt_path)

        # Stage 3
        if "stage3_spec" in job["completed_stages"]:
            reused_stages.append("stage3_spec")
        else:
            res3 = self.generate_spec(job_id=job["job_id"])
            if not res3["reused_checkpoint"]:
                executed_this_call.append("stage3_spec")
            job = self.load_job(job["job_id"]) or job

        ckpt_path = self.store.resolve_path(*self._job_segments(job["job_id"]))
        return self._build_resume_response(job, executed_this_call, reused_stages, ckpt_path)

    def _build_resume_response(
        self,
        job: dict[str, Any],
        executed_this_call: list[str],
        reused_stages: list[str],
        ckpt_path: Path,
    ) -> dict[str, Any]:
        stage3 = job["checkpoints"].get("stage3_spec") or {}
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "completed_stages": list(job["completed_stages"]),
            "executed_stages_this_call": executed_this_call,
            "reused_stages": reused_stages,
            "stage_executions": dict(job["stage_executions"]),
            "feature_inventory": job["checkpoints"].get("stage1_inventory"),
            "target_gap_spec": job["checkpoints"].get("stage2_gaps"),
            "blueprint_spec": stage3.get("blueprint_spec"),
            "acceptance_requirements": stage3.get("acceptance_requirements"),
            "checkpoint_path": str(ckpt_path),
        }


def extract_mcp_structured_payload(mcp_result: Mapping[str, Any]) -> dict[str, Any]:
    """Extract structured JSON payload from standard MCP tools/call result."""
    if mcp_result.get("isError") is True:
        text = ""
        for item in mcp_result.get("content") or ():
            if isinstance(item, Mapping) and isinstance(item.get("text"), str):
                text = item["text"]
                break
        raise PluginContractError("E_TRANSPORT_FAILURE", text or "MCP tool returned isError=true")
    sc = mcp_result.get("structuredContent")
    if isinstance(sc, Mapping):
        return dict(sc)
    for item in mcp_result.get("content") or ():
        if isinstance(item, Mapping) and isinstance(item.get("text"), str):
            parsed = json.loads(item["text"])
            if isinstance(parsed, Mapping):
                return dict(parsed)
    raise PluginContractError("E_BAD_MANIFEST", "MCP tool result lacked structured JSON content")


@dataclass
class BlueprintWorkflowSession:
    """Authoritative runtime handle for invoking Blueprint MCP tools via W05 + W07."""

    manager: CanonicalMcpManager
    authority: HostAuthorityAdapter
    host_ref: str
    host_identity: HostIdentityRef
    installation_id: str
    generation: int
    owner_key: OwnerKey
    grants: dict[str, tuple[CapabilityGrant, str]]
    session_id: str = "sess-blueprint"
    run_id: str = "run-blueprint"
    _seq: int = 0

    def call_tool(
        self,
        raw_tool_name: str,
        arguments: Mapping[str, Any],
    ) -> tuple[dict[str, Any], PluginInvocationResult, PluginUiEvent]:
        if raw_tool_name not in self.grants:
            raise PluginContractError("E_GRANT_DENIED", f"No active grant for Blueprint tool {raw_tool_name!r}")
        grant, grant_ref = self.grants[raw_tool_name]
        binding = PluginCapabilityBinding(
            host_identity=self.host_identity,
            installation_id=self.installation_id,
            plugin_id=BLUEPRINT_PLUGIN_ID,
            version=BLUEPRINT_VERSION,
            generation=self.generation,
            raw_provider_id=BLUEPRINT_PROVIDER_ID,
            raw_server_id=BLUEPRINT_SERVER_ID,
            raw_tool_name=raw_tool_name,
            display_alias=f"blueprint.{raw_tool_name}",
        )
        # Pre-transport W07 HostAuthorityAdapter gate
        authorized = self.authority.authorize_capability_call(
            self.host_ref,
            binding,
            grant_ref=grant_ref,
            model_args=arguments,
            required_scope="tool.invoke",
        )
        inv_ctx = McpInvocationContext(
            binding=binding,
            grant=authorized.grant,
            current_host_identity=authorized.host_identity,
            current_installation_generation=self.generation,
            required_scope="tool.invoke",
            session_id=self.session_id,
            run_id=self.run_id,
            mutating=False,
        )
        raw_res = self.manager.call_tool(
            owner_key=self.owner_key,
            raw_provider_id=BLUEPRINT_PROVIDER_ID,
            raw_server_id=BLUEPRINT_SERVER_ID,
            raw_tool_name=raw_tool_name,
            arguments=authorized.clean_args,
            invocation_context=inv_ctx,
        )
        payload = extract_mcp_structured_payload(raw_res)
        inv_result = PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol="capability/v1",
            plugin_id=BLUEPRINT_PLUGIN_ID,
            version=BLUEPRINT_VERSION,
            installation_id=self.installation_id,
            generation=self.generation,
            raw_provider_id=BLUEPRINT_PROVIDER_ID,
            raw_server_id=BLUEPRINT_SERVER_ID,
            raw_tool_name=raw_tool_name,
            status="ok",
            transport_ok=True,
            data=payload,
            evidence_refs=(payload["checkpoint_path"],) if payload.get("checkpoint_path") else (),
            gaps=(),
            usage_refs=(),
            job_ref=payload.get("job_id"),
        )
        self._seq += 1
        ui_event = PluginUiEvent(
            contract=MIMI_UI_CONTRACT,
            type="tool.status",
            session_id=self.session_id,
            run_id=self.run_id,
            activity_id=f"act-bp-{self._seq}",
            plugin_id=BLUEPRINT_PLUGIN_ID,
            version=BLUEPRINT_VERSION,
            tool_name=raw_tool_name,
            generation=self.generation,
            status="ok",
            payload={
                "job_id": payload.get("job_id"),
                "stage_status": payload.get("status"),
                "completed_stages": payload.get("completed_stages", []),
            },
            seq=self._seq,
        )
        return payload, inv_result, ui_event

    def dispose(self) -> None:
        self.manager.dispose_server(self.owner_key)


def mount_blueprint_mcp_session(
    *,
    manager: CanonicalMcpManager,
    authority: HostAuthorityAdapter,
    host_ref: str,
    state_root: str | Path,
    allowed_roots: Sequence[str | Path],
    installation_id: str = "inst-blueprint-1",
    scope_key: str = "scope-blueprint",
    connection_key: str = "conn-blueprint-stdio",
    python_executable: str | None = None,
    session_id: str = "sess-blueprint",
    run_id: str = "run-blueprint",
) -> BlueprintWorkflowSession:
    """Register, authorize, and connect the real stdio Blueprint MCP server via W05 + W07."""
    descriptor = build_blueprint_plugin_descriptor()
    existing_inst = authority.get_installation(installation_id)
    if existing_inst is None:
        authority.register_installation(
            installation_id=installation_id,
            plugin_id=descriptor.plugin_id,
            version=descriptor.version,
            generation=1,
            enabled=False,
        )
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    elif not existing_inst.enabled:
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    else:
        inst = existing_inst

    grants: dict[str, tuple[CapabilityGrant, str]] = {}
    host_identity: HostIdentityRef | None = None
    for cap in descriptor.capabilities:
        grant, grant_ref = authority.issue_grant(
            host_ref,
            installation_id=inst.installation_id,
            raw_provider_id=BLUEPRINT_PROVIDER_ID,
            raw_server_id=BLUEPRINT_SERVER_ID,
            raw_tool_name=cap.raw_name,
            scopes=("tool.invoke", "fs.read"),
            grant_approved=True,
        )
        grants[cap.raw_name] = (grant, grant_ref)
        host_identity = grant.host_identity

    assert host_identity is not None
    py_exe = python_executable or sys.executable
    cmd = [
        py_exe,
        str(BLUEPRINT_SERVER_SCRIPT),
        "--state-root",
        str(Path(os.path.realpath(str(state_root)))),
    ]
    for root in allowed_roots:
        cmd.extend(["--allowed-root", str(Path(os.path.realpath(str(root))))])

    cfg = McpServerConfig(
        scope_key=scope_key,
        connection_key=connection_key,
        raw_provider_id=BLUEPRINT_PROVIDER_ID,
        raw_server_id=BLUEPRINT_SERVER_ID,
        transport="stdio",
        command=tuple(cmd),
        display_alias="blueprint",
        enabled=True,
        active_grant=True,
        package_state="installed_disabled",
        generation=inst.generation,
    )
    status = manager.register_server(cfg, auto_connect=True)
    if status.runtime_state != "ready":
        raise PluginContractError(
            "E_HEALTH_FAILED",
            f"Blueprint MCP server failed readiness gate (state={status.runtime_state})",
        )

    return BlueprintWorkflowSession(
        manager=manager,
        authority=authority,
        host_ref=host_ref,
        host_identity=host_identity,
        installation_id=inst.installation_id,
        generation=inst.generation,
        owner_key=cfg.owner_key,
        grants=grants,
        session_id=session_id,
        run_id=run_id,
    )
