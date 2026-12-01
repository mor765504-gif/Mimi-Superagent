#!/usr/bin/env python3
"""Authoritative V17M-W11 local CI runner, workflow auditor, dual-repo pairing verifier,
and isolated temp-root macOS/CLI packaging smoke helper.

This helper is read-only with respect to product checkouts, Git refs, system launchd,
and live user Application Support directories. Every check emits structured JSON receipts
containing top-level (`status`, `command`, `exit`, `sha`, `platform`, `blocker_class`)
as well as full AGENTS.md acceptance receipt metadata.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import textwrap
from typing import Any
from unittest.mock import patch

try:
    import yaml as _pyyaml
except ImportError:  # pragma: no cover - fallback only if PyYAML is absent
    _pyyaml = None


REPO_ROOT = Path(__file__).resolve().parents[2]

SOURCE_WORKFLOW_NAMES: tuple[str, ...] = (
    "convergence-tests.yml",
    "mimi-product.yml",
    "public-extract.yml",
    "installed-student.yml",
)

PAIRED_WORKFLOW_NAMES: tuple[str, ...] = (
    "context-governance.yml",
    "execution-gateway.yml",
    "paired-source.yml",
)

PINNED_HERMES_COMMIT = "c07501ec411b5364e5b12b7258c25a6a4c758545"

REQUIRED_CONVERGENCE_MOODLE_PACKAGE = "parse5"

REQUIRED_PAYLOAD_CLOSURE_TARGETS: tuple[str, ...] = (
    "deploy/hermes/patch_hermes_v17r_reliability.py",
    "deploy/hermes/plugins/mimi_media_evidence/__init__.py",
    "deploy/hermes/plugins/mimi_media_evidence/plugin.yaml",
    "deploy/hermes/plugins/mimi_media_evidence/projector.py",
    "adapters/search_evidence/__init__.py",
    "adapters/search_evidence/cache.py",
    "adapters/search_evidence/evidence.py",
    "adapters/search_evidence/extract.py",
    "adapters/search_evidence/host_web.py",
    "adapters/search_evidence/image_ranking.py",
    "adapters/search_evidence/mcp_server.py",
    "adapters/search_evidence/occurrence.py",
    "adapters/search_evidence/ranking.py",
    "adapters/search_evidence/ref_binding.py",
    "adapters/search_evidence/service.py",
    "adapters/search_evidence/providers/__init__.py",
    "engineering/parallel_control/runners.py",
)

EXPECTED_PAIRED_PATH_MAPPING: dict[str, str] = {
    "backend": ".",
    "frontend": "frontend",
    "mac": "mac",
    "tools": "tools",
}

EXPECTED_EXCLUDED_SOURCE_PATHS: tuple[str, ...] = (
    "docs/reports/2026-11-11-audit/repository-index.json",
    "docs/reports/2026-11-11-audit/coverage.json",
    "docs/reports/2026-11-11-audit/proposals-audit.md",
    "docs/reports/2026-11-11-audit/proposals-audit.json",
    "docs/history/guidance-20261111/nested/original/research/research-os/docs/guides/codex-runtime-orchestration.md",
    "docs/history/guidance-20261111/nested/original/projects/asli-video-pipeline/workflows/ENGINEERING.md",
    "docs/history/guidance-20261111/nested/original/research/jeon/CONTROL.md",
    "docs/history/guidance-20261111/nested/original/research/jeon/MASTER_PROMPT.md",
    "docs/history/guidance-20261111/nested/original/research/research-os/CLAUDE.md",
    "docs/history/guidance-20261111/nested/original/projects/asli-video-pipeline/workflows/ROUTER.md",
    "docs/history/guidance-20261111/nested/original/research/jeon/AGENTS.md",
    "docs/history/guidance-20261111/nested/original/research/jeon/README.md",
)

EXPECTED_DOCUMENTATION_OVERLAYS: tuple[str, ...] = (
    "backend/docs/program/NEXT.md",
    "frontend/AGENTS.md",
    "backend/docs/reports/2026-11-11-audit/README.md",
    "backend/docs/history/guidance-20261111/nested/README.md",
    "backend/docs/history/guidance-20261111/nested/manifest.json",
    "backend/docs/history/guidance-20261111/README.md",
)

ALLOWED_RELEASE_ENTRY_OVERLAYS: frozenset[str] = frozenset(
    {
        "sources.lock.json",
        ".gitignore",
        "AGENTS.md",
        "README.md",
        "backend/.gitignore",
        "backend/AGENTS.md",
        "backend/README.md",
    }
)

ROOT_PRESERVED_PREFIXES: tuple[str, ...] = ("frontend/", "mac/", "tools/")
ROOT_PRESERVED_FILES: frozenset[str] = frozenset(
    {
        "requirements-convergence.txt",
        "tests/test_public_release.py",
        "tests/test_release_export_closure.py",
        "tests/test_release_mac.py",
        "tests/test_superagent.py",
        "tests/test_v17m_w11_release_ci.py",
    }
)

CANONICAL_PRIVATE_PREFIXES: tuple[str, ...] = (
    "incoming/",
    "projects/",
    "research/",
    "materials/",
    "tools/repository_consolidation/",
    ".claude/",
    ".local/",
    ".build/",
    ".git/",
)

ALLOWED_VPS_SNAPSHOT_SYMLINKS: frozenset[str] = frozenset(
    {
        "vps/opt-assisthub/intelligence-production/current",
        "vps/opt-assisthub/intelligence-v2/current",
    }
)

BACKEND_MAPPED_PREFIXES: tuple[str, ...] = (
    "core/",
    "adapters/",
    "android/",
    "deploy/",
    "attendance/",
    "engineering/",
    "ios/",
    "plugins/",
    "runtime/",
    "sre/",
    "vps/",
    ".github/",
    "tests/",
)

KNOWN_INDEPENDENT_RELEASE_EXACT: frozenset[str] = frozenset(
    {
        ".github/workflows/context-governance.yml",
        ".github/workflows/execution-gateway.yml",
        ".github/workflows/paired-source.yml",
        "backend/.github/workflows/org-sync.yml",
        "LICENSE",
        "NOTICE.md",
        "README.zh-CN.md",
        "docs/OPERATIONS.md",
        "docs/OPERATIONS.zh-CN.md",
        "docs/PRIVACY-WITHDRAWAL.md",
        "docs/PUBLICATION.md",
        "docs/SOURCE-PROMOTION.md",
        "tests/test_import_sources.py",
        "tools/verify_sources.py",
    }
)

KNOWN_INDEPENDENT_RELEASE_PREFIXES: tuple[str, ...] = (
    "docs/guide/",
    "docs/history/release-guidance-20261111/",
    "docs/plans/2026-11-04-mcp-lifecycle/",
    "docs/plans/2026-11-05-meetings-authority/",
    "docs/plans/2026-11-10-context-governance-wiring.md",
    "deliveries/",
    "tools/superagent/",
)

EPHEMERAL_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".DS_Store",
        ".venv",
        "venv",
        ".local",
        ".build",
    }
)

RECEIPT_REQUIRED_KEYS: tuple[str, ...] = (
    "status",
    "command",
    "exit",
    "sha",
    "platform",
    "blocker_class",
)

VALID_STATUSES: frozenset[str] = frozenset({"PASS", "FAIL", "NOT_RUN", "UNVERIFIED"})
VALID_SUSPECTED_CLASSES: frozenset[str] = frozenset(
    {
        "PRODUCT_DEFECT",
        "ENVIRONMENT",
        "TEST_HARNESS",
        "EXTERNAL_TRANSIENT",
        "STALE_STATE",
        "ACCEPTED_EXCEPTION",
    }
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_host_platform(
    *,
    sys_platform: str | None = None,
    machine: str | None = None,
) -> str:
    raw_sys = (sys_platform or platform.system()).strip().lower()
    if raw_sys.startswith("darwin"):
        os_tag = "darwin"
    elif raw_sys.startswith("linux"):
        os_tag = "linux"
    elif raw_sys.startswith("win"):
        os_tag = "windows"
    else:
        os_tag = raw_sys or "unknown"

    raw_arch = (machine or platform.machine()).strip().lower()
    if raw_arch in ("arm64", "aarch64"):
        arch_tag = "arm64"
    elif raw_arch in ("x86_64", "amd64", "x64"):
        arch_tag = "x64"
    else:
        arch_tag = raw_arch or "unknown"
    return f"{os_tag}-{arch_tag}"


def resolve_git_sha(repo_root: Path, *, timeout: int = 10) -> str:
    try:
        root = Path(repo_root).resolve()
        if not root.is_dir():
            return "UNKNOWN"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ALLOW_PROTOCOL": "",
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "LC_ALL": "C",
            }
        )
        proc = subprocess.run(
            ["git", "-c", "protocol.allow=never", "--no-optional-locks", "-C", str(root), "rev-parse", "--verify", "HEAD^{commit}"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        candidate = proc.stdout.strip()
        if proc.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", candidate):
            return candidate
    except (OSError, subprocess.SubprocessError):
        pass
    return "UNKNOWN"


def make_receipt(
    *,
    status: str,
    stage: str,
    command: str,
    exit_code: int | None,
    sha: str,
    platform_id: str | None = None,
    blocker_class: str | None = None,
    suspected_class: str | None = None,
    expected: str = "",
    actual: str = "",
    environment: str | None = None,
    reproducibility: str = "deterministic",
    downstream_impact: str = "none",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid_receipt_status:{status}")
    if status == "PASS":
        blocker_class = None
    elif blocker_class is None:
        blocker_class = "UNCLASSIFIED_BLOCKER"
    if suspected_class is not None and suspected_class not in VALID_SUSPECTED_CLASSES:
        raise ValueError(f"invalid_suspected_class:{suspected_class}")

    plat = platform_id or detect_host_platform()
    candidate_sha = sha if (sha == "UNKNOWN" or re.fullmatch(r"[0-9a-f]{40}", str(sha))) else "UNKNOWN"
    ts = _utc_now_iso()
    receipt: dict[str, Any] = {
        "status": status,
        "command": command,
        "exit": exit_code,
        "sha": candidate_sha,
        "platform": plat,
        "blocker_class": blocker_class,
        "stage": stage,
        "expected": expected,
        "actual": actual,
        "evidence": {
            "command": command,
            "exit": exit_code,
            "candidate": candidate_sha,
            "environment": environment or plat,
            "time": ts,
        },
        "suspected_class": suspected_class,
        "reproducibility": reproducibility,
        "downstream_impact": downstream_impact,
    }
    if details is not None:
        receipt["details"] = details
    return receipt


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _load_module_no_bytecode(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"module_load_failed:{path}")
    module = importlib.util.module_from_spec(spec)
    prev = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = prev
    return module


def _normalize_darwin_tmp(path: Path) -> Path:
    if sys.platform == "darwin" and path.parts[:2] == ("/", "tmp"):
        return Path("/private/tmp").joinpath(*path.parts[2:])
    return path


def _has_symlink_component(path: Path) -> bool:
    return any(item.is_symlink() for item in (path, *path.parents))


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


# ---------------------------------------------------------------------------
# 1. Workflow YAML Parser & Applicable Command / Target Verifier
# ---------------------------------------------------------------------------


def _load_yaml_document(text: str) -> dict[str, Any]:
    if _pyyaml is None:
        raise RuntimeError("PyYAML is required to parse GitHub Actions workflows")
    parsed = _pyyaml.safe_load(text)
    if not isinstance(parsed, dict):
        raise ValueError("workflow_yaml_root_not_mapping")
    normalized: dict[str, Any] = {}
    for key, value in parsed.items():
        # YAML 1.1 parses unquoted `on:` as boolean True.
        norm_key = "on" if key is True else str(key)
        normalized[norm_key] = value
    return normalized


def _extract_commands_from_run_script(run_script: str) -> dict[str, Any]:
    """Extract executable commands, referenced scripts, requirement files, test targets,
    and embedded test-case identifiers from a GitHub Actions `run:` block.
    """
    python_scripts: list[str] = []
    npm_commands: list[str] = []
    pytest_targets: list[str] = []
    unittest_suites: list[str] = []
    requirement_files: list[str] = []
    embedded_test_ids: list[str] = []
    pinned_commits: list[str] = []
    shell_commands: list[str] = []

    for sha_match in re.finditer(r"\b([0-9a-f]{40})\b", run_script):
        sha_val = sha_match.group(1)
        if sha_val not in pinned_commits:
            pinned_commits.append(sha_val)

    # Extract embedded unittest prefix + names tuple patterns (public-extract.yml & installed-student.yml)
    prefix_match = re.search(
        r"""prefix\s*=\s*['"]([A-Za-z0-9_.]+)['"]""",
        run_script,
    )
    if prefix_match:
        prefix = prefix_match.group(1)
        tuple_match = re.search(
            r"""(?:for\s+name\s+in|names\s*=)\s*\(\s*((?:['"]test_[A-Za-z0-9_]+['"]\s*,?\s*)+)\)""",
            run_script,
            re.DOTALL,
        )
        if tuple_match:
            for t_match in re.finditer(r"""['"](test_[A-Za-z0-9_]+)['"]""", tuple_match.group(1)):
                full_id = prefix + t_match.group(1)
                if full_id not in embedded_test_ids:
                    embedded_test_ids.append(full_id)

    # Strip heredoc payloads when scanning shell command lines so inline Python literals
    # are not mistaken for top-level shell commands.
    lines = run_script.splitlines()
    heredoc_delim: str | None = None
    shell_only_lines: list[str] = []
    idx = 0
    while idx < len(lines):
        raw_line = lines[idx]
        if heredoc_delim is not None:
            if raw_line.strip() == heredoc_delim:
                heredoc_delim = None
            idx += 1
            continue
        hd_match = re.search(r"<<-?\s*['\"]?([A-Za-z0-9_]+)['\"]?", raw_line)
        shell_only_lines.append(raw_line)
        if hd_match:
            heredoc_delim = hd_match.group(1)
        idx += 1

    # Join line continuations (`\`) for multi-line pip / pytest commands
    joined_shell_lines: list[str] = []
    buf = ""
    for line in shell_only_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            if buf:
                joined_shell_lines.append(buf.strip())
                buf = ""
            continue
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
        else:
            buf += stripped
            joined_shell_lines.append(buf.strip())
            buf = ""
    if buf:
        joined_shell_lines.append(buf.strip())

    for cmd_line in joined_shell_lines:
        shell_commands.append(cmd_line)

        # `for suite in test_a.py test_b.py; do`
        loop_match = re.search(r"\bfor\s+\w+\s+in\s+([^;]+);", cmd_line)
        if loop_match:
            for tok in loop_match.group(1).split():
                if tok.startswith("test_") and tok.endswith(".py") and tok not in unittest_suites:
                    unittest_suites.append(tok)

        # `-r path/to/requirements.txt` (including quoted "$PE_SOURCE/..." forms)
        for req_match in re.finditer(r"""(?:^|\s)-r\s+["']?([^\s"']+)["']?""", cmd_line):
            req_path = req_match.group(1)
            for prefix_var in ("$PE_SOURCE/", "$IS_SOURCE/", "${GITHUB_WORKSPACE}/", "$GITHUB_WORKSPACE/"):
                if req_path.startswith(prefix_var):
                    req_path = req_path[len(prefix_var) :]
            if not req_path.startswith("$") and req_path not in requirement_files:
                requirement_files.append(req_path)

        # `npm ...`
        for npm_match in re.finditer(r"\b(npm\s+(?:ci|rebuild|run\s+\S+|test)[^\n;|]*)", cmd_line):
            val = npm_match.group(1).strip()
            if val not in npm_commands:
                npm_commands.append(val)

        # `pytest ...`
        if "pytest" in cmd_line and ("-m pytest" in cmd_line or cmd_line.startswith("pytest ")):
            try:
                tokens = shlex.split(cmd_line)
            except ValueError:
                tokens = cmd_line.split()
            after_pytest = False
            skip_next = False
            for tok in tokens:
                if skip_next:
                    skip_next = False
                    continue
                if tok == "pytest":
                    after_pytest = True
                    continue
                if not after_pytest:
                    continue
                if tok in ("-o", "-k", "-m", "-c", "--rootdir"):
                    skip_next = True
                    continue
                if tok.startswith("-"):
                    continue
                if tok.endswith(".py") and not tok.startswith("$") and tok not in pytest_targets:
                    pytest_targets.append(tok)

        # Direct `python` / `python3` script invocations
        for py_match in re.finditer(
            r"""(?:^|\s|[;&|])\S*python3?\b(?:\s+-[BuI]+)*\s+([^\s"';|><]+)""",
            cmd_line,
        ):
            target = py_match.group(1).strip()
            if target in ("-", "-m", "-c") or target.startswith("-"):
                continue
            for prefix_var in ("$PE_SOURCE/", "$IS_SOURCE/", "${GITHUB_WORKSPACE}/", "$GITHUB_WORKSPACE/"):
                if target.startswith(prefix_var):
                    target = target[len(prefix_var) :]
            if target.startswith("$"):
                continue
            if target.endswith(".py") and target not in python_scripts:
                python_scripts.append(target)

    # Also inspect `REQUIRED_SCRIPTS = (...)` inside checkout bootstrap/verifier blocks
    req_scripts_match = re.search(r"REQUIRED_SCRIPTS\s*=\s*\(([^)]+)\)", run_script, re.DOTALL)
    if req_scripts_match:
        for s_match in re.finditer(r"""['"]([^'"]+\.py)['"]""", req_scripts_match.group(1)):
            sp = s_match.group(1)
            if sp not in python_scripts:
                python_scripts.append(sp)

    return {
        "shell_commands": shell_commands,
        "python_scripts": python_scripts,
        "npm_commands": npm_commands,
        "pytest_targets": pytest_targets,
        "unittest_suites": unittest_suites,
        "requirement_files": requirement_files,
        "embedded_test_ids": embedded_test_ids,
        "pinned_commits": pinned_commits,
    }


