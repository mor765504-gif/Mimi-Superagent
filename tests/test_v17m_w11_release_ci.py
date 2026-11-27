"""V17M-W11 Release CI Audit, Workflow Command Extraction, Paired-Repo Verifier,
Platform/Prerequisite Honesty, and 11-25 Workflow Failure Classification Tests.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
AUDIT_TOOL = REPO_ROOT / "tools" / "public_release" / "v17m_ci_audit.py"


def _load_audit_module():
    spec = importlib.util.spec_from_file_location("v17m_ci_audit", AUDIT_TOOL)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


audit = _load_audit_module()


def _assert_valid_receipt(tc: unittest.TestCase, receipt: dict) -> None:
    for key in audit.RECEIPT_REQUIRED_KEYS:
        tc.assertIn(key, receipt, f"Missing required receipt key: {key}")
    tc.assertIn(receipt["status"], audit.VALID_STATUSES)
    tc.assertIsInstance(receipt["command"], str)
    tc.assertTrue(len(receipt["command"]) > 0)
    tc.assertIsInstance(receipt["platform"], str)
    if receipt["status"] == "PASS":
        tc.assertEqual(receipt["exit"], 0)
        tc.assertIsNone(receipt["blocker_class"])
    elif receipt["status"] == "NOT_RUN":
        tc.assertIsNone(receipt["exit"])
        tc.assertIsNotNone(receipt["blocker_class"])
    else:
        tc.assertIsNotNone(receipt["blocker_class"])


class TestV17MW11WorkflowAudit(unittest.TestCase):
    def test_real_canonical_workflows_parse_and_extract_exact_commands(self) -> None:
        report = audit.audit_workflows(REPO_ROOT, host_platform="darwin-arm64")
        self.assertTrue(report["ok"], report["errors"])
        _assert_valid_receipt(self, report["receipt"])
        self.assertEqual(report["receipt"]["status"], "PASS")
        self.assertEqual(set(report["source_workflows"]), set(audit.SOURCE_WORKFLOW_NAMES))

        # 1. convergence-tests.yml
        conv = report["source_workflows"]["convergence-tests.yml"]
        self.assertEqual(set(conv["jobs"]), {"required", "engineering"})
        self.assertIn(".github/scripts/ci_checkout_verify.py", conv["summary"]["python_scripts"])
        self.assertIn(".github/scripts/run_required_tests.py", conv["summary"]["python_scripts"])
        self.assertIn(".github/scripts/test_run_required_tests.py", conv["summary"]["python_scripts"])
        self.assertIn(".github/scripts/test_ci_doc_route.py", conv["summary"]["python_scripts"])
        self.assertIn("adapters/secretary_school/tests/trusted_probe_fixture.py", conv["summary"]["python_scripts"])
        self.assertIn("core/tests/test_ui26_native_turn_transport.py", conv["summary"]["pytest_targets"])
        self.assertIn("core/tests/test_ui26_owned_socket_recovery.py", conv["summary"]["pytest_targets"])
        self.assertEqual(
            conv["summary"]["external_checkouts"],
            [
                {
                    "repository": "NousResearch/hermes-agent",
                    "ref": audit.PINNED_HERMES_COMMIT,
                    "path": ".local/hermes-core-ci",
                }
            ],
        )

        # 2. mimi-product.yml
        prod = report["source_workflows"]["mimi-product.yml"]
        self.assertEqual(set(prod["jobs"]), {"product"})
        self.assertEqual(
            prod["summary"]["unittest_suites"],
            [
                "test_superagent.py",
                "test_public_release.py",
                "test_release_export_closure.py",
                "test_release_mac.py",
            ],
        )
        self.assertIn("tools/superagent.py", prod["summary"]["python_scripts"])
        self.assertIn("tools/smoke_fixture.py", prod["summary"]["python_scripts"])
        self.assertIn("requirements-convergence.txt", prod["summary"]["requirement_files"])

        # 3. public-extract.yml (exact 12 embedded PublicExtractTests methods)
        pe = report["source_workflows"]["public-extract.yml"]
        self.assertEqual(set(pe["jobs"]), {"finite-offline-cli"})
        self.assertEqual(len(pe["summary"]["embedded_test_ids"]), 12)
        self.assertTrue(
            all(
                tid.startswith("deploy.mimi_cli.tests.test_public_extract.PublicExtractTests.test_")
                for tid in pe["summary"]["embedded_test_ids"]
            )
        )
        self.assertIn("adapters/secretary_school/ci-requirements.lock", pe["summary"]["requirement_files"])
        self.assertTrue(pe["jobs"]["finite-offline-cli"]["applicability"]["applicable_on_host"])

        # 4. installed-student.yml (exact 5 embedded InstalledStudentTests methods; NOT_RUN on darwin-arm64)
        ist = report["source_workflows"]["installed-student.yml"]
        self.assertEqual(set(ist["jobs"]), {"installed-linux"})
        self.assertEqual(len(ist["summary"]["embedded_test_ids"]), 5)
        self.assertTrue(
            all(
                tid.startswith("deploy.mimi_cli.tests.test_installed_student.InstalledStudentTests.test_")
                for tid in ist["summary"]["embedded_test_ids"]
            )
        )
        ist_app = ist["jobs"]["installed-linux"]["applicability"]
        self.assertFalse(ist_app["applicable_on_host"])
        self.assertTrue(ist_app["strict_linux_x64_only"])
        self.assertEqual(ist_app["blocker_class"], "PLATFORM_LINUX_X64_REQUIRED")

        # Applicable on linux-x64
        linux_report = audit.audit_workflows(REPO_ROOT, host_platform="linux-x64")
        self.assertTrue(
            linux_report["source_workflows"]["installed-student.yml"]["jobs"]["installed-linux"]["applicability"][
                "applicable_on_host"
            ]
        )

    def test_workflow_audit_rejects_missing_referenced_script_or_test_method(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w11-wf-tamper-") as tmp:
            root = Path(tmp).resolve()
            wf_dir = root / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            for wf_name in audit.SOURCE_WORKFLOW_NAMES:
                wf_src = REPO_ROOT / ".github" / "workflows" / wf_name
                if not wf_src.is_file():
                    wf_src = REPO_ROOT / "backend" / ".github" / "workflows" / wf_name
                shutil.copy2(wf_src, wf_dir / wf_name)

            # Without the referenced scripts/tests in `root`, audit must fail closed
            res = audit.audit_workflows(root, host_platform="darwin-arm64")
            self.assertFalse(res["ok"])
            self.assertEqual(res["receipt"]["status"], "FAIL")
            self.assertEqual(res["receipt"]["blocker_class"], "WORKFLOW_TARGET_MISSING")
            _assert_valid_receipt(self, res["receipt"])


class TestV17MW11PairedRepoVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="w11-pair-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.src = self.base / "canonical-source"
        self.paired = self.base / "paired-release"
        self.source_sha = "71662538bc6368b42fa486ea05ffdc983f2e9d60"
        self._build_synthetic_dual_repos()

    def _put(self, root: Path, rel: str, content: bytes | str, *, executable: bool = False) -> Path:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        target.write_bytes(data)
        target.chmod(0o755 if executable else 0o644)
        return target

    def _build_synthetic_dual_repos(self) -> None:
        # 1. Populate canonical source files across all mapped domains + private canonical-only trees
        canonical_product_files = {
            "core/assisthub_core/__init__.py": "# core init\n",
            "core/assisthub_core/store.py": "SCHEMA_VERSION = 42\n",
            "adapters/plugin_gateway/gateway.py": "class UnifiedPluginGateway: pass\n",
            "deploy/mimi_cli/__main__.py": "def main(): return 0\n",
            "attendance/moodle/lean_spool.mjs": "export const spool = true;\n",
            "engineering/parallel_control/store.py": "# parallel control\n",
            "runtime/plugin-host/package-lock.json": '{"lockfileVersion": 3}\n',
            "frontend/index.html": "<!doctype html><title>Mimi</title>\n",
            "frontend/web/shell/main.js": "export const boot = true;\n",
            "mac/Mimi.swift": "import Foundation\n",
            "mac/build.sh": "#!/bin/sh\necho build\n",
            "tools/superagent.py": "#!/usr/bin/env python3\nprint('ok')\n",
            "tools/smoke_fixture.py": "#!/usr/bin/env python3\nprint('smoke')\n",
            "requirements-convergence.txt": "PyYAML==6.0.2\n",
            "tests/test_public_release.py": "import unittest\n",
            "tests/test_domain_unit.py": "import unittest\n",
            ".github/scripts/run_required_tests.py": "print('required')\n",
            "docs/architecture/LEAN_CORE.md": "# Lean Core\n",
        }
        for rel, body in canonical_product_files.items():
            is_exec = rel.endswith(".sh") or rel in ("tools/superagent.py", "tools/smoke_fixture.py")
            self._put(self.src, rel, body, executable=is_exec)
            mapped = audit.map_canonical_to_paired_path(rel)
            assert mapped is not None
            self._put(self.paired, mapped, body, executable=is_exec)

        # Populate all 12 excluded canonical source paths in canonical source ONLY (omitted from paired)
        for excl in audit.EXPECTED_EXCLUDED_SOURCE_PATHS:
            self._put(self.src, excl, f"excluded canonical content: {excl}\n")

        # Populate private canonical-only directories in canonical source ONLY
        self._put(self.src, "incoming/snapshot.json", '{"snapshot": true}\n')
        self._put(self.src, "research/paper.md", "# Private research\n")
        self._put(self.src, "projects/other/README.md", "# Other project\n")
        self._put(self.src, "materials/note.txt", "private material\n")
        self._put(self.src, "tools/repository_consolidation/repositories.json", "{}\n")

        # Populate canonical originals of the 6 documentation overlays, and distinct overlay text in paired
        for ov in audit.EXPECTED_DOCUMENTATION_OVERLAYS:
            src_equiv = ov[len("backend/") :] if ov.startswith("backend/") else ov
            self._put(self.src, src_equiv, f"# Canonical version of {src_equiv}\n")
            self._put(self.paired, ov, f"# Paired release overlay snapshot for {ov}\n")

        # Entry files & independent release assets in paired
        for entry in (".gitignore", "AGENTS.md", "README.md"):
            self._put(self.src, entry, f"canonical {entry}\n")
            self._put(self.paired, entry, f"paired root {entry}\n")
            self._put(self.paired, f"backend/{entry}", f"paired backend {entry}\n")
        self._put(self.paired, "LICENSE", "Proprietary / All rights reserved.\n")
        self._put(self.paired, "docs/SOURCE-PROMOTION.md", "# Source promotion\n")
        self._put(self.paired, "tools/verify_sources.py", "#!/usr/bin/env python3\nprint('verified')\n", executable=True)
        self._put(self.paired, "tests/test_import_sources.py", "import unittest\n")

        # Write the 3 paired workflows (`context-governance.yml`, `execution-gateway.yml`, `paired-source.yml`)
        self._put(
            self.paired,
            ".github/workflows/context-governance.yml",
            textwrap.dedent(
                f"""
                name: Context and approved skills
                on:
                  pull_request:
                permissions:
                  contents: read
                jobs:
                  regression:
                    runs-on: ubuntu-latest
                    steps:
                      - uses: actions/checkout@v4
                      - uses: actions/checkout@v4
                        with:
                          repository: NousResearch/hermes-agent
                          ref: {audit.PINNED_HERMES_COMMIT}
                          path: _hermes
                      - run: python -m pytest -q backend/core/tests/test_context.py
                """
            ).strip()
            + "\n",
        )
        self._put(
            self.paired,
            ".github/workflows/execution-gateway.yml",
            textwrap.dedent(
                f"""
                name: Execution gateway
                on:
                  pull_request:
                permissions:
                  contents: read
                jobs:
                  regression:
                    strategy:
                      matrix:
                        include:
                          - os: ubuntu-latest
                            python: '3.11'
                          - os: macos-latest
                            python: '3.13'
                    runs-on: ${{{{ matrix.os }}}}
                    steps:
                      - uses: actions/checkout@v4
                      - uses: actions/checkout@v4
                        with:
                          repository: NousResearch/hermes-agent
                          ref: {audit.PINNED_HERMES_COMMIT}
                          path: _hermes
                      - run: python -m pytest -q backend/deploy/mimi_cli/tests/test_public_extract.py
                """
            ).strip()
            + "\n",
        )
        self._put(
            self.paired,
            ".github/workflows/paired-source.yml",
            textwrap.dedent(
                """
                name: Paired source checks
                on:
                  push:
                    branches: [main]
                  pull_request:
                permissions:
                  contents: read
                jobs:
                  paired-source:
                    runs-on: ubuntu-latest
                    steps:
                      - uses: actions/checkout@v4
                      - run: python tools/verify_sources.py
                      - run: python -m unittest discover -s tests -p 'test_*.py' -v
                      - run: python tools/superagent.py check
                      - run: python tools/smoke_fixture.py
                """
            ).strip()
            + "\n",
        )

        # Write paired `sources.lock.json`
        lock_doc = {
            "format_version": 1,
            "sources": {
                "backend": {"repo": "https://github.com/example/backend.git", "ref": "a" * 40, "tree": "b" * 40},
                "frontend": {"repo": "https://github.com/example/frontend.git", "ref": "c" * 40, "tree": "d" * 40},
            },
            "release_mapping": {
                "repository": "example/canonical",
                "source_commit": self.source_sha,
                "layout": "paired",
                "visibility": "private",
                "path_mapping": dict(audit.EXPECTED_PAIRED_PATH_MAPPING),
                "excluded_source_paths": list(audit.EXPECTED_EXCLUDED_SOURCE_PATHS),
                "documentation_overlays": list(audit.EXPECTED_DOCUMENTATION_OVERLAYS),
            },
        }
        self._put(self.paired, "sources.lock.json", json.dumps(lock_doc, indent=2) + "\n")

    def test_positive_paired_checkout_passes_all_parity_and_governance_checks(self) -> None:
        res = audit.verify_paired_checkout(
            self.src,
            self.paired,
            expected_source_sha=self.source_sha,
            host_platform="darwin-arm64",
        )
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["verified_identical_files"], 16)
        self.assertEqual(res["verified_overlay_files"], 6)
        _assert_valid_receipt(self, res["receipt"])
        self.assertEqual(res["receipt"]["status"], "PASS")
        self.assertEqual(audit.compute_pairing_delta(self.src, self.paired)["added"], [])
        self.assertEqual(audit.compute_pairing_delta(self.src, self.paired)["modified"], [])
        self.assertEqual(audit.compute_pairing_delta(self.src, self.paired)["deleted"], [])

    def test_tampered_mapped_file_sha256_and_mode_are_rejected(self) -> None:
        target = self.paired / "backend" / "core" / "assisthub_core" / "store.py"
        original = target.read_bytes()
        target.write_bytes(original + b"# tampered byte\n")

        res = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res["ok"])
        self.assertEqual(res["receipt"]["status"], "FAIL")
        self.assertEqual(res["receipt"]["blocker_class"], "PAIRED_SHA256_MISMATCH")
        self.assertEqual(len(res["sha256_mismatches"]), 1)
        self.assertEqual(res["sha256_mismatches"][0]["paired_path"], "backend/core/assisthub_core/store.py")
        _assert_valid_receipt(self, res["receipt"])

        # Restore content, tamper executable mode bit
        target.write_bytes(original)
        script = self.paired / "mac" / "build.sh"
        script.chmod(0o644)
        res_mode = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_mode["ok"])
        self.assertEqual(res_mode["receipt"]["blocker_class"], "PAIRED_SHA256_MISMATCH")
        self.assertEqual(len(res_mode["mode_mismatches"]), 1)

    def test_missing_mapped_file_and_unexpected_injected_file_are_rejected(self) -> None:
        gw = self.paired / "backend" / "adapters" / "plugin_gateway" / "gateway.py"
        gw_bytes = gw.read_bytes()
        gw.unlink()
        res_missing = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["receipt"]["blocker_class"], "PAIRED_MAPPED_FILE_MISSING")
        self.assertIn("backend/adapters/plugin_gateway/gateway.py", res_missing["missing_paired_files"])

        gw.write_bytes(gw_bytes)
        rogue = self._put(self.paired, "backend/core/rogue_injected.py", "ROGUE = 1\n")
        res_rogue = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_rogue["ok"])
        self.assertEqual(res_rogue["receipt"]["blocker_class"], "PAIRED_UNEXPECTED_FILE")
        self.assertIn("backend/core/rogue_injected.py", res_rogue["unexpected_paired_files"])
        rogue.unlink()

    def test_12_exclusions_and_private_trees_tamper_rejected(self) -> None:
        # Case A: Leak one of the 12 excluded paths into paired/backend/docs/...
        leaked = self._put(
            self.paired,
            "backend/" + audit.EXPECTED_EXCLUDED_SOURCE_PATHS[0],
            "{}\n",
        )
        res_leak = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_leak["ok"])
        self.assertEqual(res_leak["receipt"]["blocker_class"], "PAIRED_EXCLUSION_VIOLATION")
        self.assertIn("backend/" + audit.EXPECTED_EXCLUDED_SOURCE_PATHS[0], res_leak["leaked_excluded_paths"])
        leaked.unlink()

        # Case B: Leak `incoming/` snapshot into paired tree
        leaked_inc = self._put(self.paired, "backend/incoming/leaked.txt", "leak\n")
        res_inc = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_inc["ok"])
        self.assertEqual(res_inc["receipt"]["blocker_class"], "PAIRED_EXCLUSION_VIOLATION")
        self.assertIn("backend/incoming/leaked.txt", res_inc["leaked_private_paths"])
        leaked_inc.unlink()

        # Case C: Tamper `sources.lock.json` to have 11 exclusions instead of 12
        lock_file = self.paired / "sources.lock.json"
        orig_lock = lock_file.read_text(encoding="utf-8")
        doc = json.loads(orig_lock)
        doc["release_mapping"]["excluded_source_paths"] = list(audit.EXPECTED_EXCLUDED_SOURCE_PATHS[:11])
        lock_file.write_text(json.dumps(doc), encoding="utf-8")
        res_lock = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_lock["ok"])
        self.assertEqual(res_lock["receipt"]["blocker_class"], "PAIRED_LOCK_INVALID")
        lock_file.write_text(orig_lock, encoding="utf-8")

    def test_6_documentation_overlays_and_workflows_tamper_rejected(self) -> None:
        # Delete one of the 6 documentation overlays
        ov_path = self.paired / "backend" / "docs" / "program" / "NEXT.md"
        orig_ov = ov_path.read_bytes()
        ov_path.unlink()
        res_ov = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_ov["ok"])
        self.assertEqual(res_ov["receipt"]["blocker_class"], "PAIRED_OVERLAY_INVALID")
        ov_path.write_bytes(orig_ov)

        # Delete one of the 3 paired workflows
        wf_path = self.paired / ".github" / "workflows" / "execution-gateway.yml"
        orig_wf = wf_path.read_bytes()
        wf_path.unlink()
        res_wf = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_wf["ok"])
        self.assertEqual(res_wf["receipt"]["blocker_class"], "PAIRED_WORKFLOW_INVALID")
        wf_path.write_bytes(orig_wf)

        # Mismatched expected_source_sha
        res_sha = audit.verify_paired_checkout(self.src, self.paired, expected_source_sha="f" * 40)
        self.assertFalse(res_sha["ok"])
        self.assertEqual(res_sha["receipt"]["blocker_class"], "PAIRED_LOCK_INVALID")

    def test_compute_pairing_delta_tracks_added_modified_and_deleted_files(self) -> None:
        self._put(self.src, "adapters/personal_migration/scanner.py", "def scan(): return []\n")
        self._put(self.src, "core/assisthub_core/store.py", "SCHEMA_VERSION = 43\n")
        self._put(self.paired, "backend/core/obsolete_module.py", "# obsolete\n")

        delta = audit.compute_pairing_delta(self.src, self.paired)
        self.assertEqual([x["paired_path"] for x in delta["added"]], ["backend/adapters/personal_migration/scanner.py"])
        self.assertEqual([x["paired_path"] for x in delta["modified"]], ["backend/core/assisthub_core/store.py"])
        self.assertEqual(delta["deleted"], ["backend/core/obsolete_module.py"])

    def test_preserved_vps_symlinks_and_private_prefix_symlinks_handled_fail_closed(self) -> None:
        # Unmapped private source symlinks must be skipped cleanly
        priv_link = self.src / "projects" / "asli-video-pipeline" / "CLAUDE.md"
        priv_link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink("../AGENTS.md", priv_link)

        # Allowed VPS snapshot symlink preserved identically across source & paired passes
        vps_rel = "vps/opt-assisthub/intelligence-production/current"
        src_vps = self.src / vps_rel
        paired_vps = self.paired / "backend" / vps_rel
        src_vps.parent.mkdir(parents=True, exist_ok=True)
        paired_vps.parent.mkdir(parents=True, exist_ok=True)
        os.symlink("/opt/assisthub/intelligence-production/releases/59b4a96bda207155", src_vps)
        os.symlink("/opt/assisthub/intelligence-production/releases/59b4a96bda207155", paired_vps)

        res_ok = audit.verify_paired_checkout(self.src, self.paired)
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertEqual(res_ok["symlink_violations"], [])

        # Missing paired VPS symlink fails closed
        paired_vps.unlink()
        res_missing = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_missing["ok"])
        self.assertEqual(res_missing["receipt"]["blocker_class"], "PAIRED_MAPPED_FILE_MISSING")

        # Tampered VPS symlink target fails closed
        os.symlink("/opt/assisthub/intelligence-production/releases/wrong", paired_vps)
        res_tamper = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_tamper["ok"])
        self.assertEqual(res_tamper["receipt"]["blocker_class"], "PAIRED_SHA256_MISMATCH")

        # Arbitrary symlink inside mapped paths still fails closed as PAIRED_SYMLINK_VIOLATION
        os.unlink(paired_vps)
        os.symlink("/opt/assisthub/intelligence-production/releases/59b4a96bda207155", paired_vps)
        bad_link = self.paired / "backend" / "adapters" / "evil_link"
        bad_link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink("/etc/passwd", bad_link)
        res_evil = audit.verify_paired_checkout(self.src, self.paired)
        self.assertFalse(res_evil["ok"])
        self.assertEqual(res_evil["receipt"]["blocker_class"], "PAIRED_SYMLINK_VIOLATION")


class TestV17MW11PrereqsAnd1125Audit(unittest.TestCase):
    def test_honest_darwin_arm64_prereq_probes_and_secret_non_disclosure(self) -> None:
        synthetic_secret = "SYNTHETIC_NEVER_ECHO_" + ("9" * 24)
        fake_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "DEEPSEEK_API_KEY": "",
            "MIMI_LIVE_OAUTH_TEST_ACCOUNT": "",
        }
        probe = audit.probe_platform_and_prerequisites(
            REPO_ROOT,
            environ=fake_env,
            sys_platform="Darwin",
            machine="arm64",
            run_fn=lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", "Cannot connect to Docker daemon"),
        )
        self.assertEqual(probe["platform"], "darwin-arm64")
        for r in probe["receipts"].values():
            _assert_valid_receipt(self, r)

        self.assertEqual(probe["receipts"]["P19_linux_clean_build"]["status"], "NOT_RUN")
        self.assertEqual(
            probe["receipts"]["P19_linux_clean_build"]["blocker_class"],
            "ENV_BLOCKER_LINUX_SERVER_UNAVAILABLE",
        )
        self.assertEqual(probe["receipts"]["P11_live_oauth"]["status"], "UNVERIFIED")
        self.assertEqual(probe["receipts"]["P11_live_oauth"]["blocker_class"], "EXTERNAL_UNAVAILABLE_OAUTH")
        self.assertEqual(probe["receipts"]["P17_paid_model_api"]["status"], "UNVERIFIED")
        self.assertEqual(
            probe["receipts"]["P17_paid_model_api"]["blocker_class"],
            "EXTERNAL_UNAVAILABLE_PAID_API_KEY",
        )

        # Even when a key is present in env, its value MUST NEVER appear in receipt JSON
        env_with_key = dict(fake_env, DEEPSEEK_API_KEY=synthetic_secret)
        probe_with_key = audit.probe_platform_and_prerequisites(
            REPO_ROOT,
            environ=env_with_key,
            sys_platform="Darwin",
            machine="arm64",
            run_fn=lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, "", ""),
        )
        serialized = json.dumps(probe_with_key)
        self.assertNotIn(synthetic_secret, serialized)
        self.assertEqual(probe_with_key["receipts"]["P17_paid_model_api"]["status"], "UNVERIFIED")

    def test_1125_ci_job_classifier_distinguishes_billing_annotation_vs_unknown_empty_steps(self) -> None:
        sha_1125 = "8225a72744ce1d6a79a55505433ec2a887a04544"
        empty_job = {
            "id": 139134803048,
            "name": "required",
            "status": "completed",
            "conclusion": "failure",
            "runner_name": "",
            "steps": [],
        }

        # Empty steps WITHOUT annotations/logs MUST NOT guess billing or runner fault
        r_unknown = audit.classify_ci_job_observation(empty_job, annotations=[], log_text="", sha=sha_1125)
        _assert_valid_receipt(self, r_unknown)
        self.assertEqual(r_unknown["status"], "UNVERIFIED")
        self.assertEqual(r_unknown["blocker_class"], "INSUFFICIENT_EVIDENCE_EMPTY_STEPS")
        self.assertIsNone(r_unknown["suspected_class"])

        # Real 2026-11-25 check-run annotation proves GitHub billing/spending limit block
        billing_annotations = [
            {
                "annotation_level": "failure",
                "message": (
                    "The job was not started because recent account payments have failed "
                    "or your spending limit needs to be increased. Please check the 'Billing & plans' section in your settings"
                ),
            }
        ]
        r_billing = audit.classify_ci_job_observation(
            empty_job,
            annotations=billing_annotations,
            log_text="<Error><Code>BlobNotFound</Code></Error>",
            sha=sha_1125,
        )
        _assert_valid_receipt(self, r_billing)
        self.assertEqual(r_billing["status"], "UNVERIFIED")
        self.assertEqual(r_billing["blocker_class"], "GITHUB_BILLING_OR_SPENDING_LIMIT")
        self.assertEqual(r_billing["suspected_class"], "ENVIRONMENT")

    def test_clean_release_pythonpath_strips_hermes_source_entries(self) -> None:
        dirty = os.pathsep.join(
            [
                "/tmp/hermes-c07501ec",
                "/tmp/_hermes",
                "/custom/keep-lib",
            ]
        )
        cleaned = audit.build_clean_release_pythonpath(REPO_ROOT, ambient_pythonpath=dirty)
        parts = cleaned.split(os.pathsep)
        self.assertFalse(any("hermes" in p for p in parts), parts)
        self.assertIn("/custom/keep-lib", parts)
        self.assertEqual(
            parts[:4],
            [
                str(REPO_ROOT.resolve()),
                str((REPO_ROOT / "core").resolve()),
                str((REPO_ROOT / "frontend").resolve()),
                str((REPO_ROOT / "tests").resolve()),
            ],
        )

    def test_cli_workflows_and_prereqs_subcommands_emit_valid_json_receipts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w11-cli-out-") as tmp:
            out_file = Path(tmp) / "wf-audit.json"
            proc = subprocess.run(
                [sys.executable, "-B", str(AUDIT_TOOL), "workflows", "--source-root", str(REPO_ROOT), "--output", str(out_file)],
                cwd=REPO_ROOT,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(out_file.is_file())
            parsed = json.loads(out_file.read_text(encoding="utf-8"))
            _assert_valid_receipt(self, parsed["receipt"])


class TestV17RW07CiAuditExtensions(unittest.TestCase):
    def _write_file(self, root: Path, rel: str, text: str) -> Path:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def test_convergence_workflow_enforces_moodle_npm_ci_and_parse5_lock(self) -> None:
        real_report = audit.audit_workflows(REPO_ROOT, host_platform="darwin-arm64")
        self.assertTrue(real_report["ok"], real_report["errors"])
        conv_npm = real_report["source_workflows"]["convergence-tests.yml"]["summary"]["npm_commands"]
        self.assertTrue(
            any(cmd.startswith("npm ci") and "--prefix attendance/moodle" in cmd for cmd in conv_npm),
            conv_npm,
        )

        # Tampered convergence-tests.yml without attendance/moodle npm ci or without parse5 lock must fail closed
        with tempfile.TemporaryDirectory(prefix="w07-moodle-wf-") as tmp:
            root = Path(tmp).resolve()
            self._write_file(
                root,
                "attendance/moodle/package.json",
                json.dumps({"name": "moodle-test", "dependencies": {"parse5": "8.0.1"}}) + "\n",
            )
            self._write_file(
                root,
                "attendance/moodle/package-lock.json",
                json.dumps({"lockfileVersion": 3, "packages": {"node_modules/parse5": {"version": "8.0.1"}}}) + "\n",
            )
            wf_no_npm = self._write_file(
                root,
                ".github/workflows/convergence-tests.yml",
                textwrap.dedent(
                    """
                    name: Convergence
                    on:
                      pull_request:
                    jobs:
                      required:
                        runs-on: ubuntu-latest
                        steps:
                          - run: echo "omitted moodle npm ci"
                    """
                ).strip()
                + "\n",
            )
            parsed_no_npm = audit.parse_workflow_file(wf_no_npm, host_platform="darwin-arm64")
            missing_no_npm = audit.verify_workflow_targets_on_disk(root, parsed_no_npm)
            self.assertIn("moodle_npm_ci_missing", {m["kind"] for m in missing_no_npm})

            # Restore `npm ci --prefix attendance/moodle`, then strip `parse5` from package-lock.json
            wf_with_npm = self._write_file(
                root,
                ".github/workflows/convergence-tests.yml",
                textwrap.dedent(
                    """
                    name: Convergence
                    on:
                      pull_request:
                    jobs:
                      required:
                        runs-on: ubuntu-latest
                        steps:
                          - run: npm ci --ignore-scripts --no-audit --no-fund --prefix attendance/moodle
                    """
                ).strip()
                + "\n",
            )
            parsed_with_npm = audit.parse_workflow_file(wf_with_npm, host_platform="darwin-arm64")
            self.assertEqual(audit.verify_workflow_targets_on_disk(root, parsed_with_npm), [])

            self._write_file(
                root,
                "attendance/moodle/package-lock.json",
                json.dumps({"lockfileVersion": 3, "packages": {}}) + "\n",
            )
            missing_parse5 = audit.verify_workflow_targets_on_disk(root, parsed_with_npm)
            self.assertIn("moodle_parse5_lock_missing", {m["kind"] for m in missing_parse5})

    def test_payload_closure_enforces_mimi_media_evidence_search_evidence_and_runners(self) -> None:
        with tempfile.TemporaryDirectory(prefix="w07-payload-closure-") as tmp:
            root = Path(tmp).resolve()
            # Populate all required targets and a supervisor importing engineering.parallel_control.runners
            for req_rel in audit.REQUIRED_PAYLOAD_CLOSURE_TARGETS:
                body = "# module\n" if req_rel.endswith(".py") else "name: mimi_media_evidence\n"
                if req_rel == "deploy/hermes/plugins/mimi_media_evidence/__init__.py":
                    body = "from adapters.search_evidence import ref_binding\n"
                self._write_file(root, req_rel, body)
            self._write_file(root, "engineering/parallel_control/__init__.py", "")
            self._write_file(
                root,
                "engineering/parallel_control/supervisor.py",
                "from engineering.parallel_control.runners import RunnerBinding\n",
            )
            self._write_file(
                root,
                "deploy/mimi_cli/mimi_product_runtime.py",
                "def start():\n    for plugin in ('mimi_media_evidence',):\n        pass\n",
            )

            # 1) Incomplete payload.py omitting mimi_media_evidence, search_evidence & runners.py -> FAIL
            self._write_file(
                root,
                "deploy/mimi_cli/payload.py",
                textwrap.dedent(
                    """
                    CLI_FILES = ('mimi_product_runtime.py', 'payload.py')
                    PLUGIN_FILES = ()
                    DISTRIBUTION_FILES = (
                        'engineering/parallel_control/__init__.py',
                        'engineering/parallel_control/supervisor.py',
                    )
                    """
                ).strip()
                + "\n",
            )
            bad = audit.audit_payload_closure(root, host_platform="darwin-arm64")
            self.assertFalse(bad["ok"])
            _assert_valid_receipt(self, bad["receipt"])
            self.assertEqual(bad["receipt"]["status"], "FAIL")
            self.assertEqual(bad["receipt"]["blocker_class"], "PAYLOAD_CLOSURE_INCOMPLETE")
            self.assertIn("deploy/hermes/plugins/mimi_media_evidence/__init__.py", bad["missing_required_paths"])
            self.assertIn("adapters/search_evidence/mcp_server.py", bad["missing_required_paths"])
            self.assertIn("engineering/parallel_control/runners.py", bad["missing_required_paths"])
            self.assertTrue(
                any(
                    imp["imported_module"] == "engineering.parallel_control.runners"
                    for imp in bad["missing_top_level_imports"]
                )
            )

            # 2) Complete payload.py shipping all required targets & top-level imports -> PASS (including CLI)
            complete_dist = list(audit.REQUIRED_PAYLOAD_CLOSURE_TARGETS) + [
                "engineering/parallel_control/__init__.py",
                "engineering/parallel_control/supervisor.py",
            ]
            self._write_file(
                root,
                "deploy/mimi_cli/payload.py",
                f"CLI_FILES = ('mimi_product_runtime.py', 'payload.py')\n"
                f"PLUGIN_FILES = ()\n"
                f"DISTRIBUTION_FILES = {tuple(sorted(set(complete_dist)))!r}\n",
            )
            good = audit.audit_payload_closure(root, host_platform="darwin-arm64")
            self.assertTrue(good["ok"], good)
            _assert_valid_receipt(self, good["receipt"])
            self.assertEqual(good["receipt"]["status"], "PASS")

            out_json = root / "closure-out.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(AUDIT_TOOL),
                    "payload-closure",
                    "--source-root",
                    str(root),
                    "--output",
                    str(out_json),
                ],
                cwd=REPO_ROOT,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out_json.unlink()

    def test_paired_repo_parity_for_media_search_and_runners_and_canonical_symlink_hygiene(self) -> None:
        # Verify canonical mapping covers mimi_media_evidence, search_evidence & runners.py
        for rel in (
            "deploy/hermes/plugins/mimi_media_evidence/__init__.py",
            "adapters/search_evidence/mcp_server.py",
            "engineering/parallel_control/runners.py",
        ):
            self.assertEqual(audit.map_canonical_to_paired_path(rel), f"backend/{rel}")

        # Verify temporary_frontend_backend_link cleans up on normal exit AND on exception,
        # and that audit_canonical_symlink_hygiene rejects stale frontend/.local/backend links.
        with tempfile.TemporaryDirectory(prefix="w07-symlink-hygiene-") as tmp:
            root = Path(tmp).resolve()
            (root / "core" / "assisthub_core").mkdir(parents=True)
            (root / "frontend").mkdir(parents=True)

            self.assertTrue(audit.audit_canonical_symlink_hygiene(root)["ok"])

            with self.assertRaises(RuntimeError):
                with audit.temporary_frontend_backend_link(root) as link:
                    self.assertTrue(link.is_symlink())
                    leaked = audit.audit_canonical_symlink_hygiene(root)
                    self.assertFalse(leaked["ok"])
                    self.assertEqual(leaked["violations"], ["frontend/.local/backend"])
                    raise RuntimeError("simulated test failure")

            # After exception exit, temporary symlink and created .local dir are completely gone!
            self.assertFalse((root / "frontend" / ".local" / "backend").exists())
            self.assertFalse((root / "frontend" / ".local" / "backend").is_symlink())
            self.assertFalse((root / "frontend" / ".local").exists())
            self.assertTrue(audit.audit_canonical_symlink_hygiene(root)["ok"])

            # Pre-existing user file at frontend/.local/backend is preserved and never overwritten
            user_file = self._write_file(root, "frontend/.local/backend", "keep-user-file\n")
            with self.assertRaises(ValueError):
                with audit.temporary_frontend_backend_link(root):
                    pass
            self.assertEqual(user_file.read_text(encoding="utf-8"), "keep-user-file\n")
            shutil.rmtree(root / "frontend" / ".local")

        # Verify real REPO_ROOT canonical worktree has clean symlink hygiene
        self.assertTrue(audit.audit_canonical_symlink_hygiene(REPO_ROOT)["ok"])


if __name__ == "__main__":
    unittest.main()
