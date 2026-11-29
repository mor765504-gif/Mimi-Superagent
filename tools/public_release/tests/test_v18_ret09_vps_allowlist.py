"""RET09 tests for deterministic VPS deploy bundle allowlist and fail-closed checks."""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
BUILDER_SCRIPT = REPO_ROOT / "tools" / "public_release" / "build_vps_deploy_bundle.py"
DISPOSITION_JSON = (
    REPO_ROOT / "docs" / "history" / "retirement-20261129" / "VPS_INVENTORY_DISPOSITION.json"
)


def _run_builder(*args: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BUILDER_SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def _create_minimal_candidate_repo(root: Path, *, init_git: bool = False) -> str | None:
    files = {
        "adapters/__init__.py": b"",
        "core/__init__.py": b"",
        "core/assisthub_core/server.py": b"def ok():\n    return True\n",
        "deploy/gha/RUN": b"mimi-vnext-deploy\n",
        "deploy/gha/mimi-vnext-deploy.sh": b"#!/usr/bin/env bash\nexit 0\n",
        "deploy/hermes/wecom_cards.py": b"def parse_button_key(k):\n    return k\n",
        "attendance/moodle/Dockerfile": b"FROM node:22-alpine\n",
        "attendance/moodle/entrypoint.sh": b"#!/bin/sh\nexit 0\n",
        ".github/scripts/ci_job_checkout.py": b"def identity(p):\n    return [0, 0, 0]\n",
        "ops/README.md": b"# ops\n",
        "sre/README.md": b"# sre\n",
    }
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    if not init_git:
        return None
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    subprocess.run(["git", "init"], cwd=root, env=env, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Fixture"], cwd=root, env=env, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "fixture@example.invalid"], cwd=root, env=env, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=root, env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, env=env, check=True, capture_output=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, env=env, text=True).strip()


def _clone_tar_with_extra(src_tar: Path, dst_tar: Path, extra: tuple[tarfile.TarInfo, bytes] | None = None, *, drop_name: str | None = None, replace_content: tuple[str, bytes] | None = None) -> None:
    with tarfile.open(src_tar, "r:gz") as zin:
        with dst_tar.open("wb") as raw_out:
            with gzip.GzipFile(filename="", fileobj=raw_out, mode="wb", mtime=0) as gz_out:
                with tarfile.open(fileobj=gz_out, mode="w", format=tarfile.PAX_FORMAT) as zout:
                    for member in zin.getmembers():
                        if drop_name and member.name == drop_name:
                            continue
                        data = zin.extractfile(member).read() if member.isfile() else b""
                        if replace_content and member.name == replace_content[0]:
                            data = replace_content[1]
                            member = tarfile.TarInfo(name=member.name)
                            member.size = len(data)
                            member.mode = 0o644
                        zout.addfile(member, io.BytesIO(data) if member.isfile() else None)
                    if extra is not None:
                        info, payload = extra
                        zout.addfile(info, io.BytesIO(payload) if info.isfile() else None)


class Ret09VpsAllowlistTests(unittest.TestCase):
    def test_real_repo_build_unpack_manifest_and_disposition(self) -> None:
        head_sha = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], text=True
        ).strip()
        with tempfile.TemporaryDirectory(prefix="v18-ret09-") as tmp:
            base = Path(tmp)
            tar_one = base / "src-1.tgz"
            tar_two = base / "src-2.tgz"
            manifest_path = base / "src-manifest.json"

            proc1 = _run_builder(
                "--repo-root",
                str(REPO_ROOT),
                "--output",
                str(tar_one),
                "--manifest-out",
                str(manifest_path),
                "--expected-sha",
                head_sha,
            )
            self.assertEqual(proc1.returncode, 0, proc1.stderr)

            proc2 = _run_builder(
                "--repo-root",
                str(REPO_ROOT),
                "--output",
                str(tar_two),
                "--expected-sha",
                head_sha,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            self.assertEqual(tar_one.read_bytes(), tar_two.read_bytes())

            verify_proc = _run_builder("--verify-tar", str(tar_one))
            self.assertEqual(verify_proc.returncode, 0, verify_proc.stderr)

            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], "v18-ret09-vps-bundle-manifest/1")
            self.assertEqual(manifest["candidate_sha"], head_sha)
            self.assertEqual(
                manifest["bundle_sha256"],
                hashlib.sha256(tar_one.read_bytes()).hexdigest(),
            )
            self.assertEqual(manifest["file_count"], len(manifest["files"]))
            self.assertGreater(manifest["file_count"], 100)

            unpack_dir = base / "unpacked"
            unpack_dir.mkdir()
            with tarfile.open(tar_one, "r:gz") as tar:
                tar.extractall(unpack_dir, filter="data")

            unpacked_files = sorted(
                p.relative_to(unpack_dir).as_posix()
                for p in unpack_dir.rglob("*")
                if p.is_file()
            )
            manifest_paths = [entry["path"] for entry in manifest["files"]]
            self.assertEqual(unpacked_files, manifest_paths)

            total_bytes = 0
            for entry in manifest["files"]:
                rel = entry["path"]
                raw = (unpack_dir / rel).read_bytes()
                self.assertEqual(len(raw), entry["bytes"], rel)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"], rel)
                total_bytes += len(raw)
            self.assertEqual(total_bytes, manifest["total_bytes"])

            forbidden_prefixes = (
                "incoming/",
                "projects/",
                "research/",
                "materials/",
                "vps/opt-assisthub/intelligence-v2/",
                "vps/opt-assisthub/intelligence-eval/",
                "vps/database/",
                "vps/systemd/",
                "deploy/org_sync/",
                "frontend/",
                "mac/",
                "docs/",
                ".git/",
            )
            for rel in manifest_paths:
                for prefix in forbidden_prefixes:
                    self.assertFalse(rel.startswith(prefix), f"Forbidden path leaked: {rel}")
                self.assertNotIn("__pycache__", rel)
                self.assertNotIn(".pytest_cache", rel)
                self.assertFalse(rel.endswith(".pyc"))

            self.assertIn("vps/opt-assisthub/app/assisthub_api.py", manifest_paths)
            self.assertIn("vps/opt-assisthub/collector/collector.mjs", manifest_paths)
            self.assertIn(".github/scripts/ci_job_checkout.py", manifest_paths)

        self.assertTrue(DISPOSITION_JSON.is_file())
        disposition = json.loads(DISPOSITION_JSON.read_text(encoding="utf-8"))
        self.assertEqual(disposition["schema"], "v18-ret09-vps-inventory-disposition/1")
        self.assertEqual(disposition["summary"]["regular_file_count"], 594)
        self.assertEqual(disposition["summary"]["portable_vps_file_count"], 72)
        self.assertEqual(disposition["summary"]["excluded_from_vps_deploy_tarball_file_count"], 522)

    def test_negative_missing_required_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v18-ret09-miss-") as tmp:
            base = Path(tmp)
            repo = base / "repo"
            _create_minimal_candidate_repo(repo)
            valid_tar = base / "valid.tgz"
            self.assertEqual(_run_builder("--repo-root", str(repo), "--output", str(valid_tar)).returncode, 0)

            (repo / "core" / "assisthub_core" / "server.py").unlink()
            bad_build = _run_builder("--repo-root", str(repo), "--output", str(base / "bad.tgz"))
            self.assertNotEqual(bad_build.returncode, 0)
            self.assertIn("missing_required_file", bad_build.stderr)

            mutated_tar = base / "missing-anchor.tgz"
            _clone_tar_with_extra(valid_tar, mutated_tar, drop_name="deploy/gha/RUN")
            bad_verify = _run_builder("--verify-tar", str(mutated_tar))
            self.assertNotEqual(bad_verify.returncode, 0)
            self.assertIn("missing_required_file", bad_verify.stderr)

    def test_negative_injected_non_allowlisted_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v18-ret09-inj-") as tmp:
            base = Path(tmp)
            repo = base / "repo"
            head_sha = _create_minimal_candidate_repo(repo, init_git=True)
            assert head_sha is not None
            valid_tar = base / "valid.tgz"
            self.assertEqual(
                _run_builder(
                    "--repo-root", str(repo), "--output", str(valid_tar), "--expected-sha", head_sha
                ).returncode,
                0,
            )

            # (b1) Injected non-allowlisted file inside tarball
            bad_tar = base / "injected.tgz"
            payload = b"private leak\n"
            info = tarfile.TarInfo(name="incoming/leaked.txt")
            info.size = len(payload)
            info.mode = 0o644
            _clone_tar_with_extra(valid_tar, bad_tar, extra=(info, payload))
            verify_bad = _run_builder("--verify-tar", str(bad_tar))
            self.assertNotEqual(verify_bad.returncode, 0)
            self.assertIn("non_allowlisted_tar_member", verify_bad.stderr)

            # (b2) Injected non-allowlisted snapshot file in candidate tree
            extra_vps = repo / "vps" / "opt-assisthub" / "intelligence-v2" / "injected.py"
            extra_vps.parent.mkdir(parents=True, exist_ok=True)
            extra_vps.write_text("SECRET = 1\n", encoding="utf-8")
            build_bad = _run_builder(
                "--repo-root", str(repo), "--output", str(base / "out2.tgz"), "--expected-sha", head_sha
            )
            self.assertNotEqual(build_bad.returncode, 0)
            self.assertIn("dirty_non_allowlisted_injection", build_bad.stderr)

    def test_negative_wrong_expected_sha(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v18-ret09-sha-") as tmp:
            out = Path(tmp) / "out.tgz"
            proc = _run_builder(
                "--repo-root",
                str(REPO_ROOT),
                "--output",
                str(out),
                "--expected-sha",
                "0" * 40,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("expected_sha_mismatch", proc.stderr)
            self.assertFalse(out.exists())

    def test_negative_symlink_and_traversal_entries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v18-ret09-sym-") as tmp:
            base = Path(tmp)
            repo = base / "repo"
            _create_minimal_candidate_repo(repo)
            valid_tar = base / "valid.tgz"
            self.assertEqual(_run_builder("--repo-root", str(repo), "--output", str(valid_tar)).returncode, 0)

            # Symlink in candidate tree
            (repo / "adapters" / "bad_link.py").symlink_to("/etc/passwd")
            sym_build = _run_builder("--repo-root", str(repo), "--output", str(base / "sym-build.tgz"))
            self.assertNotEqual(sym_build.returncode, 0)
            self.assertIn("symlink_in_source", sym_build.stderr)

            # Symlink in tarball
            sym_tar = base / "sym.tgz"
            sym_info = tarfile.TarInfo(name="adapters/evil_link.py")
            sym_info.type = tarfile.SYMTYPE
            sym_info.linkname = "/etc/passwd"
            _clone_tar_with_extra(valid_tar, sym_tar, extra=(sym_info, b""))
            sym_verify = _run_builder("--verify-tar", str(sym_tar))
            self.assertNotEqual(sym_verify.returncode, 0)
            self.assertIn("tar_symlink_rejected", sym_verify.stderr)

            # Traversal in tarball
            trav_tar = base / "trav.tgz"
            payload = b"pwn\n"
            trav_info = tarfile.TarInfo(name="../outside.txt")
            trav_info.size = len(payload)
            trav_info.mode = 0o644
            _clone_tar_with_extra(valid_tar, trav_tar, extra=(trav_info, payload))
            trav_verify = _run_builder("--verify-tar", str(trav_tar))
            self.assertNotEqual(trav_verify.returncode, 0)

    def test_negative_leaked_credential_and_home_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="v18-ret09-leak-") as tmp:
            base = Path(tmp)
            repo = base / "repo"
            _create_minimal_candidate_repo(repo)
            valid_tar = base / "valid.tgz"
            self.assertEqual(_run_builder("--repo-root", str(repo), "--output", str(valid_tar)).returncode, 0)

            # Developer home path leak in candidate tree
            leak_file = repo / "core" / "assisthub_core" / "leak.py"
            leak_file.write_text('PATH = "/Users/' + 'alice/Dev/secret"\n', encoding="utf-8")
            home_proc = _run_builder("--repo-root", str(repo), "--output", str(base / "home.tgz"))
            self.assertNotEqual(home_proc.returncode, 0)
            self.assertIn("developer_home_path_leak", home_proc.stderr)
            leak_file.unlink()

            # Credential literal in candidate tree
            cred_file = repo / "core" / "assisthub_core" / "cred.py"
            cred_file.write_text('API_TOKEN = "' + "sk-" + 'liveunit0123456789abcdef"\n', encoding="utf-8")
            cred_proc = _run_builder("--repo-root", str(repo), "--output", str(base / "cred.tgz"))
            self.assertNotEqual(cred_proc.returncode, 0)
            self.assertIn("credential_literal_token", cred_proc.stderr)
            cred_file.unlink()

            # Private key literal inside tarball
            key_tar = base / "key.tgz"
            pem_bytes = b"KEY = '-----BEGIN " + b"PRIVATE KEY-----'\n"
            _clone_tar_with_extra(
                valid_tar,
                key_tar,
                replace_content=("ops/README.md", pem_bytes),
            )
            key_verify = _run_builder("--verify-tar", str(key_tar))
            self.assertNotEqual(key_verify.returncode, 0)
            self.assertIn("credential_literal_private_key", key_verify.stderr)


if __name__ == "__main__":
    unittest.main()