def _classify_job_platform_applicability(
    workflow_file: str,
    job_id: str,
    job_spec: dict[str, Any],
    run_blobs: list[str],
    *,
    host_platform: str,
) -> dict[str, Any]:
    runs_on_raw = json.dumps(job_spec.get("runs-on", ""), sort_keys=True)
    matrix_inc = (
        ((job_spec.get("strategy") or {}).get("matrix") or {}).get("include")
        if isinstance(job_spec.get("strategy"), dict)
        else None
    )
    combined_runs = "\n".join(run_blobs)
    strict_linux_x64 = (
        "platform.system() == 'Linux' and os.uname().machine == 'x86_64'" in combined_runs
        or "platform.system()=='Linux' and os.uname().machine=='x86_64'" in combined_runs
        or job_id == "installed-linux"
    )
    host_is_linux_x64 = host_platform == "linux-x64"
    host_is_darwin = host_platform.startswith("darwin-")

    matrix_platforms: list[str] = []
    if isinstance(matrix_inc, list):
        for entry in matrix_inc:
            if isinstance(entry, dict) and "os" in entry:
                matrix_platforms.append(str(entry["os"]))

    if strict_linux_x64:
        return {
            "applicable_on_host": host_is_linux_x64,
            "strict_linux_x64_only": True,
            "matrix_os": matrix_platforms,
            "runs_on_expression": runs_on_raw,
            "host_status_if_unrun": "PASS" if host_is_linux_x64 else "NOT_RUN",
            "blocker_class": None if host_is_linux_x64 else "PLATFORM_LINUX_X64_REQUIRED",
            "reason": (
                "Host is linux-x64"
                if host_is_linux_x64
                else f"Job {workflow_file}:{job_id} strictly asserts Linux x86_64 runtime and provisions linux-x64 Node archive; cannot run or be claimed PASS on {host_platform}."
            ),
        }

    if matrix_platforms:
        has_macos_leg = any("macos" in m.lower() for m in matrix_platforms)
        has_linux_leg = any("ubuntu" in m.lower() or "linux" in m.lower() for m in matrix_platforms)
        applicable = (host_is_darwin and has_macos_leg) or (host_platform.startswith("linux-") and has_linux_leg)
        unmatched_legs = [
            m
            for m in matrix_platforms
            if (host_is_darwin and "macos" not in m.lower())
            or (host_platform.startswith("linux-") and "macos" in m.lower())
        ]
        return {
            "applicable_on_host": applicable,
            "strict_linux_x64_only": False,
            "matrix_os": matrix_platforms,
            "unmatched_matrix_legs": unmatched_legs,
            "runs_on_expression": runs_on_raw,
            "blocker_class": None if applicable else "PLATFORM_MATRIX_MISMATCH",
            "reason": (
                f"Host {host_platform} matches matrix leg(s); unmatched remote leg(s): {unmatched_legs}"
                if applicable
                else f"Host {host_platform} matches none of {matrix_platforms}"
            ),
        }

    # Portable single-OS ubuntu-latest jobs (e.g. mimi-product.yml, paired-source.yml, context-governance.yml)
    # whose underlying Python/Node commands can run locally on macOS as local pre-verification while Linux VM parity stays distinct.
    return {
        "applicable_on_host": True,
        "strict_linux_x64_only": False,
        "matrix_os": [],
        "ci_runner_target": "linux" if ("ubuntu-latest" in runs_on_raw or "Linux" in runs_on_raw) else "host",
        "runs_on_expression": runs_on_raw,
        "blocker_class": None,
        "reason": f"Commands are portable for local pre-verification on {host_platform}; CI VM runner target declared as {runs_on_raw}.",
    }


def parse_workflow_file(workflow_path: Path, *, host_platform: str | None = None) -> dict[str, Any]:
    path = Path(workflow_path)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"workflow_missing_or_symlink:{path}")
    plat = host_platform or detect_host_platform()
    raw_text = path.read_text(encoding="utf-8")
    doc = _load_yaml_document(raw_text)

    wf_name = str(doc.get("name") or path.stem)
    on_spec = doc.get("on", {})
    triggers = sorted(on_spec.keys()) if isinstance(on_spec, dict) else ([str(on_spec)] if on_spec else [])
    jobs_raw = doc.get("jobs")
    if not isinstance(jobs_raw, dict) or not jobs_raw:
        raise ValueError(f"workflow_jobs_empty:{path.name}")

    jobs_out: dict[str, Any] = {}
    all_python_scripts: list[str] = []
    all_npm_commands: list[str] = []
    all_pytest_targets: list[str] = []
    all_unittest_suites: list[str] = []
    all_requirement_files: list[str] = []
    all_embedded_test_ids: list[str] = []
    all_external_checkouts: list[dict[str, Any]] = []

    for job_id, job_spec in jobs_raw.items():
        if not isinstance(job_spec, dict):
            raise ValueError(f"workflow_job_invalid:{path.name}:{job_id}")
        steps_raw = job_spec.get("steps")
        if not isinstance(steps_raw, list) or not steps_raw:
            raise ValueError(f"workflow_steps_empty:{path.name}:{job_id}")

        parsed_steps: list[dict[str, Any]] = []
        run_blobs: list[str] = []
        job_scripts: list[str] = []
        job_npm: list[str] = []
        job_pytest: list[str] = []
        job_unittest: list[str] = []
        job_reqs: list[str] = []
        job_embedded_ids: list[str] = []

        for idx, step in enumerate(steps_raw):
            if not isinstance(step, dict):
                raise ValueError(f"workflow_step_invalid:{path.name}:{job_id}:{idx}")
            step_entry: dict[str, Any] = {
                "index": idx,
                "name": step.get("name") or step.get("uses") or f"step-{idx}",
                "id": step.get("id"),
                "if": step.get("if"),
                "uses": step.get("uses"),
                "working_directory": step.get("working-directory"),
            }
            if isinstance(step.get("with"), dict):
                step_entry["with"] = step["with"]
                uses_str = str(step.get("uses") or "")
                if uses_str.startswith("actions/checkout") and "repository" in step["with"]:
                    ext = {
                        "repository": step["with"].get("repository"),
                        "ref": step["with"].get("ref"),
                        "path": step["with"].get("path"),
                    }
                    all_external_checkouts.append(ext)
            if "run" in step and isinstance(step["run"], str):
                run_text = step["run"]
                run_blobs.append(run_text)
                extracted = _extract_commands_from_run_script(run_text)
                step_entry["extracted"] = extracted
                for item, dest, global_dest in (
                    (extracted["python_scripts"], job_scripts, all_python_scripts),
                    (extracted["npm_commands"], job_npm, all_npm_commands),
                    (extracted["pytest_targets"], job_pytest, all_pytest_targets),
                    (extracted["unittest_suites"], job_unittest, all_unittest_suites),
                    (extracted["requirement_files"], job_reqs, all_requirement_files),
                    (extracted["embedded_test_ids"], job_embedded_ids, all_embedded_test_ids),
                ):
                    for val in item:
                        if val not in dest:
                            dest.append(val)
                        if val not in global_dest:
                            global_dest.append(val)
            parsed_steps.append(step_entry)

        applicability = _classify_job_platform_applicability(
            path.name, str(job_id), job_spec, run_blobs, host_platform=plat
        )
        jobs_out[str(job_id)] = {
            "job_id": str(job_id),
            "name": str(job_spec.get("name") or job_id),
            "timeout_minutes": job_spec.get("timeout-minutes"),
            "steps_count": len(parsed_steps),
            "steps": parsed_steps,
            "python_scripts": job_scripts,
            "npm_commands": job_npm,
            "pytest_targets": job_pytest,
            "unittest_suites": job_unittest,
            "requirement_files": job_reqs,
            "embedded_test_ids": job_embedded_ids,
            "applicability": applicability,
        }

    return {
        "file": path.name,
        "path": str(path),
        "sha256": _sha256_file(path),
        "workflow_name": wf_name,
        "triggers": triggers,
        "permissions": doc.get("permissions"),
        "jobs": jobs_out,
        "summary": {
            "python_scripts": all_python_scripts,
            "npm_commands": all_npm_commands,
            "pytest_targets": all_pytest_targets,
            "unittest_suites": all_unittest_suites,
            "requirement_files": all_requirement_files,
            "embedded_test_ids": all_embedded_test_ids,
            "external_checkouts": all_external_checkouts,
        },
    }


def _verify_unittest_id_exists(checkout_root: Path, dotted_test_id: str) -> bool:
    """Statically verify via AST that `pkg.mod.ClassName.test_method` exists on disk."""
    parts = dotted_test_id.split(".")
    if len(parts) < 3:
        return False
    mod_parts, cls_name, method_name = parts[:-2], parts[-2], parts[-1]
    candidates = [
        checkout_root.joinpath(*mod_parts).with_suffix(".py"),
        checkout_root / "backend" / Path(*mod_parts).with_suffix(".py"),
    ]
    mod_file = next((c for c in candidates if c.is_file() and not c.is_symlink()), None)
    if mod_file is None:
        return False
    try:
        tree = ast.parse(mod_file.read_text(encoding="utf-8"), filename=str(mod_file))
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls_name:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == method_name:
                    return True
    return False


def _resolve_checkout_file(root: Path, rel: str) -> Path | None:
    """Resolve a regular non-symlink checkout file, supporting paired `backend/` layout."""
    direct = root / rel
    if direct.is_file() and not direct.is_symlink():
        return direct
    if (root / "backend" / ".github" / "workflows").is_dir():
        paired = root / "backend" / rel
        if paired.is_file() and not paired.is_symlink():
            return paired
    return None


def verify_workflow_targets_on_disk(
    checkout_root: Path,
    parsed_workflow: dict[str, Any],
    *,
    allow_missing_optional_targets: bool = False,
) -> list[dict[str, str]]:
    root = Path(checkout_root)
    missing: list[dict[str, str]] = []
    summary = parsed_workflow["summary"]
    wf_file = parsed_workflow["file"]
    is_paired = (root / "backend" / ".github" / "workflows").is_dir()

    for rel in summary["python_scripts"]:
        if _resolve_checkout_file(root, rel) is None:
            missing.append({"workflow": wf_file, "kind": "python_script", "target": rel})

    for rel in summary["requirement_files"]:
        if _resolve_checkout_file(root, rel) is None:
            missing.append({"workflow": wf_file, "kind": "requirement_file", "target": rel})

    for rel in summary["pytest_targets"]:
        if "*" in rel:
            matches = list(root.glob(rel))
            if not matches and is_paired:
                matches = list((root / "backend").glob(rel))
            if not matches and not allow_missing_optional_targets:
                missing.append({"workflow": wf_file, "kind": "pytest_glob", "target": rel})
        else:
            if _resolve_checkout_file(root, rel) is None and not allow_missing_optional_targets:
                missing.append({"workflow": wf_file, "kind": "pytest_target", "target": rel})

    for suite_name in summary["unittest_suites"]:
        if _resolve_checkout_file(root, f"tests/{suite_name}") is None:
            missing.append({"workflow": wf_file, "kind": "unittest_suite", "target": f"tests/{suite_name}"})

    for test_id in summary["embedded_test_ids"]:
        if not _verify_unittest_id_exists(root, test_id):
            missing.append({"workflow": wf_file, "kind": "embedded_unittest_id", "target": test_id})

    for ext in summary["external_checkouts"]:
        if ext.get("repository") == "NousResearch/hermes-agent" and ext.get("ref") != PINNED_HERMES_COMMIT:
            missing.append(
                {
                    "workflow": wf_file,
                    "kind": "hermes_pin_mismatch",
                    "target": f"{ext.get('repository')}@{ext.get('ref')}",
                }
            )

    # Verify `--prefix <dir>` npm package/lockfiles and Moodle `parse5` CI provisioning
    moodle_npm_ci_found = False
    for npm_cmd in summary["npm_commands"]:
        prefix_match = re.search(r"--prefix\s+([^\s\"';|]+)", npm_cmd)
        if prefix_match:
            prefix_rel = prefix_match.group(1).strip()
            if not prefix_rel.startswith("$"):
                if _resolve_checkout_file(root, f"{prefix_rel}/package.json") is None:
                    missing.append(
                        {
                            "workflow": wf_file,
                            "kind": "npm_prefix_package_missing",
                            "target": f"{prefix_rel}/package.json",
                        }
                    )
                if npm_cmd.startswith("npm ci") and _resolve_checkout_file(root, f"{prefix_rel}/package-lock.json") is None:
                    missing.append(
                        {
                            "workflow": wf_file,
                            "kind": "npm_prefix_lock_missing",
                            "target": f"{prefix_rel}/package-lock.json",
                        }
                    )
                if npm_cmd.startswith("npm ci") and prefix_rel == "attendance/moodle":
                    moodle_npm_ci_found = True

    if wf_file == "convergence-tests.yml":
        if not moodle_npm_ci_found:
            missing.append(
                {
                    "workflow": wf_file,
                    "kind": "moodle_npm_ci_missing",
                    "target": "npm ci --prefix attendance/moodle",
                }
            )
        moodle_lock = _resolve_checkout_file(root, "attendance/moodle/package-lock.json")
        if moodle_lock is not None:
            try:
                lock_obj = json.loads(moodle_lock.read_text(encoding="utf-8"))
                packages_map = lock_obj.get("packages") if isinstance(lock_obj, dict) else None
                parse5_entry = (
                    packages_map.get(f"node_modules/{REQUIRED_CONVERGENCE_MOODLE_PACKAGE}")
                    if isinstance(packages_map, dict)
                    else None
                )
                if not isinstance(parse5_entry, dict) or not parse5_entry.get("version"):
                    missing.append(
                        {
                            "workflow": wf_file,
                            "kind": "moodle_parse5_lock_missing",
                            "target": f"attendance/moodle/package-lock.json:node_modules/{REQUIRED_CONVERGENCE_MOODLE_PACKAGE}",
                        }
                    )
            except (OSError, ValueError):
                missing.append(
                    {
                        "workflow": wf_file,
                        "kind": "moodle_parse5_lock_invalid",
                        "target": "attendance/moodle/package-lock.json",
                    }
                )

    return missing


