#!/usr/bin/env python3
"""Build and verify deterministic, allowlisted VPS deployment tarballs (RET09).

Replaces full-tree ``git archive HEAD`` in ``.github/workflows/vps-run.yml`` with an
explicit allowlist covering every valid consumer in ``deploy/gha/*.sh`` while
excluding private, historical, dev/test, cache, and unapproved snapshot paths.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
from typing import Iterable, NamedTuple


HERE = Path(__file__).resolve().parent
MANIFEST_SCHEMA = "v18-ret09-vps-bundle-manifest/1"

REQUIRED_ROOTS: tuple[str, ...] = (
    "adapters",
    "core",
    "deploy",
    "attendance/moodle",
    "ops",
    "sre",
)

REQUIRED_ANCHOR_FILES: tuple[str, ...] = (
    "adapters/__init__.py",
    "core/assisthub_core/server.py",
    "deploy/gha/RUN",
    "deploy/gha/mimi-vnext-deploy.sh",
    "deploy/hermes/wecom_cards.py",
    "attendance/moodle/Dockerfile",
    "attendance/moodle/entrypoint.sh",
    ".github/scripts/ci_job_checkout.py",
)

ALLOWLISTED_TREE_PREFIXES: tuple[str, ...] = (
    "adapters/",
    "core/",
    "deploy/",
    "attendance/moodle/",
    "attendance/extractor/attendance/",
    "attendance/migrations/",
    "attendance/api/",
    "attendance/deploy/",
    "ops/",
    "sre/",
)

ALLOWLISTED_EXACT_PATHS: frozenset[str] = frozenset(
    {
        ".github/scripts/ci_job_checkout.py",
        "adapters/agy_gateway/tests/__init__.py",
        "adapters/agy_gateway/tests/fake_agy.py",
        "adapters/agy_gateway/tests/support.py",
        "deploy/hermes/test_cards_wiring.py",
        "deploy/hermes/test_feishu_card_style.py",
        "deploy/hermes/test_feishu_evidence_views.py",
        "deploy/hermes/test_feishu_result_cards.py",
        "deploy/hermes/test_feishu_task_cards.py",
        "deploy/hermes/test_feishu_ui_delivery.py",
        "deploy/hermes/test_patch_hermes_feishu_ui.py",
    }
)

ALLOWLISTED_TEST_PREFIXES: tuple[str, ...] = (
    "core/tests/",
    "adapters/intelligence/tests/",
    "adapters/tests/",
)

EXCLUDED_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "deploy/hermes/plugins/mimi_desktop_gui/C0_WIRING_NOTE.md",
        "deploy/hermes/plugins/mimi_media_evidence/C0_WIRING_NOTE.md",
        "deploy/hermes/plugins/mimi_memory/README.md",
        "deploy/hermes/persona/provenance.json",
    }
)

EXCLUDED_PREFIXES: tuple[str, ...] = (
    "deploy/org_sync/",
    "deploy/hermes/persona/evals/",
    "incoming/",
    "projects/",
    "research/",
    "materials/",
    "frontend/",
    "mac/",
    "docs/",
    "evals/",
    "engineering/",
    "bridge/",
    "db/",
    "design-system/",
    "finance/",
    "infra/",
    "ios/",
    "plugins/",
    "runtime/",
    "spec_examples/",
    "tests/",
    "tools/",
)

EPHEMERAL_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        ".venv",
        "venv",
        ".local",
        ".build",
        ".claude",
        "evidence",
        "raw",
        "captures",
        "captured",
    }
)

SECRET_BASENAMES: frozenset[str] = frozenset(
    {
        "state.json",
        "auth.json",
        "credentials.json",
        "cookies.json",
        "storage_state.json",
    }
)

SECRET_SUFFIXES: tuple[str, ...] = (
    ".pyc",
    ".pyo",
    ".pem",
    ".key",
    ".p12",
    ".db",
    ".sqlite",
    ".sqlite3",
)

ALLOWED_ENV_EXAMPLE_SUFFIXES: tuple[str, ...] = (".example", ".sample", ".template")

ALLOWED_MAC_HOME_OWNERS: frozenset[str] = frozenset({"Shared", "runner", "fixture"})
ALLOWED_LINUX_HOME_OWNERS: frozenset[str] = frozenset(
    {"hermes", "ubuntu", "node", "assisthub", "assisthub-agy", "mimi", "fixture"}
)

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
_TOKEN_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|"
    r"sk-(?:proj-|ant-|live-)?[A-Za-z0-9_-]{16,}|"
    r"xox[baprs]-[A-Za-z0-9-]{15,})\b"
    r"|\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\b"
)
_DB_URI_RE = re.compile(r"(?:postgres(?:ql)?|mysql|redis)://([^\s/]+):([^\s/@]+)@")
_BEARER_RE = re.compile(r"(?i)\b(?:bearer|basic)\s+([A-Za-z0-9_+/=-]{20,})")
_ASSIGNMENT_RE = re.compile(
    r"""(?ix)(?<![a-z0-9_])(?:["']?(?:[a-z0-9_]*(?:api_key|api_secret|access_token|refresh_token|client_secret|password|passwd|auth_token)[a-z0-9_]*)["']?\s*[:=]\s*)(["'])([^\r\n"']{8,})\1"""
)
_DEV_HOME_RE = re.compile(r"(?<![A-Za-z0-9_./-])/(Users|home)/([A-Za-z0-9._-]+)")
_WIN_HOME_RE = re.compile(r"[A-Za-z]:\\Users\\([A-Za-z0-9._-]+)")

REVIEWED_SYNTHETIC_LITERALS: dict[str, frozenset[str]] = {
    "adapters/intelligence/tests/test_stdio_env.py": frozenset({"ambient-secret"}),
    "adapters/plugin_gateway/contracts/fixtures.json": frozenset({"should_be_stripped"}),
    "adapters/tests/test_browser_takeover.py": frozenset(
        {
            "my-raw-password",
            "secret-value",
            "raw-password-never-accepted",
            "eyJhbGciOiJIUzI1NiJ9",
        }
    ),
}


class BundleValidationError(RuntimeError):
    """Fail-closed validation error carrying a structured reason code."""


def load_portable_vps_files() -> frozenset[str]:
    """Load the exact 72 PORTABLE_VPS paths defined in export_candidate.py."""
    base = {
        "vps/opt-assisthub/" + rel
        for rel in (
            "app/assisthub_api.py",
            "app/ai_transport.py",
            "collector/Dockerfile",
            "collector/README.md",
            "collector/collector.mjs",
            "collector/compose.yaml",
            "collector/package-lock.json",
            "collector/package.json",
        )
    }
    inv_path = HERE / "private-runtime-inventory.json"
    if not inv_path.is_file():
        raise BundleValidationError(f"missing_runtime_inventory:{inv_path}")
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    release_prefix = "backend/vps/opt-assisthub/intelligence-production/releases/30b6e21b3c940165/"
    compatible = [
        name
        for name in inventory.get("operations_compatible_files", [])
        if name.startswith(release_prefix)
    ]
    if len(compatible) != 64 or any(Path(name).suffix not in {".py", ".sql", ".txt"} for name in compatible):
        raise BundleValidationError("portable_vps_inventory_mismatch")
    return frozenset(base | {name.removeprefix("backend/") for name in compatible})


PORTABLE_VPS_FILES: frozenset[str] = load_portable_vps_files()


def normalize_member_path(raw: str) -> str:
    """Validate and normalize a relative POSIX path, rejecting traversal or control chars."""
    if not isinstance(raw, str) or not raw or "\\" in raw:
        raise BundleValidationError(f"unsafe_path:{raw!r}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise BundleValidationError(f"control_char_in_path:{raw!r}")
    cleaned = raw.rstrip("/")
    if not cleaned:
        raise BundleValidationError(f"empty_path:{raw!r}")
    if cleaned.startswith("/") or cleaned.startswith("./"):
        raise BundleValidationError(f"non_canonical_or_absolute_path:{raw!r}")
    posix = PurePosixPath(cleaned)
    if posix.is_absolute() or posix.as_posix() != cleaned:
        raise BundleValidationError(f"path_traversal_or_non_normal:{raw!r}")
    if any(part in ("", ".", "..", ".git") for part in posix.parts):
        raise BundleValidationError(f"unsafe_path_component:{raw!r}")
    return cleaned


def _is_forbidden_secret_filename(name: str) -> bool:
    if name in SECRET_BASENAMES or name.endswith((".pem", ".key", ".p12")):
        return True
    return (name == ".env" or name.startswith(".env.")) and not name.endswith(ALLOWED_ENV_EXAMPLE_SUFFIXES)


def is_secret_or_ephemeral_path(norm: str) -> bool:
    """Return True if a normalized path is cache, private artifact, or secret material."""
    posix = PurePosixPath(norm)
    parts = posix.parts
    if any(part in EPHEMERAL_DIR_NAMES for part in parts):
        return True
    name = posix.name
    if name == ".DS_Store" or name in SECRET_BASENAMES:
        return True
    if name.endswith(SECRET_SUFFIXES):
        return True
    if (name == ".env" or name.startswith(".env.")) and not name.endswith(ALLOWED_ENV_EXAMPLE_SUFFIXES):
        return True
    if name == "live_prototype.py" or name == "C0_WIRING_NOTE.md":
        return True
    return False


def is_allowlisted_vps_path(raw_path: str) -> bool:
    """Return True iff ``raw_path`` belongs to the explicit VPS deployment allowlist."""
    try:
        norm = normalize_member_path(raw_path)
    except BundleValidationError:
        return False

    if is_secret_or_ephemeral_path(norm):
        return False
    if norm in EXCLUDED_EXACT_PATHS or any(norm.startswith(px) for px in EXCLUDED_PREFIXES):
        return False
    if norm in PORTABLE_VPS_FILES:
        return True
    if norm.startswith("vps/"):
        return False
    if norm in ALLOWLISTED_EXACT_PATHS:
        return True
    if not norm.startswith(ALLOWLISTED_TREE_PREFIXES):
        return False
    if any(norm.startswith(px) for px in ALLOWLISTED_TEST_PREFIXES):
        return True

    posix = PurePosixPath(norm)
    name = posix.name
    if "tests" in posix.parts or name.startswith("test_") or name.endswith((".test.mjs", ".test.js", ".test.ts")):
        return False
    return True


def _is_placeholder_literal(value: str) -> bool:
    if value.startswith(("${", "{{", "<", "os.environ", "process.env")):
        return True
    if re.fullmatch(
        r"(?i)(?:example|test|fake|fixture|dummy|sample|synthetic|your|replace|changeme|redacted|placeholder)(?:[-_ :a-z0-9./${}<>]*)",
        value,
    ):
        return True
    return bool(re.fullmatch(r"[Xx*._-]+", value))


def scan_file_bytes(rel_path: str, data: bytes) -> None:
    """Fail closed if file bytes contain developer home path leaks or credential literals."""
    if b"\x00" in data[:4096]:
        # Binary media/archive blobs do not undergo text regex scanning.
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return

    for match in _DEV_HOME_RE.finditer(text):
        kind, owner = match.group(1), match.group(2)
        allowed = ALLOWED_MAC_HOME_OWNERS if kind == "Users" else ALLOWED_LINUX_HOME_OWNERS
        if owner not in allowed:
            raise BundleValidationError(f"developer_home_path_leak:{rel_path}:/{kind}/{owner}")

    win_match = _WIN_HOME_RE.search(text)
    if win_match:
        raise BundleValidationError(f"developer_home_path_leak:{rel_path}:{win_match.group(0)}")

    if _PRIVATE_KEY_RE.search(text):
        raise BundleValidationError(f"credential_literal_private_key:{rel_path}")

    token_match = _TOKEN_RE.search(text)
    if token_match:
        raise BundleValidationError(f"credential_literal_token:{rel_path}")

    reviewed = REVIEWED_SYNTHETIC_LITERALS.get(rel_path, frozenset())

    for db_match in _DB_URI_RE.finditer(text):
        pw = db_match.group(2)
        if not _is_placeholder_literal(pw) and pw not in reviewed:
            raise BundleValidationError(f"credential_literal_db_uri:{rel_path}")

    for bearer_match in _BEARER_RE.finditer(text):
        val = bearer_match.group(1)
        if not _is_placeholder_literal(val) and val not in reviewed:
            raise BundleValidationError(f"credential_literal_bearer:{rel_path}")

    for assign_match in _ASSIGNMENT_RE.finditer(text):
        val = assign_match.group(2)
        if not _is_placeholder_literal(val) and val not in reviewed:
            raise BundleValidationError(f"credential_literal_assignment:{rel_path}")


def _git_command(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "LC_ALL": "C",
        }
    )
    return subprocess.run(
        ["git", "-c", "protocol.allow=never", "--no-optional-locks", "-C", str(repo_root), *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def resolve_and_verify_git_head(repo_root: Path, expected_sha: str | None) -> str:
    """Resolve git HEAD commit SHA and fail closed on mismatch or dirty allowlisted paths."""
    git_dir = repo_root / ".git"
    if not git_dir.exists():
        if expected_sha:
            raise BundleValidationError(f"git_repo_missing_for_expected_sha:{repo_root}")
        return "UNKNOWN"

    head_proc = _git_command(repo_root, ["rev-parse", "--verify", "HEAD^{commit}"])
    head_sha = head_proc.stdout.strip()
    if head_proc.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        if expected_sha:
            raise BundleValidationError("git_head_unresolvable")
        return "UNKNOWN"

    if expected_sha is not None:
        if expected_sha.strip() != head_sha:
            raise BundleValidationError(f"expected_sha_mismatch:{expected_sha.strip()}!={head_sha}")
        # Fail closed on untracked/dirty injections inside vps/ or secret/env files in runtime roots.
        status_proc = _git_command(repo_root, ["status", "--porcelain", "-z"])
        if status_proc.returncode != 0:
            raise BundleValidationError("git_status_failed")
        for entry in status_proc.stdout.split("\0"):
            if not entry:
                continue
            rel = entry[3:].split(" -> ")[-1]
            if rel.startswith("vps/") and rel not in PORTABLE_VPS_FILES:
                raise BundleValidationError(f"dirty_non_allowlisted_injection:{rel}")
            if rel.startswith(ALLOWLISTED_TREE_PREFIXES) and not rel.startswith("deploy/org_sync/"):
                posix = PurePosixPath(rel)
                if "tests" not in posix.parts and _is_forbidden_secret_filename(posix.name):
                    raise BundleValidationError(f"dirty_secret_file_injection:{rel}")

    return head_sha


def _check_required_coverage(paths: Iterable[str]) -> None:
    path_set = set(paths)
    for root_prefix in REQUIRED_ROOTS:
        prefix = root_prefix.rstrip("/") + "/"
        if not any(p.startswith(prefix) for p in path_set):
            raise BundleValidationError(f"missing_required_root:{root_prefix}")
    for anchor in REQUIRED_ANCHOR_FILES:
        if anchor not in path_set:
            raise BundleValidationError(f"missing_required_file:{anchor}")


class BundleEntry(NamedTuple):
    rel_path: str
    disk_path: Path
    mode: int
    data: bytes
    sha256: str


def collect_allowlisted_entries(repo_root: Path) -> list[BundleEntry]:
    """Walk candidate roots safely (no symlinks), enforce allowlist & byte scans."""
    walk_roots = ("adapters", "core", "deploy", "attendance", "ops", "sre", ".github", "vps")
    entries: list[BundleEntry] = []
    seen: set[str] = set()

    for root_name in walk_roots:
        root_dir = repo_root / root_name
        if root_dir.is_symlink():
            if root_name in ("adapters", "core", "deploy", "attendance", "ops", "sre"):
                raise BundleValidationError(f"symlink_root:{root_name}")
            continue
        if not root_dir.is_dir():
            continue

        for cur_dir, dirs, files in os.walk(root_dir, topdown=True, followlinks=False):
            cur_path = Path(cur_dir)
            kept_dirs: list[str] = []
            for d_name in sorted(dirs):
                d_path = cur_path / d_name
                rel_d = d_path.relative_to(repo_root).as_posix()
                if d_name in EPHEMERAL_DIR_NAMES or rel_d.startswith(EXCLUDED_PREFIXES):
                    continue
                if d_path.is_symlink():
                    # Existing repo symlinks under non-allowlisted vps snapshots are skipped;
                    # symlinks inside active VPS runtime roots must fail closed.
                    if rel_d.startswith("vps/") and rel_d not in PORTABLE_VPS_FILES:
                        continue
                    raise BundleValidationError(f"symlink_in_source:{rel_d}")
                kept_dirs.append(d_name)
            dirs[:] = kept_dirs

            for f_name in sorted(files):
                f_path = cur_path / f_name
                rel_f = f_path.relative_to(repo_root).as_posix()
                if f_path.is_symlink():
                    if rel_f.startswith("vps/") and rel_f not in PORTABLE_VPS_FILES:
                        continue
                    if not is_allowlisted_vps_path(rel_f):
                        continue
                    raise BundleValidationError(f"symlink_in_source:{rel_f}")
                if not f_path.is_file() or not stat.S_ISREG(f_path.stat().st_mode):
                    continue
                if (
                    rel_f.startswith(ALLOWLISTED_TREE_PREFIXES)
                    and not rel_f.startswith("deploy/org_sync/")
                    and "tests" not in PurePosixPath(rel_f).parts
                    and _is_forbidden_secret_filename(f_name)
                ):
                    raise BundleValidationError(f"secret_or_env_file_in_candidate_tree:{rel_f}")
                if not is_allowlisted_vps_path(rel_f):
                    continue
                if rel_f in seen:
                    raise BundleValidationError(f"duplicate_entry:{rel_f}")
                seen.add(rel_f)
                data = f_path.read_bytes()
                scan_file_bytes(rel_f, data)
                mode = 0o755 if (f_path.stat().st_mode & 0o111) else 0o644
                entries.append(
                    BundleEntry(
                        rel_path=rel_f,
                        disk_path=f_path,
                        mode=mode,
                        data=data,
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                )

    entries.sort(key=lambda item: item.rel_path)
    _check_required_coverage(item.rel_path for item in entries)
    return entries


def write_deterministic_tarball(entries: list[BundleEntry], output_path: Path) -> str:
    """Write a deterministic gzipped tarball (mtime=0, uid=0, gid=0) and return its sha256."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.name}.tmp-{os.getpid()}")
    try:
        with tmp_path.open("wb") as raw_out:
            with gzip.GzipFile(filename="", fileobj=raw_out, mode="wb", mtime=0) as gz_out:
                with tarfile.open(fileobj=gz_out, mode="w", format=tarfile.PAX_FORMAT) as tar:
                    for item in entries:
                        info = tarfile.TarInfo(name=item.rel_path)
                        info.size = len(item.data)
                        info.mode = item.mode
                        info.mtime = 0
                        info.uid = 0
                        info.gid = 0
                        info.uname = "root"
                        info.gname = "root"
                        info.type = tarfile.REGTYPE
                        tar.addfile(info, io.BytesIO(item.data))
        os.replace(tmp_path, output_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return hashlib.sha256(output_path.read_bytes()).hexdigest()


def verify_tarball(tar_path: Path) -> dict[str, object]:
    """Verify an existing tarball against allowlist, traversal, symlink, and byte rules."""
    if tar_path.is_symlink() or not tar_path.is_file():
        raise BundleValidationError(f"missing_or_symlink_tarball:{tar_path}")

    seen_files: dict[str, tuple[str, int]] = {}
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar.getmembers():
            raw_name = member.name
            if member.issym() or member.islnk():
                raise BundleValidationError(f"tar_symlink_rejected:{raw_name}")
            norm = normalize_member_path(raw_name)
            if member.isdir():
                if norm.startswith(EXCLUDED_PREFIXES):
                    raise BundleValidationError(f"non_allowlisted_tar_dir:{norm}")
                continue
            if not member.isfile():
                raise BundleValidationError(f"non_regular_tar_member:{norm}")
            if norm in seen_files:
                raise BundleValidationError(f"duplicate_tar_member:{norm}")
            if not is_allowlisted_vps_path(norm):
                raise BundleValidationError(f"non_allowlisted_tar_member:{norm}")
            stream = tar.extractfile(member)
            if stream is None:
                raise BundleValidationError(f"unreadable_tar_member:{norm}")
            data = stream.read()
            scan_file_bytes(norm, data)
            seen_files[norm] = (hashlib.sha256(data).hexdigest(), len(data))

    _check_required_coverage(seen_files.keys())
    return {
        "schema": MANIFEST_SCHEMA,
        "bundle_sha256": hashlib.sha256(tar_path.read_bytes()).hexdigest(),
        "file_count": len(seen_files),
        "total_bytes": sum(sz for _, sz in seen_files.values()),
        "files": [
            {"path": path, "sha256": sha, "bytes": sz}
            for path, (sha, sz) in sorted(seen_files.items())
        ],
    }


def build_bundle(
    *,
    repo_root: Path,
    output_path: Path,
    manifest_out: Path | None = None,
    expected_sha: str | None = None,
) -> dict[str, object]:
    """Build, self-verify, and optionally emit manifest JSON for a VPS deploy tarball."""
    root = repo_root.resolve()
    candidate_sha = resolve_and_verify_git_head(root, expected_sha)
    entries = collect_allowlisted_entries(root)
    bundle_sha256 = write_deterministic_tarball(entries, output_path)
    verified = verify_tarball(output_path)
    if verified["bundle_sha256"] != bundle_sha256:
        raise BundleValidationError("tarball_post_write_digest_mismatch")

    manifest = {
        "schema": MANIFEST_SCHEMA,
        "candidate_sha": candidate_sha,
        "bundle_sha256": bundle_sha256,
        "file_count": len(entries),
        "total_bytes": sum(len(item.data) for item in entries),
        "files": [
            {"path": item.rel_path, "sha256": item.sha256, "bytes": len(item.data)}
            for item in entries
        ],
    }
    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build or verify an allowlisted VPS deploy tarball (RET09).")
    parser.add_argument("--repo-root", default=".", help="Path to source repository root (default: .)")
    parser.add_argument("--output", help="Destination .tar.gz path when building a bundle")
    parser.add_argument("--manifest-out", help="Optional JSON manifest output path")
    parser.add_argument("--expected-sha", help="Optional pinned git HEAD commit SHA")
    parser.add_argument("--verify-tar", help="Validate an existing .tar.gz tarball against the allowlist")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.verify_tar:
            result = verify_tarball(Path(args.verify_tar))
            print(json.dumps({"ok": True, "file_count": result["file_count"], "bundle_sha256": result["bundle_sha256"]}))
            return 0
        if not args.output:
            raise BundleValidationError("missing_required_flag:--output or --verify-tar")
        manifest = build_bundle(
            repo_root=Path(args.repo_root),
            output_path=Path(args.output),
            manifest_out=Path(args.manifest_out) if args.manifest_out else None,
            expected_sha=args.expected_sha,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "candidate_sha": manifest["candidate_sha"],
                    "file_count": manifest["file_count"],
                    "total_bytes": manifest["total_bytes"],
                    "bundle_sha256": manifest["bundle_sha256"],
                }
            )
        )
        return 0
    except BundleValidationError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