def _is_canonical_source_checkout(checkout_root: Path) -> bool:
    root = Path(checkout_root)
    if (root / "backend" / ".github" / "workflows").is_dir():
        return False
    if (root / "core" / "assisthub_core").is_dir() and not (root / "backend").exists():
        return True
    lock_path = root / "sources.lock.json"
    if lock_path.is_file() and not lock_path.is_symlink():
        try:
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("canonical"), dict):
                return data["canonical"].get("layout") == "canonical"
        except (OSError, ValueError):
            pass
    return False


def audit_canonical_symlink_hygiene(source_root: Path) -> dict[str, Any]:
    """Verify canonical checkouts do not retain temporary `frontend/.local/backend`
    or any unexpected symlinks inside `frontend/.local`.
    """
    src = Path(source_root).resolve()
    violations: list[str] = []
    if _is_canonical_source_checkout(src):
        fe_local = src / "frontend" / ".local"
        if fe_local.is_symlink():
            violations.append("frontend/.local")
        elif fe_local.is_dir():
            backend_link = fe_local / "backend"
            if backend_link.exists() or backend_link.is_symlink():
                violations.append("frontend/.local/backend")
            for entry in sorted(fe_local.iterdir()):
                rel = entry.relative_to(src).as_posix()
                if entry.is_symlink() and rel not in violations:
                    violations.append(rel)
    return {
        "ok": len(violations) == 0,
        "is_canonical": _is_canonical_source_checkout(src),
        "violations": violations,
    }


@contextmanager
def temporary_frontend_backend_link(checkout_root: Path):
    """Scoped temporary `frontend/.local/backend` symlink helper for disposable trees.
    Fails closed if `frontend/.local` or `frontend/.local/backend` already exists as a
    user file or unexpected link, and strictly cleans up on exit even on exceptions.
    """
    root = Path(checkout_root).resolve()
    fe_dir = root / "frontend"
    if not fe_dir.is_dir() or fe_dir.is_symlink():
        raise ValueError(f"frontend_directory_missing_or_symlink:{fe_dir}")
    local_dir = fe_dir / ".local"
    if local_dir.is_symlink() or (local_dir.exists() and not local_dir.is_dir()):
        raise ValueError(f"preserving_existing_path:{local_dir}")
    link_path = local_dir / "backend"
    if link_path.exists() or link_path.is_symlink():
        raise ValueError(f"preserving_existing_backend_link:{link_path}")

    created_local_dir = not local_dir.exists()
    if created_local_dir:
        local_dir.mkdir(mode=0o700)
    target = (root / "backend") if (root / "backend").is_dir() else root
    link_path.symlink_to(target, target_is_directory=True)
    try:
        yield link_path
    finally:
        if link_path.is_symlink() or link_path.exists():
            link_path.unlink(missing_ok=True)
        if created_local_dir and local_dir.is_dir() and not local_dir.is_symlink():
            try:
                if not any(local_dir.iterdir()):
                    local_dir.rmdir()
            except OSError:
                pass


def _resolve_internal_module_in_checkout(backend_base: Path, mod_name: str) -> str | None:
    parts = mod_name.split(".")
    for prefix_dir in (backend_base, backend_base / "core"):
        cand_pkg = prefix_dir.joinpath(*parts, "__init__.py")
        if cand_pkg.is_file() and not cand_pkg.is_symlink():
            return cand_pkg.relative_to(backend_base).as_posix()
        cand_mod = prefix_dir.joinpath(*parts[:-1], f"{parts[-1]}.py") if parts else None
        if cand_mod is not None and cand_mod.is_file() and not cand_mod.is_symlink():
            return cand_mod.relative_to(backend_base).as_posix()
    return None


def _eval_payload_tuple_expr(node: ast.AST, env: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    """Evaluate static string-tuple expressions in deploy/mimi_cli/payload.py without executing relative imports."""
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        items: list[str] = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                items.append(elt.value)
            elif isinstance(elt, ast.Starred):
                items.extend(_eval_payload_tuple_expr(elt.value, env))
        return tuple(items)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _eval_payload_tuple_expr(node.left, env) + _eval_payload_tuple_expr(node.right, env)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tuple", "list") and len(node.args) == 1:
        return _eval_payload_tuple_expr(node.args[0], env)
    return ()


def _read_payload_tuples(payload_file: Path) -> dict[str, tuple[str, ...]]:
    """Parse top-level tuple/list assignments from deploy/mimi_cli/payload.py via AST."""
    tree = ast.parse(payload_file.read_text(encoding="utf-8"), filename=str(payload_file))
    env: dict[str, tuple[str, ...]] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            val = _eval_payload_tuple_expr(stmt.value, env)
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name):
                    env[tgt.id] = val
    return env


def audit_payload_closure(
    source_root: Path,
    *,
    host_platform: str | None = None,
) -> dict[str, Any]:
    """Verify `deploy/mimi_cli/payload.py` covers `mimi_media_evidence`,
    `adapters/search_evidence/*`, `engineering/parallel_control/runners.py`,
    all `ProductRuntime` plugin directories, and top-level internal Python imports.
    """
    src = Path(source_root).resolve()
    plat = host_platform or detect_host_platform()
    sha = resolve_git_sha(src)
    backend_base = (src / "backend") if (src / "backend" / "deploy" / "mimi_cli" / "payload.py").is_file() else src
    payload_file = backend_base / "deploy" / "mimi_cli" / "payload.py"
    if not payload_file.is_file() or payload_file.is_symlink():
        receipt = make_receipt(
            status="FAIL",
            stage="payload_closure_audit",
            command=f"v17m_ci_audit.py payload-closure --source-root {src}",
            exit_code=1,
            sha=sha,
            platform_id=plat,
            blocker_class="PAYLOAD_FILE_MISSING",
            suspected_class="PRODUCT_DEFECT",
            expected="Readable deploy/mimi_cli/payload.py",
            actual=f"Missing or symlink: {payload_file}",
        )
        return {"ok": False, "receipt": receipt}

    payload_vars = _read_payload_tuples(payload_file)
    shipped_set: set[str] = set(payload_vars.get("DISTRIBUTION_FILES", ()))
    shipped_set.update(f"deploy/mimi_cli/{name}" for name in payload_vars.get("CLI_FILES", ()))
    shipped_set.update(f"deploy/hermes/plugins/mimi_memory/{name}" for name in payload_vars.get("PLUGIN_FILES", ()))

    missing_required_paths: list[str] = []
    for req_rel in REQUIRED_PAYLOAD_CLOSURE_TARGETS:
        disk_file = backend_base / req_rel
        if disk_file.is_file() and not disk_file.is_symlink() and req_rel not in shipped_set:
            missing_required_paths.append(req_rel)

    missing_product_runtime_plugins: list[dict[str, Any]] = []
    pr_file = backend_base / "deploy" / "mimi_cli" / "mimi_product_runtime.py"
    referenced_plugins: list[str] = []
    if pr_file.is_file() and not pr_file.is_symlink():
        pr_text = pr_file.read_text(encoding="utf-8")
        pr_match = re.search(r"for\s+plugin\s+in\s*\(([^)]+)\)\s*:", pr_text)
        if pr_match:
            referenced_plugins = re.findall(r"""['"]([^'"]+)['"]""", pr_match.group(1))
        for plugin_name in referenced_plugins:
            plugin_dir = backend_base / "deploy" / "hermes" / "plugins" / plugin_name
            if not plugin_dir.is_dir():
                continue
            plugin_files = sorted(
                p.relative_to(backend_base).as_posix()
                for p in plugin_dir.rglob("*")
                if (
                    p.is_file()
                    and not p.is_symlink()
                    and "__pycache__" not in p.parts
                    and "tests" not in p.parts
                    and p.name != "C0_WIRING_NOTE.md"
                    and p.name != "live_prototype.py"
                )
            )
            omitted_files = [pf for pf in plugin_files if pf not in shipped_set]
            if omitted_files:
                missing_product_runtime_plugins.append(
                    {"plugin": plugin_name, "missing_files": omitted_files}
                )

    internal_prefixes = ("assisthub_core", "adapters", "deploy", "engineering")
    missing_top_level_imports: list[dict[str, Any]] = []
    missing_lazy_imports: list[dict[str, Any]] = []

    scan_py_paths = set(shipped_set)
    for item in missing_product_runtime_plugins:
        for mf in item["missing_files"]:
            scan_py_paths.add(mf)

    for rel in sorted(scan_py_paths):
        if not rel.endswith(".py"):
            continue
        py_file = backend_base / rel
        if not py_file.is_file() or py_file.is_symlink():
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
        except (OSError, SyntaxError):
            continue

        pkg_parts = list(PurePosixPath(rel).with_suffix("").parts)
        base_pkg = pkg_parts[:-1]
        if len(base_pkg) >= 2 and base_pkg[0] == "core" and base_pkg[1] == "assisthub_core":
            base_pkg = base_pkg[1:]

        def _extract_import_names(stmt: ast.AST) -> list[tuple[int, str]]:
            found: list[tuple[int, str]] = []
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    found.append((stmt.lineno, alias.name))
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.level and stmt.level > 0:
                    up = stmt.level - 1
                    anchor = base_pkg[: len(base_pkg) - up] if up <= len(base_pkg) else []
                    if stmt.module:
                        full = ".".join(anchor + [stmt.module])
                        found.append((stmt.lineno, full))
                        for alias in stmt.names:
                            if alias.name != "*":
                                found.append((stmt.lineno, f"{full}.{alias.name}"))
                    else:
                        for alias in stmt.names:
                            if alias.name != "*":
                                found.append((stmt.lineno, ".".join(anchor + [alias.name])))
                elif stmt.module:
                    found.append((stmt.lineno, stmt.module))
            return found

        top_stmt_ids = {id(stmt) for stmt in tree.body}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            is_top_level = id(node) in top_stmt_ids
            for lineno, mod_name in _extract_import_names(node):
                if mod_name.split(".")[0] not in internal_prefixes:
                    continue
                resolved_rel = _resolve_internal_module_in_checkout(backend_base, mod_name)
                if resolved_rel is not None and resolved_rel not in shipped_set:
                    rec = {
                        "importer": rel,
                        "line": lineno,
                        "imported_module": mod_name,
                        "resolved_path": resolved_rel,
                    }
                    if is_top_level:
                        missing_top_level_imports.append(rec)
                    else:
                        missing_lazy_imports.append(rec)

    ok = not (missing_required_paths or missing_product_runtime_plugins or missing_top_level_imports)
    receipt = make_receipt(
        status="PASS" if ok else "FAIL",
        stage="payload_closure_audit",
        command=f"v17m_ci_audit.py payload-closure --source-root {src}",
        exit_code=0 if ok else 1,
        sha=sha,
        platform_id=plat,
        blocker_class=None if ok else "PAYLOAD_CLOSURE_INCOMPLETE",
        suspected_class=None if ok else "PRODUCT_DEFECT",
        expected="payload.py includes mimi_media_evidence, adapters/search_evidence, engineering/parallel_control/runners.py, and all top-level internal imports",
        actual=(
            f"Verified {len(shipped_set)} payload paths with complete ProductRuntime plugin and top-level import closure"
            if ok
            else (
                f"Missing required={len(missing_required_paths)}, "
                f"missing_plugins={len(missing_product_runtime_plugins)}, "
                f"missing_top_level_imports={len(missing_top_level_imports)}"
            )
        ),
        details={
            "shipped_paths_count": len(shipped_set),
            "referenced_product_runtime_plugins": referenced_plugins,
            "missing_required_paths": missing_required_paths,
            "missing_product_runtime_plugins": missing_product_runtime_plugins,
            "missing_top_level_imports": missing_top_level_imports,
            "missing_lazy_imports": missing_lazy_imports,
        },
    )
    return {
        "ok": ok,
        "shipped_paths_count": len(shipped_set),
        "missing_required_paths": missing_required_paths,
        "missing_product_runtime_plugins": missing_product_runtime_plugins,
        "missing_top_level_imports": missing_top_level_imports,
        "missing_lazy_imports": missing_lazy_imports,
        "receipt": receipt,
    }


def audit_workflows(
    source_root: Path,
    *,
    paired_root: Path | None = None,
    host_platform: str | None = None,
    verify_paired_pytest_files: bool = True,
    check_payload_closure: bool = False,
) -> dict[str, Any]:
    src = Path(source_root).resolve()
    plat = host_platform or detect_host_platform()
    src_sha = resolve_git_sha(src)

    source_workflows: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    job_receipts: list[dict[str, Any]] = []

    symlink_hygiene = audit_canonical_symlink_hygiene(src)
    if not symlink_hygiene["ok"]:
        for v_path in symlink_hygiene["violations"]:
            errors.append(
                {
                    "workflow": "canonical-worktree",
                    "kind": "canonical_symlink_leak",
                    "target": v_path,
                }
            )

    for wf_name in SOURCE_WORKFLOW_NAMES:
        wf_path = src / ".github" / "workflows" / wf_name
        if not wf_path.is_file() and (src / "backend" / ".github" / "workflows" / wf_name).is_file():
            wf_path = src / "backend" / ".github" / "workflows" / wf_name
        try:
            parsed = parse_workflow_file(wf_path, host_platform=plat)
            missing_targets = verify_workflow_targets_on_disk(src, parsed)
            parsed["missing_targets"] = missing_targets
            source_workflows[wf_name] = parsed
            if missing_targets:
                errors.extend(missing_targets)
            for job_id, job_info in parsed["jobs"].items():
                app = job_info["applicability"]
                if missing_targets:
                    j_status = "FAIL"
                    j_exit: int | None = 1
                    j_blocker: str | None = "WORKFLOW_TARGET_MISSING"
                    j_class: str | None = "PRODUCT_DEFECT"
                elif not app["applicable_on_host"]:
                    j_status = "NOT_RUN"
                    j_exit = None
                    j_blocker = app["blocker_class"]
                    j_class = "ENVIRONMENT"
                else:
                    j_status = "PASS"
                    j_exit = 0
                    j_blocker = None
                    j_class = None
                job_receipts.append(
                    make_receipt(
                        status=j_status,
                        stage=f"workflow_audit:{wf_name}:{job_id}",
                        command=f"audit-workflow {wf_name}#{job_id}",
                        exit_code=j_exit,
                        sha=src_sha,
                        platform_id=plat,
                        blocker_class=j_blocker,
                        suspected_class=j_class,
                        expected=f"Valid workflow steps and existing repo targets for {wf_name}:{job_id}",
                        actual=app["reason"] if not missing_targets else f"Missing targets: {missing_targets}",
                    )
                )
        except Exception as exc:
            errors.append({"workflow": wf_name, "kind": "parse_error", "target": str(exc)})
            job_receipts.append(
                make_receipt(
                    status="FAIL",
                    stage=f"workflow_audit:{wf_name}",
                    command=f"audit-workflow {wf_name}",
                    exit_code=1,
                    sha=src_sha,
                    platform_id=plat,
                    blocker_class="WORKFLOW_PARSE_ERROR",
                    suspected_class="PRODUCT_DEFECT",
                    expected=f"Parseable workflow {wf_name}",
                    actual=str(exc),
                )
            )

    paired_workflows: dict[str, Any] = {}
    if paired_root is not None:
        pr = Path(paired_root).resolve()
        pr_sha = resolve_git_sha(pr)
        for wf_name in PAIRED_WORKFLOW_NAMES:
            wf_path = pr / ".github" / "workflows" / wf_name
            try:
                parsed = parse_workflow_file(wf_path, host_platform=plat)
                missing_targets = verify_workflow_targets_on_disk(
                    pr,
                    parsed,
                    allow_missing_optional_targets=not verify_paired_pytest_files,
                )
                parsed["missing_targets"] = missing_targets
                paired_workflows[wf_name] = parsed
                if missing_targets:
                    errors.extend(missing_targets)
                for job_id, job_info in parsed["jobs"].items():
                    app = job_info["applicability"]
                    if missing_targets:
                        j_status = "FAIL"
                        j_exit = 1
                        j_blocker = "WORKFLOW_TARGET_MISSING"
                        j_class = "PRODUCT_DEFECT"
                    elif not app["applicable_on_host"]:
                        j_status = "NOT_RUN"
                        j_exit = None
                        j_blocker = app["blocker_class"]
                        j_class = "ENVIRONMENT"
                    else:
                        j_status = "PASS"
                        j_exit = 0
                        j_blocker = None
                        j_class = None
                    job_receipts.append(
                        make_receipt(
                            status=j_status,
                            stage=f"paired_workflow_audit:{wf_name}:{job_id}",
                            command=f"audit-paired-workflow {wf_name}#{job_id}",
                            exit_code=j_exit,
                            sha=pr_sha,
                            platform_id=plat,
                            blocker_class=j_blocker,
                            suspected_class=j_class,
                            expected=f"Valid paired workflow {wf_name}:{job_id}",
                            actual=app["reason"] if not missing_targets else f"Missing targets: {missing_targets}",
                        )
                    )
            except Exception as exc:
                errors.append({"workflow": wf_name, "kind": "paired_parse_error", "target": str(exc)})
                job_receipts.append(
                    make_receipt(
                        status="FAIL",
                        stage=f"paired_workflow_audit:{wf_name}",
                        command=f"audit-paired-workflow {wf_name}",
                        exit_code=1,
                        sha=pr_sha,
                        platform_id=plat,
                        blocker_class="WORKFLOW_PARSE_ERROR",
                        suspected_class="PRODUCT_DEFECT",
                        expected=f"Parseable paired workflow {wf_name}",
                        actual=str(exc),
                    )
                )

    payload_closure: dict[str, Any] | None = None
    if check_payload_closure:
        payload_closure = audit_payload_closure(src, host_platform=plat)
        if not payload_closure["ok"]:
            errors.append(
                {
                    "workflow": "public-extract.yml",
                    "kind": "payload_closure_incomplete",
                    "target": ",".join(payload_closure["missing_required_paths"]) or "top_level_imports",
                }
            )

    overall_ok = len(errors) == 0
    if overall_ok:
        wf_blocker: str | None = None
    elif any("parse_error" in e["kind"] for e in errors):
        wf_blocker = "WORKFLOW_PARSE_ERROR"
    elif all(e["kind"] == "canonical_symlink_leak" for e in errors):
        wf_blocker = "CANONICAL_TEMP_SYMLINK_LEAK"
    elif all(e["kind"] == "payload_closure_incomplete" for e in errors):
        wf_blocker = "PAYLOAD_CLOSURE_INCOMPLETE"
    else:
        wf_blocker = "WORKFLOW_TARGET_MISSING"
    receipt = make_receipt(
        status="PASS" if overall_ok else "FAIL",
        stage="workflow_audit",
        command=f"v17m_ci_audit.py workflows --source-root {src}",
        exit_code=0 if overall_ok else 1,
        sha=src_sha,
        platform_id=plat,
        blocker_class=wf_blocker,
        suspected_class=None if overall_ok else "PRODUCT_DEFECT",
        expected="All audited workflow files parse cleanly and reference existing repository scripts/suites",
        actual="All workflow definitions and referenced targets verified" if overall_ok else f"{len(errors)} workflow error(s) detected",
        details={"errors": errors, "symlink_hygiene": symlink_hygiene},
    )
    out_report: dict[str, Any] = {
        "ok": overall_ok,
        "source_sha": src_sha,
        "platform": plat,
        "source_workflows": source_workflows,
        "paired_workflows": paired_workflows,
        "symlink_hygiene": symlink_hygiene,
        "errors": errors,
        "job_receipts": job_receipts,
        "receipt": receipt,
    }
    if payload_closure is not None:
        out_report["payload_closure"] = payload_closure
    return out_report


# ---------------------------------------------------------------------------
# 2. 2026-11-25 Remote CI Failure Classifier (Evidence-Bound, Never Guesses)
# ---------------------------------------------------------------------------


def classify_ci_job_observation(
    job: dict[str, Any],
    annotations: list[dict[str, Any]] | None = None,
    log_text: str | None = None,
    *,
    sha: str = "UNKNOWN",
    platform_id: str | None = None,
) -> dict[str, Any]:
    """Classify a GitHub Actions job result without guessing from empty `steps` alone."""
    plat = platform_id or detect_host_platform()
    job_name = str(job.get("name") or job.get("id") or "unknown-job")
    conclusion = str(job.get("conclusion") or "").lower()
    steps = job.get("steps") if isinstance(job.get("steps"), list) else []
    ann_list = annotations or []
    ann_messages = [str(a.get("message") or "") for a in ann_list if isinstance(a, dict)]
    joined_ann = "\n".join(ann_messages)
    raw_log = log_text or ""

    if conclusion == "success":
        return make_receipt(
            status="PASS",
            stage=f"remote_ci:{job_name}",
            command=f"gh-job-inspect {job.get('id', job_name)}",
            exit_code=0,
            sha=sha,
            platform_id=plat,
            expected="Remote CI job succeeded",
            actual="conclusion=success",
        )

    # Explicit GitHub billing / spending limit annotation check (observed on 2026-11-25 runs)
    if (
        "recent account payments have failed" in joined_ann
        or "spending limit needs to be increased" in joined_ann
    ):
        return make_receipt(
            status="UNVERIFIED",
            stage=f"remote_ci:{job_name}",
            command=f"gh-job-inspect {job.get('id', job_name)}",
            exit_code=None,
            sha=sha,
            platform_id=plat,
            blocker_class="GITHUB_BILLING_OR_SPENDING_LIMIT",
            suspected_class="ENVIRONMENT",
            expected="Hosted runner job starts and executes workflow steps",
            actual="Job never started on hosted runner; check-run annotation confirmed GitHub billing/spending-limit block (HTTP 404 BlobNotFound for logs).",
            details={
                "runner_name": job.get("runner_name", ""),
                "steps_count": len(steps),
                "annotations": ann_messages,
            },
        )

    if "No space left on device" in raw_log or "ENOSPC" in raw_log or "No space left on device" in joined_ann:
        return make_receipt(
            status="UNVERIFIED",
            stage=f"remote_ci:{job_name}",
            command=f"gh-job-inspect {job.get('id', job_name)}",
            exit_code=1,
            sha=sha,
            platform_id=plat,
            blocker_class="RUNNER_ENOSPC",
            suspected_class="ENVIRONMENT",
            expected="Sufficient runner disk space",
            actual="Runner reported ENOSPC (No space left on device)",
        )

    # CRITICAL RULE (ACCEPTANCE.md): Never infer root cause from empty `steps` alone!
    if not steps and not ann_messages and (not raw_log or "BlobNotFound" in raw_log):
        return make_receipt(
            status="UNVERIFIED",
            stage=f"remote_ci:{job_name}",
            command=f"gh-job-inspect {job.get('id', job_name)}",
            exit_code=None,
            sha=sha,
            platform_id=plat,
            blocker_class="INSUFFICIENT_EVIDENCE_EMPTY_STEPS",
            suspected_class=None,
            expected="Job log or check-run annotation establishing failure cause",
            actual="Job steps list is empty and neither logs nor annotations are available; root cause remains UNKNOWN.",
        )

    failed_steps = [s.get("name") for s in steps if isinstance(s, dict) and s.get("conclusion") == "failure"]
    return make_receipt(
        status="FAIL",
        stage=f"remote_ci:{job_name}",
        command=f"gh-job-inspect {job.get('id', job_name)}",
        exit_code=1,
        sha=sha,
        platform_id=plat,
        blocker_class="WORKFLOW_STEP_FAILED",
        suspected_class="PRODUCT_DEFECT" if failed_steps else "ENVIRONMENT",
        expected="All job steps exit 0",
        actual=f"Failed steps: {failed_steps}; annotations: {ann_messages[:3]}",
    )


# ---------------------------------------------------------------------------
# 3. Paired `Mimi-Superagent` Checkout Verifier & Sync Delta Generator
# ---------------------------------------------------------------------------


def map_canonical_to_paired_path(canonical_rel: str) -> str | None:
    """Map a canonical repository relative POSIX path to its paired release relative path,
    or return None if the path is excluded from the paired release repository.
    """
    norm = PurePosixPath(canonical_rel).as_posix()
    if norm in EXPECTED_EXCLUDED_SOURCE_PATHS:
        return None
    if any(norm.startswith(prefix) for prefix in CANONICAL_PRIVATE_PREFIXES):
        return None
    parts = PurePosixPath(norm).parts
    if any(part in EPHEMERAL_DIR_NAMES for part in parts):
        return None
    if norm in ROOT_PRESERVED_FILES:
        return norm
    if any(norm.startswith(prefix) for prefix in ROOT_PRESERVED_PREFIXES):
        return norm
    if norm in ("sources.lock.json", ".gitignore", "AGENTS.md", "README.md"):
        return norm
    if any(norm.startswith(prefix) for prefix in BACKEND_MAPPED_PREFIXES):
        return f"backend/{norm}"
    if norm.startswith("docs/"):
        return f"backend/{norm}"
    return None


def is_known_independent_release_path(paired_rel: str) -> bool:
    norm = PurePosixPath(paired_rel).as_posix()
    if norm in KNOWN_INDEPENDENT_RELEASE_EXACT or norm in ALLOWED_RELEASE_ENTRY_OVERLAYS:
        return True
    if norm in EXPECTED_DOCUMENTATION_OVERLAYS:
        return True
    return any(norm.startswith(prefix) for prefix in KNOWN_INDEPENDENT_RELEASE_PREFIXES)


def _is_checkout_worktree_gitfile(root: Path) -> bool:
    """Recognize only a linked worktree's own, reciprocal administration marker.

    A copied gitfile (even one pointing at a real repository) is source content.
    Do not trust Git discovery alone: it accepts such copied markers too.
    """
    try:
        root = root.resolve()
        marker = root / ".git"
        if marker.is_symlink() or not marker.is_file():
            return False
        match = re.fullmatch(r"gitdir: ([^\r\n]+)\n?", marker.read_text(encoding="utf-8"))
        if match is None:
            return False
        raw_gitdir = root / match[1]
        if _has_symlink_component(raw_gitdir):
            return False
        gitdir = raw_gitdir.resolve(strict=True)
        backlink = gitdir / "gitdir"
        common = gitdir / "commondir"
        if any(p.is_symlink() or not p.is_file() for p in (backlink, common)):
            return False
        if (gitdir / backlink.read_text(encoding="utf-8").strip()).resolve() != marker:
            return False
        raw_common = gitdir / common.read_text(encoding="utf-8").strip()
        if _has_symlink_component(raw_common):
            return False
        common_dir = raw_common.resolve(strict=True)
        if not common_dir.is_dir() or common_dir == gitdir:
            return False
        # Ignore inherited Git routing overrides; probe only this checkout, read-only.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")
        probe = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root),
             "rev-parse", "--path-format=absolute", "--show-toplevel",
             "--absolute-git-dir", "--git-common-dir"],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=10, check=False,
        )
        return probe.returncode == 0 and probe.stdout.splitlines() == [
            str(root), str(gitdir), str(common_dir),
        ]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return False


def _walk_tree_entries(
    root: Path,
    *,
    allow_frontend_backend_link: bool = False,
    skip_private_prefixes: bool = False,
    paired_layout: bool = False,
) -> tuple[dict[str, Path], list[str], dict[str, str]]:
    """Walk `root` without following symlinks; return (rel_posix -> Path, symlink_violations, allowed_vps_symlinks)."""
    files: dict[str, Path] = {}
    symlink_errors: list[str] = []
    allowed_symlinks: dict[str, str] = {}
    own_worktree_gitfile = _is_checkout_worktree_gitfile(root)
    for cur_dir, dirs, filenames in os.walk(root, topdown=True, followlinks=False):
        cur_path = Path(cur_dir)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            d_path = cur_path / d
            rel_d = d_path.relative_to(root).as_posix()
            if d == ".git" and d_path.is_symlink():
                symlink_errors.append(rel_d)
                continue
            if d in (".git", "__pycache__", "node_modules", ".pytest_cache", ".venv", "venv", ".build"):
                continue
            if skip_private_prefixes and any(f"{rel_d}/".startswith(priv) for priv in CANONICAL_PRIVATE_PREFIXES):
                continue
            if d == ".local" and rel_d == "frontend/.local":
                if allow_frontend_backend_link:
                    kept_dirs.append(d)
                else:
                    if d_path.is_symlink():
                        symlink_errors.append(rel_d)
                    elif d_path.is_dir():
                        stale_link = d_path / "backend"
                        if stale_link.exists() or stale_link.is_symlink():
                            symlink_errors.append("frontend/.local/backend")
                continue
            if d in EPHEMERAL_DIR_NAMES:
                continue
            if d_path.is_symlink():
                if allow_frontend_backend_link and rel_d == "frontend/.local/backend":
                    target = (d_path.parent / os.readlink(d_path)).resolve()
                    if target == (root / "backend").resolve():
                        continue
                canon_rel = (
                    rel_d[len("backend/") :]
                    if paired_layout and rel_d.startswith("backend/")
                    else (None if paired_layout else rel_d)
                )
                if canon_rel in ALLOWED_VPS_SNAPSHOT_SYMLINKS:
                    allowed_symlinks[canon_rel] = os.readlink(d_path)
                    continue
                symlink_errors.append(rel_d)
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(filenames):
            if fname == ".DS_Store":
                continue
            f_path = cur_path / fname
            rel_f = f_path.relative_to(root).as_posix()
            if rel_f == ".git" and own_worktree_gitfile:
                continue
            if f_path.is_symlink():
                if allow_frontend_backend_link and rel_f == "frontend/.local/backend":
                    target = (f_path.parent / os.readlink(f_path)).resolve()
                    if target == (root / "backend").resolve():
                        continue
                canon_rel = (
                    rel_f[len("backend/") :]
                    if paired_layout and rel_f.startswith("backend/")
                    else (None if paired_layout else rel_f)
                )
                if canon_rel in ALLOWED_VPS_SNAPSHOT_SYMLINKS:
                    allowed_symlinks[canon_rel] = os.readlink(f_path)
                    continue
                symlink_errors.append(rel_f)
                continue
            if f_path.is_file() and stat.S_ISREG(f_path.stat().st_mode):
                files[rel_f] = f_path
    return files, symlink_errors, allowed_symlinks


def _walk_regular_files(
    root: Path,
    *,
    allow_frontend_backend_link: bool = False,
) -> tuple[dict[str, Path], list[str]]:
    """Walk `root` without following symlinks; return (rel_posix -> Path, symlink_violations)."""
    files, symlink_errors, _ = _walk_tree_entries(
        root,
        allow_frontend_backend_link=allow_frontend_backend_link,
    )
    return files, symlink_errors


def verify_paired_checkout(
    source_root: Path,
    paired_root: Path,
    *,
    expected_source_sha: str | None = None,
    verify_paired_pytest_files: bool = False,
    host_platform: str | None = None,
) -> dict[str, Any]:
    """Verify a paired `Mimi-Superagent` checkout against canonical `source_root`:
    - `sources.lock.json` schema, 40-hex pins, `layout="paired"`, `visibility="private"`, `path_mapping`
    - Exact 12 `excluded_source_paths` in lock AND absent from paired tree (both `<p>` and `backend/<p>`)
    - Exact 6 `documentation_overlays` in lock AND present as non-empty regular files in paired tree
    - Paired `.github/workflows/{context-governance,execution-gateway,paired-source}.yml` present & valid
    - Bidirectional SHA-256 + executable-mode parity for all mapped product/CI/test files
    """
    plat = host_platform or detect_host_platform()
    src = Path(source_root).resolve()
    paired = Path(paired_root).resolve()
    src_sha = resolve_git_sha(src)

    lock_errors: list[str] = []
    leaked_excluded_paths: list[str] = []
    leaked_private_paths: list[str] = []
    overlay_errors: list[str] = []
    workflow_errors: list[dict[str, Any]] = []
    sha256_mismatches: list[dict[str, str]] = []
    mode_mismatches: list[dict[str, str]] = []
    missing_paired_files: list[str] = []
    unexpected_paired_files: list[str] = []
    symlink_violations: list[str] = []

    lock_path = paired / "sources.lock.json"
    lock_data: dict[str, Any] = {}
    locked_source_commit = "UNKNOWN"
    if not paired.is_dir() or paired.is_symlink():
        lock_errors.append("paired_root_missing_or_symlink")
    elif lock_path.is_symlink() or not lock_path.is_file():
        lock_errors.append("sources_lock_missing_or_symlink")
    else:
        try:
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            lock_errors.append(f"sources_lock_invalid_json:{type(exc).__name__}")

    if isinstance(lock_data, dict) and lock_data:
        if lock_data.get("format_version") != 1:
            lock_errors.append("sources_lock_format_version_invalid")
        sources_obj = lock_data.get("sources")
        if not isinstance(sources_obj, dict):
            lock_errors.append("sources_lock_sources_missing")
        else:
            for side in ("backend", "frontend"):
                s_item = sources_obj.get(side)
                if not isinstance(s_item, dict):
                    lock_errors.append(f"sources_lock_{side}_missing")
                    continue
                if not isinstance(s_item.get("repo"), str) or not s_item["repo"]:
                    lock_errors.append(f"sources_lock_{side}_repo_invalid")
                for k in ("ref", "tree"):
                    if not isinstance(s_item.get(k), str) or not re.fullmatch(r"[0-9a-f]{40}", s_item[k]):
                        lock_errors.append(f"sources_lock_{side}_{k}_invalid")

        rm = lock_data.get("release_mapping")
        if not isinstance(rm, dict):
            lock_errors.append("release_mapping_missing")
        else:
            if rm.get("layout") != "paired":
                lock_errors.append(f"release_mapping_layout_invalid:{rm.get('layout')}")
            if rm.get("visibility") != "private":
                lock_errors.append(f"release_mapping_visibility_invalid:{rm.get('visibility')}")
            if rm.get("path_mapping") != EXPECTED_PAIRED_PATH_MAPPING:
                lock_errors.append("release_mapping_path_mapping_mismatch")
            sc = rm.get("source_commit")
            if not isinstance(sc, str) or not re.fullmatch(r"[0-9a-f]{40}", sc):
                lock_errors.append("release_mapping_source_commit_invalid")
            else:
                locked_source_commit = sc
                if expected_source_sha is not None and sc != expected_source_sha:
                    lock_errors.append(f"source_commit_mismatch:expected={expected_source_sha},actual={sc}")

            excl = rm.get("excluded_source_paths")
            if not isinstance(excl, list):
                lock_errors.append("excluded_source_paths_not_list")
            else:
                if len(excl) != 12:
                    lock_errors.append(f"excluded_source_paths_count_invalid:{len(excl)}")
                if len(set(excl)) != len(excl):
                    lock_errors.append("excluded_source_paths_duplicate")
                if set(excl) != set(EXPECTED_EXCLUDED_SOURCE_PATHS):
                    lock_errors.append("excluded_source_paths_set_mismatch")

            overlays = rm.get("documentation_overlays")
            if not isinstance(overlays, list):
                lock_errors.append("documentation_overlays_not_list")
            else:
                if len(overlays) != 6:
                    lock_errors.append(f"documentation_overlays_count_invalid:{len(overlays)}")
                if len(set(overlays)) != len(overlays):
                    lock_errors.append("documentation_overlays_duplicate")
                if set(overlays) != set(EXPECTED_DOCUMENTATION_OVERLAYS):
                    lock_errors.append("documentation_overlays_set_mismatch")

    if paired.is_dir() and not paired.is_symlink():
        # Check 12 excluded paths never appear in paired root or paired/backend
        for excl_rel in EXPECTED_EXCLUDED_SOURCE_PATHS:
            for candidate_rel in (excl_rel, f"backend/{excl_rel}"):
                cand_path = paired / candidate_rel
                if cand_path.exists() or cand_path.is_symlink():
                    leaked_excluded_paths.append(candidate_rel)

        # Check 6 documentation overlays exist as non-empty regular non-symlink files
        for ov_rel in EXPECTED_DOCUMENTATION_OVERLAYS:
            ov_path = paired / ov_rel
            if ov_path.is_symlink():
                overlay_errors.append(f"overlay_is_symlink:{ov_rel}")
            elif not ov_path.is_file() or not stat.S_ISREG(ov_path.stat().st_mode):
                overlay_errors.append(f"overlay_missing:{ov_rel}")
            elif ov_path.stat().st_size == 0:
                overlay_errors.append(f"overlay_empty:{ov_rel}")

        # Audit the 3 paired workflows
        for wf_name in PAIRED_WORKFLOW_NAMES:
            wf_path = paired / ".github" / "workflows" / wf_name
            try:
                parsed_wf = parse_workflow_file(wf_path, host_platform=plat)
                missing_wf_targets = verify_workflow_targets_on_disk(
                    paired,
                    parsed_wf,
                    allow_missing_optional_targets=not verify_paired_pytest_files,
                )
                if missing_wf_targets:
                    workflow_errors.extend(missing_wf_targets)
            except Exception as exc:
                workflow_errors.append({"workflow": wf_name, "kind": "paired_workflow_invalid", "target": str(exc)})

        # Walk canonical source and paired tree for bidirectional SHA-256 parity
        src_files, src_symlinks, src_vps_symlinks = _walk_tree_entries(
            src,
            allow_frontend_backend_link=False,
            skip_private_prefixes=True,
            paired_layout=False,
        )
        paired_files, paired_symlinks, paired_vps_symlinks = _walk_tree_entries(
            paired,
            allow_frontend_backend_link=True,
            skip_private_prefixes=False,
            paired_layout=True,
        )
        symlink_violations.extend(f"source:{s}" for s in src_symlinks)
        symlink_violations.extend(f"paired:{s}" for s in paired_symlinks)

        # Check private canonical trees never leaked into paired
        for p_rel in paired_files:
            stripped = p_rel[len("backend/") :] if p_rel.startswith("backend/") else p_rel
            if any(stripped.startswith(priv) for priv in ("incoming/", "projects/", "research/", "materials/", "tools/repository_consolidation/")):
                leaked_private_paths.append(p_rel)

        doc_overlay_set = set(EXPECTED_DOCUMENTATION_OVERLAYS)
        overlay_allow = doc_overlay_set | set(ALLOWED_RELEASE_ENTRY_OVERLAYS)
        expected_paired_to_src: dict[str, str] = {}
        verified_identical_count = 0
        verified_overlay_count = 0
        verified_entry_overlay_count = 0

        for src_rel, src_path in sorted(src_files.items()):
            paired_rel = map_canonical_to_paired_path(src_rel)
            if paired_rel is None:
                continue
            # Unselected non-product docs under canonical `docs/` outside overlays are optional;
            # all code/CI/test/frontend/mac/tools/runtime paths are mandatory.
            is_optional_consolidation_doc = src_rel.startswith("docs/") and paired_rel not in EXPECTED_DOCUMENTATION_OVERLAYS
            expected_paired_to_src[paired_rel] = src_rel

            if paired_rel not in paired_files:
                if not is_optional_consolidation_doc:
                    missing_paired_files.append(paired_rel)
                continue

            if paired_rel in doc_overlay_set:
                verified_overlay_count += 1
                continue
            if paired_rel in overlay_allow:
                verified_entry_overlay_count += 1
                continue

            p_path = paired_files[paired_rel]
            src_digest = _sha256_file(src_path)
            paired_digest = _sha256_file(p_path)
            if src_digest != paired_digest:
                sha256_mismatches.append(
                    {
                        "source_path": src_rel,
                        "paired_path": paired_rel,
                        "source_sha256": src_digest,
                        "paired_sha256": paired_digest,
                    }
                )
                continue

            src_exec = bool(src_path.stat().st_mode & 0o111)
            paired_exec = bool(p_path.stat().st_mode & 0o111)
            if src_exec != paired_exec:
                mode_mismatches.append(
                    {
                        "source_path": src_rel,
                        "paired_path": paired_rel,
                        "source_mode": "100755" if src_exec else "100644",
                        "paired_mode": "100755" if paired_exec else "100644",
                    }
                )
                continue

            verified_identical_count += 1

        for p_rel in sorted(paired_files):
            if p_rel in expected_paired_to_src or p_rel in overlay_allow:
                continue
            if is_known_independent_release_path(p_rel):
                continue
            unexpected_paired_files.append(p_rel)

        for canon_rel, src_target in sorted(src_vps_symlinks.items()):
            paired_rel = f"backend/{canon_rel}"
            if canon_rel not in paired_vps_symlinks:
                missing_paired_files.append(paired_rel)
                continue
            if paired_vps_symlinks[canon_rel] != src_target:
                sha256_mismatches.append(
                    {
                        "source_path": canon_rel,
                        "paired_path": paired_rel,
                        "source_target": src_target,
                        "paired_target": paired_vps_symlinks[canon_rel],
                    }
                )
                continue
            verified_identical_count += 1

        for canon_rel in sorted(paired_vps_symlinks):
            if canon_rel not in src_vps_symlinks:
                unexpected_paired_files.append(f"backend/{canon_rel}")
    else:
        verified_identical_count = 0
        verified_overlay_count = 0

    ok = not (
        lock_errors
        or leaked_excluded_paths
        or leaked_private_paths
        or overlay_errors
        or workflow_errors
        or sha256_mismatches
        or mode_mismatches
        or missing_paired_files
        or unexpected_paired_files
        or symlink_violations
    )

    if ok:
        blocker = None
    elif lock_errors:
        blocker = "PAIRED_LOCK_INVALID"
    elif leaked_excluded_paths or leaked_private_paths:
        blocker = "PAIRED_EXCLUSION_VIOLATION"
    elif overlay_errors:
        blocker = "PAIRED_OVERLAY_INVALID"
    elif workflow_errors:
        blocker = "PAIRED_WORKFLOW_INVALID"
    elif sha256_mismatches or mode_mismatches:
        blocker = "PAIRED_SHA256_MISMATCH"
    elif missing_paired_files:
        blocker = "PAIRED_MAPPED_FILE_MISSING"
    elif unexpected_paired_files:
        blocker = "PAIRED_UNEXPECTED_FILE"
    else:
        blocker = "PAIRED_SYMLINK_VIOLATION"

    effective_sha = src_sha if src_sha != "UNKNOWN" else locked_source_commit
    receipt = make_receipt(
        status="PASS" if ok else "FAIL",
        stage="paired_repo_verify",
        command=f"v17m_ci_audit.py paired-verify --source-root {src} --paired-root {paired}",
        exit_code=0 if ok else 1,
        sha=effective_sha,
        platform_id=plat,
        blocker_class=blocker,
        suspected_class=None if ok else "PRODUCT_DEFECT",
        expected="12 exclusions absent, 6 overlays valid, 3 paired workflows valid, and 100% SHA-256 parity on mapped files",
        actual=(
            f"Verified {verified_identical_count} byte-identical mapped files, 12 exclusions, 6 overlays, and 3 paired workflows"
            if ok
            else f"Pairing verification failed ({blocker})"
        ),
        details={
            "locked_source_commit": locked_source_commit,
            "verified_identical_files": verified_identical_count,
            "verified_overlay_files": verified_overlay_count,
            "lock_errors": lock_errors,
            "leaked_excluded_paths": leaked_excluded_paths,
            "leaked_private_paths": leaked_private_paths,
            "overlay_errors": overlay_errors,
            "workflow_errors": workflow_errors,
            "sha256_mismatches": sha256_mismatches,
            "mode_mismatches": mode_mismatches,
            "missing_paired_files": missing_paired_files,
            "unexpected_paired_files": unexpected_paired_files,
            "symlink_violations": symlink_violations,
        },
    )

    return {
        "ok": ok,
        "source_sha": src_sha,
        "locked_source_commit": locked_source_commit,
        "verified_identical_files": verified_identical_count,
        "verified_overlay_files": verified_overlay_count,
        "lock_errors": lock_errors,
        "leaked_excluded_paths": leaked_excluded_paths,
        "leaked_private_paths": leaked_private_paths,
        "overlay_errors": overlay_errors,
        "workflow_errors": workflow_errors,
        "sha256_mismatches": sha256_mismatches,
        "mode_mismatches": mode_mismatches,
        "missing_paired_files": missing_paired_files,
        "unexpected_paired_files": unexpected_paired_files,
        "symlink_violations": symlink_violations,
        "receipt": receipt,
    }


def compute_pairing_delta(source_root: Path, paired_root: Path) -> dict[str, Any]:
    """Compute exact source-to-paired promotion delta (added, modified, deleted mapped paths)
    preserving the 12 exclusions, 6 documentation overlays, and independent release assets.
    """
    src = Path(source_root).resolve()
    paired = Path(paired_root).resolve()
    src_files, _ = _walk_regular_files(src, allow_frontend_backend_link=False)
    paired_files, _ = _walk_regular_files(paired, allow_frontend_backend_link=True)
    overlay_allow = set(EXPECTED_DOCUMENTATION_OVERLAYS) | set(ALLOWED_RELEASE_ENTRY_OVERLAYS)

    added: list[dict[str, str]] = []
    modified: list[dict[str, str]] = []
    unchanged_count = 0
    mapped_targets: set[str] = set()

    for src_rel, src_path in sorted(src_files.items()):
        paired_rel = map_canonical_to_paired_path(src_rel)
        if paired_rel is None:
            continue
        if src_rel.startswith("docs/") and paired_rel not in paired_files and paired_rel not in EXPECTED_DOCUMENTATION_OVERLAYS:
            continue
        mapped_targets.add(paired_rel)
        if paired_rel in overlay_allow:
            continue
        src_hash = _sha256_file(src_path)
        if paired_rel not in paired_files:
            added.append({"source_path": src_rel, "paired_path": paired_rel, "source_sha256": src_hash})
        else:
            paired_hash = _sha256_file(paired_files[paired_rel])
            if src_hash != paired_hash:
                modified.append(
                    {
                        "source_path": src_rel,
                        "paired_path": paired_rel,
                        "source_sha256": src_hash,
                        "paired_sha256": paired_hash,
                    }
                )
            else:
                unchanged_count += 1

    deleted: list[str] = []
    for p_rel in sorted(paired_files):
        if p_rel in mapped_targets or p_rel in overlay_allow or is_known_independent_release_path(p_rel):
            continue
        deleted.append(p_rel)

    return {
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "unchanged_count": unchanged_count,
    }


# ---------------------------------------------------------------------------
# 4. Honest Platform & External Prerequisite Probe
# ---------------------------------------------------------------------------


def probe_platform_and_prerequisites(
    source_root: Path = REPO_ROOT,
    *,
    environ: dict[str, str] | None = None,
    sys_platform: str | None = None,
    machine: str | None = None,
    which_fn=shutil.which,
    run_fn=subprocess.run,
) -> dict[str, Any]:
    """Perform honest, non-fabricating checks of local host platform vs Linux/Docker (`P19`),
    live OAuth test credentials (`P11`), and paid provider API keys (`P17`).
    Secret values are NEVER read into receipts or output.
    """
    env = dict(os.environ if environ is None else environ)
    plat = detect_host_platform(sys_platform=sys_platform, machine=machine)
    sha = resolve_git_sha(source_root)
    search_path = env.get("PATH", "/usr/bin:/bin")

    receipts: dict[str, dict[str, Any]] = {}

    # 1. Host toolchain check
    required_host_tools = ("python3", "node", "npm")
    optional_mac_tools = ("swiftc", "codesign") if plat.startswith("darwin-") else ()
    missing_tools: list[str] = []
    observed_tools: dict[str, str | None] = {}
    for tool_name in (*required_host_tools, *optional_mac_tools, "bun", "ffmpeg", "ffprobe", "oar"):
        resolved = which_fn(tool_name, path=search_path)
        observed_tools[tool_name] = resolved
        if tool_name in (*required_host_tools, *optional_mac_tools) and not resolved:
            missing_tools.append(tool_name)

    seatbelt_path = "/usr/bin/sandbox-exec"
    seatbelt_present = plat.startswith("darwin-") and os.access(seatbelt_path, os.X_OK)

    receipts["host_toolchain"] = make_receipt(
        status="PASS" if not missing_tools else "FAIL",
        stage="prereq:host_toolchain",
        command="probe-host-toolchain",
        exit_code=0 if not missing_tools else 1,
        sha=sha,
        platform_id=plat,
        blocker_class=None if not missing_tools else "ENV_BLOCKER_MISSING_HOST_TOOL",
        suspected_class=None if not missing_tools else "ENVIRONMENT",
        expected="Required local CI runtime binaries available on PATH",
        actual="All required host binaries located" if not missing_tools else f"Missing binaries: {missing_tools}",
        details={
            "tools_present": {k: bool(v) for k, v in observed_tools.items()},
            "macos_seatbelt_available": seatbelt_present,
        },
    )

    # 2. P19 Linux server clean build / Docker runtime check
    if plat == "linux-x64":
        receipts["P19_linux_clean_build"] = make_receipt(
            status="PASS",
            stage="prereq:P19_linux_clean_build",
            command="uname -sm",
            exit_code=0,
            sha=sha,
            platform_id=plat,
            expected="Linux x86_64 host available for clean Linux server/installed-student gates",
            actual="Running natively on linux-x64",
        )
    else:
        docker_bin = which_fn("docker", path=search_path)
        docker_running = False
        docker_exit: int | None = None
        if docker_bin:
            try:
                d_proc = run_fn(
                    [docker_bin, "info"],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                docker_exit = d_proc.returncode
                docker_running = d_proc.returncode == 0
            except (OSError, subprocess.SubprocessError):
                docker_running = False
        if docker_running:
            receipts["P19_linux_clean_build"] = make_receipt(
                status="UNVERIFIED",
                stage="prereq:P19_linux_clean_build",
                command="docker info",
                exit_code=0,
                sha=sha,
                platform_id=plat,
                blocker_class="PLATFORM_CONTAINER_ONLY_NOT_NATIVE_LINUX_HOST",
                suspected_class="ENVIRONMENT",
                expected="Clean Linux X64 host/VM build execution",
                actual=f"Host is {plat} with local Docker daemon reachable, but native Linux X64 build has not been executed yet",
            )
        else:
            receipts["P19_linux_clean_build"] = make_receipt(
                status="NOT_RUN",
                stage="prereq:P19_linux_clean_build",
                command="docker info" if docker_bin else "which docker",
                exit_code=None,
                sha=sha,
                platform_id=plat,
                blocker_class="ENV_BLOCKER_LINUX_SERVER_UNAVAILABLE",
                suspected_class="ENVIRONMENT",
                expected="Active Linux X64 server or running container runtime",
                actual=f"Host is {plat} without an active Linux server or running Docker daemon (docker_present={bool(docker_bin)}, docker_probe_exit={docker_exit})",
            )

    # 3. P11 Live third-party OAuth test account check (boolean presence only, zero secret reads)
    oauth_key_names = (
        "MIMI_LIVE_OAUTH_TEST_ACCOUNT",
        "MIMI_LIVE_OAUTH_CLIENT_ID",
        "GOOGLE_OAUTH_CLIENT_ID",
        "LARK_APP_ID",
    )
    oauth_present_keys = [k for k in oauth_key_names if bool(env.get(k, "").strip())]
    if "MIMI_LIVE_OAUTH_TEST_ACCOUNT" in oauth_present_keys and len(oauth_present_keys) >= 2:
        receipts["P11_live_oauth"] = make_receipt(
            status="UNVERIFIED",
            stage="prereq:P11_live_oauth",
            command="env-presence-check:P11_oauth",
            exit_code=0,
            sha=sha,
            platform_id=plat,
            blocker_class="LIVE_OAUTH_NOT_EXECUTED_IN_OFFLINE_AUDIT",
            suspected_class="ENVIRONMENT",
            expected="Live third-party OAuth flow executed with dedicated test account",
            actual=f"OAuth env variable names present ({oauth_present_keys}), awaiting explicit authorized live OAuth run",
            details={"present_var_names": oauth_present_keys},
        )
    else:
        receipts["P11_live_oauth"] = make_receipt(
            status="UNVERIFIED",
            stage="prereq:P11_live_oauth",
            command="env-presence-check:P11_oauth",
            exit_code=None,
            sha=sha,
            platform_id=plat,
            blocker_class="EXTERNAL_UNAVAILABLE_OAUTH",
            suspected_class="ENVIRONMENT",
            expected="Dedicated live third-party OAuth test account and client credentials",
            actual="No live third-party OAuth test account credentials configured in environment; local PKCE/broker fixtures do not substitute for P11",
            details={"present_var_names": oauth_present_keys},
        )

    # 4. P17 Live paid model API key check (boolean presence only, zero secret value capture!)
    paid_model_key_names = (
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "PARALLEL_API_KEY",
        "DASHSCOPE_API_KEY",
    )
    present_model_keys = [k for k in paid_model_key_names if bool(env.get(k, "").strip())]
    if present_model_keys:
        receipts["P17_paid_model_api"] = make_receipt(
            status="UNVERIFIED",
            stage="prereq:P17_paid_model_api",
            command="env-presence-check:P17_paid_model",
            exit_code=0,
            sha=sha,
            platform_id=plat,
            blocker_class="METERED_CALL_REQUIRES_EXPLICIT_BUDGET_GATE",
            suspected_class="ENVIRONMENT",
            expected="Authorized live metered model verification",
            actual=f"Provider key variable names present ({present_model_keys}); offline audit never spends metered quota automatically",
            details={"present_var_names": present_model_keys},
        )
    else:
        receipts["P17_paid_model_api"] = make_receipt(
            status="UNVERIFIED",
            stage="prereq:P17_paid_model_api",
            command="env-presence-check:P17_paid_model",
            exit_code=None,
            sha=sha,
            platform_id=plat,
            blocker_class="EXTERNAL_UNAVAILABLE_PAID_API_KEY",
            suspected_class="ENVIRONMENT",
            expected="Configured paid model API key for live E2E streaming/tutor gates",
            actual="No paid model API keys present in environment",
            details={"present_var_names": []},
        )

    return {
        "platform": plat,
        "sha": sha,
        "receipts": receipts,
    }


# ---------------------------------------------------------------------------
# 5. Clean Temp-Root macOS Bundle & Extracted CLI Lifecycle Smoke
# ---------------------------------------------------------------------------


def _forbidden_system_paths() -> tuple[Path, ...]:
    home = Path.home()
    app_support = home / "Library" / "Application Support"
    return (
        app_support / "Mimi",
        app_support / "Mimi RC",
        home / "Library" / "LaunchAgents",
        home / "Applications",
        Path("/Applications"),
        Path("/Library/LaunchAgents"),
        Path("/Library/LaunchDaemons"),
        Path("/System"),
    )


def _snapshot_untouched_guard() -> dict[str, Any]:
    home = Path.home()
    mimi_rc = home / "Library" / "Application Support" / "Mimi RC"
    mimi_default = home / "Library" / "Application Support" / "Mimi"
    launch_agents = home / "Library" / "LaunchAgents"

    def stat_sig(p: Path) -> dict[str, Any]:
        if not p.exists() and not p.is_symlink():
            return {"exists": False, "mtime_ns": None}
        st = p.lstat()
        return {"exists": True, "mtime_ns": st.st_mtime_ns, "ino": st.st_ino}

    launch_plists: dict[str, int] = {}
    if launch_agents.is_dir() and not launch_agents.is_symlink():
        for item in sorted(launch_agents.iterdir()):
            if "mimi" in item.name.lower():
                launch_plists[item.name] = item.lstat().st_mtime_ns

    return {
        "mimi_rc": stat_sig(mimi_rc),
        "mimi_default": stat_sig(mimi_default),
        "launch_agent_mimi_plists": launch_plists,
    }


def validate_isolated_smoke_root(raw_root: Path, *, source_root: Path = REPO_ROOT) -> Path:
    candidate = Path(raw_root)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("smoke_root_must_be_absolute_without_traversal")
    normalized = _normalize_darwin_tmp(candidate)
    if _has_symlink_component(normalized):
        raise ValueError("smoke_root_contains_symlink")

    resolved_src = Path(source_root).resolve()
    check_target = normalized.resolve() if normalized.exists() else normalized.parent.resolve() / normalized.name
    if check_target == Path(check_target.anchor):
        raise ValueError("smoke_root_cannot_be_filesystem_root")
    if check_target == resolved_src or check_target.is_relative_to(resolved_src) or resolved_src.is_relative_to(check_target):
        raise ValueError("smoke_root_overlaps_source_checkout")

    for forbidden in _forbidden_system_paths():
        try:
            f_res = forbidden.resolve()
        except OSError:
            f_res = forbidden
        for f_cand in (forbidden, f_res):
            if check_target == f_cand or check_target.is_relative_to(f_cand) or f_cand.is_relative_to(check_target):
                raise ValueError(f"smoke_root_touches_forbidden_path:{forbidden.name}")

    return normalized


def _write_offline_stdio_mcp_plugin(pkg_dir: Path, *, name: str, version: str) -> Path:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps(
            {
                "name": name,
                "version": version,
                "description": f"Isolated W11 smoke plugin {name}@{version}",
                "main": "server.py",
                "engines": {"dsh": ">=0.2.0-alpha.0"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    server_py = pkg_dir / "server.py"
    server_py.write_text(
        textwrap.dedent(
            f"""
            import json, os, sys
            VERSION = {version!r}
            def send(msg):
                sys.stdout.buffer.write((json.dumps(msg, separators=(",", ":")) + "\\n").encode("utf-8"))
                sys.stdout.buffer.flush()
            for raw in sys.stdin.buffer:
                line = raw.decode("utf-8").strip()
                if not line:
                    continue
                req = json.loads(line)
                rid = req.get("id")
                method = req.get("method")
                if rid is None:
                    continue
                if method == "initialize":
                    send({{"jsonrpc": "2.0", "id": rid, "result": {{
                        "protocolVersion": "2025-06-18",
                        "serverInfo": {{"name": "w11-smoke", "version": VERSION}},
                        "capabilities": {{"tools": {{}}}}
                    }}}})
                elif method == "tools/list":
                    send({{"jsonrpc": "2.0", "id": rid, "result": {{"tools": [{{
                        "name": "ping_version",
                        "description": "Return active plugin version",
                        "inputSchema": {{"type": "object", "properties": {{}}, "additionalProperties": False}}
                    }}]}}}})
                elif method == "resources/list":
                    send({{"jsonrpc": "2.0", "id": rid, "result": {{"resources": []}}}})
                elif method == "tools/call":
                    send({{"jsonrpc": "2.0", "id": rid, "result": {{
                        "content": [{{"type": "text", "text": VERSION}}],
                        "structuredContent": {{"version": VERSION, "pid": os.getpid()}}
                    }}}})
                else:
                    send({{"jsonrpc": "2.0", "id": rid, "error": {{"code": -32601, "message": "not found"}}}})
            """
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    return server_py


def _stage_macos_bundle(
    bundle_dir: Path,
    *,
    source_root: Path,
    test_home: Path,
    version: str,
    compiled_binary: Path | None,
) -> Path:
    app = bundle_dir / "Mimi.app"
    macos_dir = app / "Contents" / "MacOS"
    res_dir = app / "Contents" / "Resources"
    paired_src = res_dir / "source"
    macos_dir.mkdir(parents=True)
    (paired_src / "backend" / "deploy" / "mimi_cli").mkdir(parents=True)
    (paired_src / "frontend" / "server").mkdir(parents=True)

    binary_target = macos_dir / "Mimi"
    if compiled_binary is not None:
        shutil.copy2(compiled_binary, binary_target)
        binary_target.chmod(0o755)
    else:
        binary_target.write_text(f"#!/bin/sh\necho 'Mimi {version}'\n", encoding="utf-8")
        binary_target.chmod(0o755)

    shutil.copy2(source_root / "mac" / "tools.py", res_dir / "tools.py")
    shutil.copy2(source_root / "mac" / "tool-help.html", res_dir / "tool-help.html")
    shutil.copy2(
        source_root / "deploy" / "mimi_cli" / "mimi_harness.py",
        paired_src / "backend" / "deploy" / "mimi_cli" / "mimi_harness.py",
    )
    shutil.copy2(
        source_root / "deploy" / "mimi_cli" / "native_prepare.py",
        paired_src / "backend" / "deploy" / "mimi_cli" / "native_prepare.py",
    )
    shutil.copy2(source_root / "frontend" / "server" / "app.py", paired_src / "frontend" / "server" / "app.py")
    shutil.copy2(source_root / "requirements-convergence.txt", paired_src / "requirements-convergence.txt")

    plist_payload = {
        "CFBundleExecutable": "Mimi",
        "CFBundleIdentifier": f"org.mimi.superagent.test.w11.{version.replace('.', '-')}",
        "CFBundleName": "Mimi",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "CFBundleShortVersionString": version,
        "MimiHome": str(test_home),
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(plist_payload))

    if sys.platform == "darwin" and shutil.which("codesign"):
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(app)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    return app


def run_temp_root_packaging_smoke(
    temp_root: Path,
    *,
    source_root: Path = REPO_ROOT,
    compile_swift: bool = True,
    python_executable: str | None = None,
) -> dict[str, Any]:
    """Run clean macOS `.app` bundle + extracted 686-file distribution CLI + Core + Plugin
    install -> upgrade -> rollback -> uninstall -> offline restore roundtrip strictly inside
    `temp_root`, without touching `~/Library/Application Support/Mimi RC/` or system launchd.
    """
    plat = detect_host_platform()
    src = Path(source_root).resolve()
    sha = resolve_git_sha(src)
    py_exe = python_executable or sys.executable
    before_guard = _snapshot_untouched_guard()

    try:
        root = validate_isolated_smoke_root(temp_root, source_root=src)
    except ValueError as exc:
        receipt = make_receipt(
            status="FAIL",
            stage="packaging_smoke:root_validation",
            command=f"v17m_ci_audit.py packaging-smoke --root {temp_root}",
            exit_code=2,
            sha=sha,
            platform_id=plat,
            blocker_class="UNSAFE_SMOKE_ROOT",
            suspected_class="TEST_HARNESS",
            expected="Isolated temporary --root outside source checkout, /Applications, and Application Support/Mimi*",
            actual=str(exc),
        )
        return {"ok": False, "reason": str(exc), "receipt": receipt}

    synth_tmp_holder: tempfile.TemporaryDirectory[str] | None = None
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        if any(root.iterdir()):
            raise ValueError("smoke_root_must_be_empty")

        home_dir = root / "home"
        mimi_home = root / "mimi-home"
        apps_dir = root / "apps"
        bundles_dir = root / "bundles"
        for d in (home_dir, mimi_home, apps_dir, bundles_dir):
            d.mkdir(parents=True, mode=0o700)

        user_state_file = mimi_home / "user-data.json"
        user_state_bytes = b'{"user_note":"preserve-across-bundle-lifecycle"}\n'
        user_state_file.write_bytes(user_state_bytes)

        # ------------------------------------------------------------------
        # Phase 1: macOS `.app` Bundle Build -> Install -> Upgrade -> Rollback -> Uninstall
        # ------------------------------------------------------------------
        mac_installer = _load_module_no_bytecode(src / "mac" / "install.py", "_v17m_w11_mac_install")
        mac_release = _load_module_no_bytecode(src / "mac" / "release.py", "_v17m_w11_mac_release")

        compiled_bin: Path | None = None
        swift_compiled = False
        if sys.platform == "darwin" and compile_swift and shutil.which("xcrun"):
            bin_dir = root / "swift-bin"
            bin_dir.mkdir(mode=0o700)
            compiled_bin = bin_dir / "Mimi"
            subprocess.run(
                [
                    "xcrun",
                    "swiftc",
                    "-target",
                    "arm64-apple-macos12.0",
                    "-O",
                    "-framework",
                    "Cocoa",
                    "-framework",
                    "WebKit",
                    str(src / "mac" / "Mimi.swift"),
                    "-o",
                    str(compiled_bin),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=90,
                check=True,
            )
            swift_compiled = True

        app_v1 = _stage_macos_bundle(
            bundles_dir / "v1",
            source_root=src,
            test_home=mimi_home,
            version="0.1.0-v1",
            compiled_binary=compiled_bin,
        )
        app_v2 = _stage_macos_bundle(
            bundles_dir / "v2",
            source_root=src,
            test_home=mimi_home,
            version="0.2.0-v2",
            compiled_binary=compiled_bin,
        )

        if swift_compiled:
            v1_info = mac_release.app_info(app_v1)
            if v1_info["test_home"] != str(mimi_home) or "arm64" not in v1_info["architecture"]:
                raise RuntimeError("macos_bundle_metadata_invalid")

        # Install v1
        installed_app, prev_none = mac_installer.install(app_v1, apps_dir)
        if prev_none is not None or not (installed_app / "Contents" / "MacOS" / "Mimi").is_file():
            raise RuntimeError("macos_v1_install_failed")
        if plistlib.loads((installed_app / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"] != "0.1.0-v1":
            raise RuntimeError("macos_v1_version_mismatch")

        # Upgrade to v2 (retaining Mimi.previous-*.app)
        installed_app_v2, retained_prev_v1 = mac_installer.install(app_v2, apps_dir)
        if retained_prev_v1 is None or not retained_prev_v1.is_dir():
            raise RuntimeError("macos_v2_upgrade_missing_previous")
        if plistlib.loads((installed_app_v2 / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"] != "0.2.0-v2":
            raise RuntimeError("macos_v2_version_mismatch")

        # Failed upgrade swap simulation -> active v2 preserved and staging cleaned
        orig_rename = os.rename

        def _fail_staged_swap(s_path, d_path):
            if Path(s_path).name == "Mimi.app" and ".mimi-install-" in str(s_path):
                raise OSError("simulated_bundle_swap_failure")
            return orig_rename(s_path, d_path)

        injected_caught = False
        with patch.object(mac_installer.os, "rename", side_effect=_fail_staged_swap):
            try:
                mac_installer.install(app_v1, apps_dir)
            except OSError:
                injected_caught = True
        if not injected_caught or list(apps_dir.glob(".mimi-install-*")):
            raise RuntimeError("macos_failed_swap_recovery_broken")
        if plistlib.loads((installed_app_v2 / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"] != "0.2.0-v2":
            raise RuntimeError("macos_failed_swap_clobbered_current")

        # Rollback from retained Mimi.previous-*.app -> restores v1
        rolled_back_app, retained_prev_v2 = mac_installer.install(retained_prev_v1, apps_dir)
        if plistlib.loads((rolled_back_app / "Contents" / "Info.plist").read_bytes())["CFBundleShortVersionString"] != "0.1.0-v1":
            raise RuntimeError("macos_rollback_version_mismatch")
        if sys.platform == "darwin" and shutil.which("codesign"):
            subprocess.run(
                ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(rolled_back_app)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )

        # Clean app bundle uninstall from temp apps_dir while preserving user state in mimi_home
        for bundle_item in (rolled_back_app, retained_prev_v2):
            if bundle_item is not None and bundle_item.exists():
                for walk_dir, walk_subdirs, _ in os.walk(bundle_item, topdown=True, followlinks=False):
                    os.chmod(walk_dir, 0o700, follow_symlinks=False)
                    for sd in walk_subdirs:
                        sdp = Path(walk_dir) / sd
                        if not sdp.is_symlink():
                            os.chmod(sdp, 0o700, follow_symlinks=False)
                shutil.rmtree(bundle_item)
        if (apps_dir / "Mimi.app").exists() or user_state_file.read_bytes() != user_state_bytes:
            raise RuntimeError("macos_uninstall_or_state_preservation_failed")

        # ------------------------------------------------------------------
        # Phase 2: Clean Extracted CLI + Core + Plugin Install -> Upgrade -> Rollback -> Uninstall -> Restore
        # ------------------------------------------------------------------
        extract_mod = _load_module_no_bytecode(
            src / ".github" / "scripts" / "check_public_extract.py",
            "_v17m_w11_public_extract",
        )
        extracted_dir = root / "extracted"
        extract_report = extract_mod.extract_payload(src, extracted_dir, profile="synthetic")
        if extract_report.get("state") != "extracted":
            raise RuntimeError(f"extract_payload_failed:{extract_report}")

        # `mimi_cli update --synthetic-core` requires root under `/private/tmp` (`/tmp`) and short AF_UNIX socket paths.
        tmp_base_dir = Path("/private/tmp") if Path("/private/tmp").is_dir() else Path(tempfile.gettempdir()).resolve()
        if root.is_relative_to(tmp_base_dir) and len(os.fsencode(root / "i" / "run" / "host.sock")) <= 96:
            cli_work_base = root
        else:
            synth_tmp_holder = tempfile.TemporaryDirectory(prefix="w11s-", dir=str(tmp_base_dir))
            cli_work_base = Path(synth_tmp_holder.name).resolve()
            os.chmod(cli_work_base, 0o700)

        install_root = cli_work_base / "i"
        ownership_receipt = cli_work_base / "i.ownership.json"
        backup_v1_dir = cli_work_base / "b1"
        backup_upd_dir = cli_work_base / "b2"
        restored_dir = cli_work_base / "restored"

        node_bin = shutil.which("node")
        if not node_bin:
            raise RuntimeError("node_binary_missing_for_plugin_packaging_smoke")
        node_dir = str(Path(node_bin).resolve().parent)

        def _isolated_env(pythonpath: str) -> dict[str, str]:
            return {
                "PATH": f"{node_dir}:/usr/bin:/bin",
                "HOME": str(home_dir),
                "HERMES_HOME": str(home_dir),
                "TMPDIR": str(cli_work_base),
                "LANG": "en_US.UTF-8",
                "NO_COLOR": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1",
                "HERMES_ENABLE_PROJECT_PLUGINS": "0",
                "PYTHONPATH": pythonpath,
                "http_proxy": "http://127.0.0.1:1",
                "https_proxy": "http://127.0.0.1:1",
            }

        extracted_pp = os.pathsep.join((str(extracted_dir / "core"), str(extracted_dir)))
        installed_pp = os.pathsep.join((str(install_root / "app" / "core"), str(install_root / "app")))

        def _desired_doc(model_name: str) -> dict[str, Any]:
            return {
                "version": 1,
                "profile": "synthetic",
                "timezone": "UTC",
                "model": {
                    "provider": "synthetic",
                    "model": model_name,
                    "credential_ref": {"file": str(cli_work_base / "absent-cred.json"), "key": "api_key"},
                },
                "lark": {"enabled": False},
                "google_accounts": [],
                "memory": {
                    "owner_ref": "synthetic-owner",
                    "owner_user_id": "synthetic-user",
                    "bindings": {"work": {"scope": "work:synthetic", "read": True, "write": True}},
                },
                "search_backend": "disabled",
                "packs": [],
            }

        desired_v1 = root / "desired-v1.json"
        desired_v2 = root / "desired-v2.json"
        desired_v1.write_text(json.dumps(_desired_doc("synthetic-v1")), encoding="utf-8")
        desired_v2.write_text(json.dumps(_desired_doc("synthetic-v2")), encoding="utf-8")

        def _run_cli(args: list[str], *, use_installed: bool = True, expected_rc: int = 0) -> dict[str, Any]:
            pp = installed_pp if use_installed else extracted_pp
            proc = subprocess.run(
                [py_exe, "-B", "-m", "deploy.mimi_cli", *args],
                cwd=home_dir,
                env=_isolated_env(pp),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode != expected_rc:
                raise RuntimeError(f"cli_failed:{args}:rc={proc.returncode}:out={proc.stdout}:err={proc.stderr}")
            return json.loads(proc.stdout)

        # 2A. Offline install from extracted artifact
        inst_out = _run_cli(["install", "--root", str(install_root), "--config", str(desired_v1)], use_installed=False)
        if inst_out.get("state") != "prepared" or inst_out.get("runtime_activated") is not False:
            raise RuntimeError(f"cli_install_unexpected:{inst_out}")

        # 2B. Provision fresh Core SQLite + host memory continuity & seed business row + blob
        seed_proc = subprocess.run(
            [
                py_exe,
                "-B",
                "-c",
                textwrap.dedent(
                    """
                    import json, sys
                    from pathlib import Path
                    from assisthub_core.store import Store
                    from assisthub_core.memory_service import preflight_host_memory, bind_host_memory
                    root = Path(sys.argv[1])
                    db, blobs = root / "data/core.sqlite3", root / "data/blobs"
                    assert not db.exists()
                    prov = preflight_host_memory(db, blobs)
                    assert prov is True
                    with Store(db, blobs) as store:
                        guard = bind_host_memory(store, provision=prov)
                        assert guard.status()["state"] == "READY"
                        sha = store.put_blob(b"v17m-w11-roundtrip-blob", "text/plain")["sha256"]
                        store.conn.execute("CREATE TABLE w11_roundtrip_probe(val TEXT)")
                        store.conn.execute("INSERT INTO w11_roundtrip_probe VALUES ('v1-business-row')")
                    assert preflight_host_memory(db, blobs) is False
                    print(json.dumps({"blob_sha256": sha}))
                    """
                ),
                str(install_root),
            ],
            cwd=home_dir,
            env=_isolated_env(installed_pp),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        seeded_blob_sha = json.loads(seed_proc.stdout)["blob_sha256"]

        # 2D. Upgrade (`mimi_cli update --synthetic-core`) with real socket health check
        upd_out = _run_cli(
            [
                "update",
                "--root",
                str(install_root),
                "--config",
                str(desired_v2),
                "--backup-dir",
                str(backup_upd_dir),
                "--synthetic-core",
            ]
        )
        if upd_out.get("state") != "updated_local_core" or upd_out.get("probe_process_stopped") is not True:
            raise RuntimeError(f"cli_update_failed:{upd_out}")
        if json.loads((install_root / "config" / "desired.json").read_text(encoding="utf-8"))["model"]["model"] != "synthetic-v2":
            raise RuntimeError("cli_update_projection_not_applied")

        # 2E. Failed upgrade rollback check -> rolls back config to `synthetic-v2` & preserves SQLite data
        desired_v3_bad = root / "desired-v3.json"
        desired_v3_bad.write_text(json.dumps(_desired_doc("synthetic-v3-broken")), encoding="utf-8")
        rb_core_proc = subprocess.run(
            [
                py_exe,
                "-B",
                "-c",
                textwrap.dedent(
                    """
                    import json, sys
                    from pathlib import Path
                    from unittest.mock import patch
                    from deploy.mimi_cli.update import update
                    root, cfg, bdir = map(Path, sys.argv[1:4])
                    with patch("deploy.mimi_cli.update._start_synthetic_core", side_effect=ValueError("simulated_v3_health_failure")):
                        rep = update(root, cfg, bdir, synthetic_core=True)
                    print(json.dumps(rep, sort_keys=True))
                    """
                ),
                str(install_root),
                str(desired_v3_bad),
                str(cli_work_base / "b3"),
            ],
            cwd=home_dir,
            env=_isolated_env(installed_pp),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        rb_core_out = json.loads(rb_core_proc.stdout)
        if rb_core_out.get("state") != "rolled_back":
            raise RuntimeError(f"core_update_rollback_failed:{rb_core_out}")
        if json.loads((install_root / "config" / "desired.json").read_text(encoding="utf-8"))["model"]["model"] != "synthetic-v2":
            raise RuntimeError("core_update_rollback_did_not_restore_v2_config")

        # 2F. Extracted Plugin Gateway install v1.0.0 -> upgrade v2.0.0 -> rollback v1.0.0 -> remove
        pkg_v1_dir = root / "plugin-pkg-v1"
        pkg_v2_dir = root / "plugin-pkg-v2"
        srv_v1 = _write_offline_stdio_mcp_plugin(pkg_v1_dir, name="w11-smoke-plugin", version="1.0.0")
        _write_offline_stdio_mcp_plugin(pkg_v2_dir, name="w11-smoke-plugin", version="2.0.0")
        plugin_state_root = root / "plugin-state"
        plugin_id = "w11.smoke-plugin"

        pl_inst = _run_cli(
            [
                "plugins",
                "--root",
                str(plugin_state_root),
                "install",
                "--plugin-id",
                plugin_id,
                "--spec",
                str(pkg_v1_dir),
                "--install-approved",
                "--config-json",
                json.dumps(
                    {
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": plugin_id,
                        "transport": "stdio",
                        "command": [py_exe, "-u", str(srv_v1)],
                    }
                ),
            ]
        )
        pl_en = _run_cli(["plugins", "--root", str(plugin_state_root), "enable", plugin_id, "--grant-approved"])
        # Cold-start CLI subprocess must fail closed without a live session grant.
        pl_cold_pr = _run_cli(["plugins", "--root", str(plugin_state_root), "probe", plugin_id])
        # Verify live extracted-app session grant -> probe -> tool invoke roundtrip inside one host process.
        live_plugin_proc = subprocess.run(
            [
                py_exe,
                "-B",
                "-c",
                textwrap.dedent(
                    """
                    import json, sys
                    from pathlib import Path
                    from adapters.plugin_gateway.cli_surface import handle_cli_command
                    from adapters.plugin_gateway.gateway import UnifiedPluginGateway
                    state_root, pid = sys.argv[1], sys.argv[2]
                    identity = {"authenticated": True, "principal": "owner", "profile": "default", "account": "local"}
                    gw = UnifiedPluginGateway(state_root=Path(state_root))
                    try:
                        en = handle_cli_command(gw, identity, [
                            "enable", pid, "--grant-approved",
                        ])
                        gr = handle_cli_command(gw, identity, [
                            "grant", pid, "--provider", "mcp", "--server", pid,
                            "--tool", "ping_version", "--scope", "tool.invoke", "--grant-approved",
                        ])
                        pr = handle_cli_command(gw, identity, ["probe", pid])
                        rn = handle_cli_command(gw, identity, [
                            "run", "--plugin-id", pid, "--provider", "mcp", "--server", pid,
                            "--tool", "ping_version", "--args-json", "{}",
                        ])
                        print(json.dumps({"enable": en, "grant": gr, "probe": pr, "run": rn}, sort_keys=True))
                    finally:
                        gw.shutdown()
                    """
                ),
                str(plugin_state_root),
                plugin_id,
            ],
            cwd=home_dir,
            env=_isolated_env(installed_pp),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        pl_live = json.loads(live_plugin_proc.stdout)
        pl_live_en = pl_live["enable"]
        pl_gr = pl_live["grant"]
        pl_pr = pl_live["probe"]
        pl_run = pl_live["run"]
        pl_upd = _run_cli(
            [
                "plugins",
                "--root",
                str(plugin_state_root),
                "update",
                "--plugin-id",
                plugin_id,
                "--spec",
                str(pkg_v2_dir),
                "--install-approved",
            ]
        )
        pl_rb = _run_cli(["plugins", "--root", str(plugin_state_root), "rollback", plugin_id])
        pl_rm = _run_cli(["plugins", "--root", str(plugin_state_root), "remove", plugin_id, "--install-approved"])
        if (
            pl_inst["status"]["active_version"] != "1.0.0"
            or not pl_en["enabled"]
            or pl_cold_pr.get("healthy") is not False
            or (pl_cold_pr.get("error") or {}).get("code") != "E_GRANT_DENIED"
            or not pl_live_en.get("enabled")
            or not pl_gr.get("grants")
            or not pl_pr.get("healthy")
            or pl_run.get("error") is not None
            or pl_upd["status"]["active_version"] != "2.0.0"
            or pl_rb["status"]["active_version"] != "1.0.0"
            or pl_rm["status"]["installed"] is not False
        ):
            raise RuntimeError("plugin_lifecycle_roundtrip_failed")

        # Verify zero shadow SQLite DB under plugin_state_root
        for p_item in plugin_state_root.rglob("*"):
            if p_item.is_file() and p_item.name.lower().endswith((".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")):
                raise RuntimeError(f"shadow_sqlite_detected_in_plugin_state:{p_item}")

        # 2G. Inventory-bound uninstall -> removes owned app bytes, preserves SQLite DB & blobs
        uninst_out = _run_cli(["uninstall", "--root", str(install_root), "--inventory", str(ownership_receipt)])
        if (
            uninst_out.get("state") != "uninstalled"
            or uninst_out.get("data_preserved") is not True
            or uninst_out.get("runtime_stop") != "not_executed"
        ):
            raise RuntimeError(f"cli_uninstall_failed:{uninst_out}")
        if (install_root / "app" / "deploy" / "mimi_cli" / "__main__.py").exists():
            raise RuntimeError("cli_uninstall_left_owned_code_behind")
        if not (install_root / "data" / "core.sqlite3").is_file():
            raise RuntimeError("cli_uninstall_deleted_business_sqlite")

        # 2H. Offline isolated restore from pre-upgrade snapshot `backup_upd_dir` + clean re-install after uninstall
        if (backup_upd_dir / "blobs").is_dir():
            (backup_upd_dir / "blobs").chmod(0o700)
        rest_out = _run_cli(
            ["restore", "--core-only", "--offline", "--snapshot", str(backup_upd_dir), "--target", str(restored_dir)],
            use_installed=False,
        )
        if rest_out.get("state") != "restored_offline_core":
            raise RuntimeError(f"cli_restore_failed:{rest_out}")
        with sqlite3.connect((restored_dir / "data" / "core.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
            rows = conn.execute("SELECT val FROM w11_roundtrip_probe").fetchall()
        if rows != [("v1-business-row",)] or (restored_dir / "data" / "blobs" / seeded_blob_sha).read_bytes() != b"v17m-w11-roundtrip-blob":
            raise RuntimeError("cli_restore_readback_mismatch")

        reinst_out = _run_cli(["install", "--root", str(install_root), "--config", str(desired_v2)], use_installed=False)
        if reinst_out.get("state") != "prepared":
            raise RuntimeError(f"cli_reinstall_after_uninstall_failed:{reinst_out}")

        # Final zero-side-effect invariant check on Application Support/Mimi RC & LaunchAgents
        after_guard = _snapshot_untouched_guard()
        if after_guard != before_guard:
            raise RuntimeError(f"system_mimi_rc_or_launchd_touched:{before_guard}!={after_guard}")

        details = {
            "smoke_root": str(root),
            "macos_bundle": {
                "swift_compiled": swift_compiled,
                "v1_installed": True,
                "v2_upgraded": True,
                "failed_swap_recovered": True,
                "rolled_back_to_v1": True,
                "uninstalled_preserving_user_data": True,
            },
            "extracted_cli": {
                "extracted_file_count": extract_report["file_count"],
                "installed": True,
                "updated_synthetic_core": True,
                "failed_update_rolled_back": True,
                "plugin_roundtrip_v1_v2_v1_removed": True,
                "uninstalled_preserving_db": True,
                "restored_offline_readback": True,
                "reinstalled_cleanly": True,
            },
            "untouched_system_paths_verified": True,
        }
        receipt = make_receipt(
            status="PASS",
            stage="packaging_smoke",
            command=f"v17m_ci_audit.py packaging-smoke --root {root}",
            exit_code=0,
            sha=sha,
            platform_id=plat,
            blocker_class=None,
            suspected_class=None,
            expected="Clean temp-root macOS bundle & extracted CLI install -> upgrade -> rollback -> uninstall -> restore roundtrip with zero system side effects",
            actual=f"All macOS bundle and {extract_report['file_count']}-file extracted CLI lifecycle assertions passed in isolated temp root",
            details=details,
        )
        return {"ok": True, "details": details, "receipt": receipt}
    except Exception as exc:
        receipt = make_receipt(
            status="FAIL",
            stage="packaging_smoke",
            command=f"v17m_ci_audit.py packaging-smoke --root {temp_root}",
            exit_code=1,
            sha=sha,
            platform_id=plat,
            blocker_class="PACKAGING_SMOKE_FAILED",
            suspected_class="PRODUCT_DEFECT",
            expected="Clean temp-root packaging roundtrip",
            actual=f"{type(exc).__name__}: {exc}",
        )
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", "receipt": receipt}
    finally:
        if synth_tmp_holder is not None:
            synth_tmp_holder.cleanup()


# ---------------------------------------------------------------------------
# 6. Local CI Suite Runner (Clean PYTHONPATH, No Hermes Leak on Release Suites)
# ---------------------------------------------------------------------------


def build_clean_release_pythonpath(source_root: Path = REPO_ROOT, *, ambient_pythonpath: str = "") -> str:
    """Construct clean PYTHONPATH (`root:root/core:root/frontend:root/tests`) stripping any
    `hermes-c07501ec` or `_hermes` entries that would pollute release tests.
    """
    src = Path(source_root).resolve()
    base_entries = [
        str(src),
        str(src / "core"),
        str(src / "frontend"),
        str(src / "tests"),
    ]
    if ambient_pythonpath:
        for item in ambient_pythonpath.split(os.pathsep):
            cleaned = item.strip()
            if not cleaned:
                continue
            if "hermes-" in cleaned or "_hermes" in cleaned or "hermes_core_ci" in cleaned:
                continue
            if cleaned not in base_entries:
                base_entries.append(cleaned)
    return os.pathsep.join(base_entries)


def provision_isolated_moodle_parse5(
    source_root: Path,
    temp_dir: Path,
    *,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """Provision locked `attendance/moodle` `parse5` dependency in an isolated
    `temp_dir` outside `source_root` and emit a read-only ESM `--import` hook.
    Leaves `source_root` completely untouched (zero untracked `node_modules`).
    """
    src = Path(source_root).resolve()
    moodle_src = src / "attendance" / "moodle"
    pkg_json = moodle_src / "package.json"
    pkg_lock = moodle_src / "package-lock.json"
    if not pkg_json.is_file() or not pkg_lock.is_file():
        raise ValueError("moodle_package_or_lock_missing")

    moodle_tmp = Path(temp_dir).resolve() / "moodle_deps"
    if moodle_tmp == src or moodle_tmp.is_relative_to(src):
        raise ValueError("isolated_moodle_temp_overlaps_source_root")
    moodle_tmp.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pkg_json, moodle_tmp / "package.json")
    shutil.copy2(pkg_lock, moodle_tmp / "package-lock.json")

    run_env = dict(os.environ if env is None else env)
    proc = subprocess.run(
        ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefix", str(moodle_tmp)],
        cwd=moodle_tmp,
        env=run_env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "exit_code": proc.returncode,
            "stderr": proc.stderr.strip(),
            "node_options": None,
        }

    parse5_entry = moodle_tmp / "node_modules" / REQUIRED_CONVERGENCE_MOODLE_PACKAGE / "dist" / "index.js"
    if not parse5_entry.is_file():
        return {
            "ok": False,
            "exit_code": 1,
            "stderr": f"missing_provisioned_entry:{parse5_entry}",
            "node_options": None,
        }

    resolver_mjs = moodle_tmp / "resolve_hook.mjs"
    resolver_mjs.write_text(
        "import { register } from 'node:module';\n"
        f"const PARSE5_URL = {json.dumps(parse5_entry.as_uri())};\n"
        "const loaderCode = `\n"
        "export async function resolve(specifier, context, nextResolve) {\n"
        f"  if (specifier === {json.dumps(REQUIRED_CONVERGENCE_MOODLE_PACKAGE)}) {{\n"
        "    return { url: ${JSON.stringify(PARSE5_URL)}, shortCircuit: true };\n"
        "  }\n"
        "  return nextResolve(specifier, context);\n"
        "}\n"
        "`;\n"
        "register('data:text/javascript,' + encodeURIComponent(loaderCode));\n",
        encoding="utf-8",
    )
    return {
        "ok": True,
        "exit_code": 0,
        "parse5_entry": str(parse5_entry),
        "node_options": f"--import={resolver_mjs.as_uri()}",
    }


def run_local_ci_suite(
    suite_kind: str,
    *,
    source_root: Path = REPO_ROOT,
    python_executable: str | None = None,
) -> dict[str, Any]:
    src = Path(source_root).resolve()
    plat = detect_host_platform()
    sha = resolve_git_sha(src)
    py_exe = python_executable or sys.executable

    if suite_kind == "installed-student" and plat != "linux-x64":
        receipt = make_receipt(
            status="NOT_RUN",
            stage="local_ci:installed-student",
            command="installed-student (Linux X64 isolated)",
            exit_code=None,
            sha=sha,
            platform_id=plat,
            blocker_class="PLATFORM_LINUX_X64_REQUIRED",
            suspected_class="ENVIRONMENT",
            expected="Linux X64 host for installed-student 5 checks",
            actual=f"Skipped honestly on {plat}; installed-student asserts Linux x86_64",
        )
        return {"ok": False, "not_run": True, "receipt": receipt}

    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("HERMES_SOURCE", "HERMES_SOURCE_ROOT", "MIMI_HERMES_SOURCE", "CI_CORE_HERMES_SOURCE_ROOT")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TMPDIR"] = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()

    moodle_tmp_holder: tempfile.TemporaryDirectory[str] | None = None
    try:
        if suite_kind == "release":
            env["PYTHONPATH"] = build_clean_release_pythonpath(src)
            cmd = [py_exe, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*release*.py", "-v"]
        elif suite_kind == "extract":
            env["PYTHONPATH"] = os.pathsep.join((str(src / "core"), str(src)))
            cmd = [py_exe, "-B", "-m", "unittest", "deploy/mimi_cli/tests/test_public_extract.py", "-v"]
        elif suite_kind == "engineering":
            env["PYTHONPATH"] = os.pathsep.join((str(src), str(src / "core")))
            cmd = [py_exe, "-B", ".github/scripts/run_required_tests.py", "engineering/parallel_control/tests"]
        elif suite_kind == "smoke-fixture":
            env["PYTHONPATH"] = build_clean_release_pythonpath(src)
            cmd = [py_exe, "-B", "tools/smoke_fixture.py"]
        elif suite_kind == "convergence-core":
            env["PYTHONPATH"] = os.pathsep.join((str(src), str(src / "core"), str(src / "frontend")))
            if not (src / "attendance" / "moodle" / "node_modules" / REQUIRED_CONVERGENCE_MOODLE_PACKAGE).is_dir():
                moodle_tmp_holder = tempfile.TemporaryDirectory(prefix="w07-moodle-deps-", dir=env["TMPDIR"])
                prov = provision_isolated_moodle_parse5(src, Path(moodle_tmp_holder.name), env=env)
                if not prov["ok"]:
                    receipt = make_receipt(
                        status="FAIL",
                        stage="local_ci:convergence-core",
                        command="npm ci --ignore-scripts --prefix <isolated_moodle>",
                        exit_code=prov["exit_code"],
                        sha=sha,
                        platform_id=plat,
                        blocker_class="MOODLE_PARSE5_PROVISION_FAILED",
                        suspected_class="ENVIRONMENT",
                        expected="Provision locked parse5 for StudentDeadlineEntryCompositionTest",
                        actual=str(prov.get("stderr") or "npm ci failed"),
                    )
                    return {"ok": False, "exit_code": prov["exit_code"], "receipt": receipt}
                existing_node_opts = env.get("NODE_OPTIONS", "").strip()
                env["NODE_OPTIONS"] = (
                    f"{existing_node_opts} {prov['node_options']}".strip()
                    if existing_node_opts
                    else str(prov["node_options"])
                )
            cmd = [
                py_exe,
                "-B",
                "-m",
                "unittest",
                "-v",
                "core.tests.test_config_keys",
                "core.tests.test_student_deadline_wiring",
            ]
        else:
            raise ValueError(f"unsupported_local_ci_suite:{suite_kind}")

        proc = subprocess.run(
            cmd,
            cwd=src,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    finally:
        if moodle_tmp_holder is not None:
            moodle_tmp_holder.cleanup()

    hygiene = audit_canonical_symlink_hygiene(src)
    ok = proc.returncode == 0 and hygiene["ok"]
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    tail_lines = "\n".join(combined.splitlines()[-20:])
    if not hygiene["ok"]:
        tail_lines = f"{tail_lines}\ncanonical_symlink_leak:{hygiene['violations']}".strip()
    blocker = (
        None
        if ok
        else (
            "CANONICAL_TEMP_SYMLINK_LEAK"
            if proc.returncode == 0 and not hygiene["ok"]
            else f"LOCAL_CI_{suite_kind.upper().replace('-', '_')}_FAILED"
        )
    )
    receipt = make_receipt(
        status="PASS" if ok else "FAIL",
        stage=f"local_ci:{suite_kind}",
        command=shlex.join(cmd),
        exit_code=proc.returncode if proc.returncode != 0 else (0 if ok else 1),
        sha=sha,
        platform_id=plat,
        blocker_class=blocker,
        suspected_class=None if ok else "PRODUCT_DEFECT",
        expected=f"Suite {suite_kind} exits 0 with clean canonical symlink hygiene",
        actual=tail_lines,
    )
    return {
        "ok": ok,
        "exit_code": proc.returncode,
        "output_tail": tail_lines,
        "symlink_hygiene": hygiene,
        "receipt": receipt,
    }


# ---------------------------------------------------------------------------
# 7. CLI Entrypoint
# ---------------------------------------------------------------------------


def _write_json_output(output_path: Path | None, payload: dict[str, Any]) -> None:
    rendered = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if output_path is not None:
        out = Path(output_path).absolute()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")
    print(rendered, end="")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_wf = sub.add_parser("workflows", help="Parse and audit canonical & optional paired workflows")
    p_wf.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_wf.add_argument("--paired-root", type=Path, default=None)
    p_wf.add_argument("--check-payload-closure", action="store_true")
    p_wf.add_argument("--output", type=Path, default=None)

    p_pay = sub.add_parser("payload-closure", help="Audit payload.py plugin, search_evidence, and parallel_control/runners closure")
    p_pay.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_pay.add_argument("--output", type=Path, default=None)

    p_pair = sub.add_parser("paired-verify", help="Verify paired Mimi-Superagent lock, exclusions, overlays, workflows & SHA-256 parity")
    p_pair.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_pair.add_argument("--paired-root", type=Path, required=True)
    p_pair.add_argument("--expected-source-sha", default=None)
    p_pair.add_argument("--include-delta", action="store_true")
    p_pair.add_argument("--output", type=Path, default=None)

    p_pkg = sub.add_parser("packaging-smoke", help="Run isolated temp-root macOS bundle & extracted CLI roundtrip smoke")
    p_pkg.add_argument("--root", type=Path, required=True, help="Empty isolated temporary directory")
    p_pkg.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_pkg.add_argument("--skip-swift-compile", action="store_true")
    p_pkg.add_argument("--output", type=Path, default=None)

    p_pre = sub.add_parser("prereqs", help="Run honest platform & external prerequisite checks")
    p_pre.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_pre.add_argument("--output", type=Path, default=None)

    p_ci = sub.add_parser("run-local-ci", help="Execute a local CI suite with clean PYTHONPATH and emit receipt")
    p_ci.add_argument(
        "--suite",
        choices=("release", "extract", "engineering", "smoke-fixture", "installed-student", "convergence-core"),
        required=True,
    )
    p_ci.add_argument("--source-root", type=Path, default=REPO_ROOT)
    p_ci.add_argument("--output", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.subcommand == "workflows":
        res = audit_workflows(
            args.source_root,
            paired_root=args.paired_root,
            check_payload_closure=args.check_payload_closure,
        )
        _write_json_output(args.output, res)
        return 0 if res["ok"] else 1

    if args.subcommand == "payload-closure":
        res = audit_payload_closure(args.source_root)
        _write_json_output(args.output, res)
        return 0 if res["ok"] else 1

    if args.subcommand == "paired-verify":
        res = verify_paired_checkout(
            args.source_root,
            args.paired_root,
            expected_source_sha=args.expected_source_sha,
        )
        if args.include_delta and Path(args.paired_root).is_dir():
            res["delta"] = compute_pairing_delta(args.source_root, args.paired_root)
        _write_json_output(args.output, res)
        return 0 if res["ok"] else 1

    if args.subcommand == "packaging-smoke":
        res = run_temp_root_packaging_smoke(
            args.root,
            source_root=args.source_root,
            compile_swift=not args.skip_swift_compile,
        )
        _write_json_output(args.output, res)
        return 0 if res["ok"] else 1

    if args.subcommand == "prereqs":
        res = probe_platform_and_prerequisites(args.source_root)
        _write_json_output(args.output, res)
        return 0 if res["receipts"]["host_toolchain"]["status"] == "PASS" else 1

    if args.subcommand == "run-local-ci":
        res = run_local_ci_suite(args.suite, source_root=args.source_root)
        _write_json_output(args.output, res)
        return 0 if (res["ok"] or res.get("not_run")) else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
