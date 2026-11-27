"""V17M-W11 Clean Temp-Root Packaging, macOS Bundle & Extracted CLI
Install -> Upgrade -> Rollback -> Uninstall -> Restore Roundtrip Tests.

Verifies:
1. Full isolated `--root` roundtrip exercising real macOS `.app` bundle build/codesign/install/upgrade/rollback/uninstall
   AND extracted 686-file payload CLI install -> Core seed/backup -> `update --synthetic-core` -> failed-update rollback ->
   plugin v1/v2/rollback/remove -> inventory-bound `uninstall` -> offline `restore` -> clean re-install.
2. Strict destination guards refusing `~/Library/Application Support/Mimi RC`, `~/Library/Application Support/Mimi`,
   `~/Library/LaunchAgents`, `/Applications`, repository checkouts, and symlinked roots before touching disk.
3. Distribution artifact completeness (SBOM, `THIRD_PARTY_NOTICES.md`, `COMPATIBILITY_MATRIX.json`, `package-lock.json`)
   and privacy scan on `tools/public_release/v17m_ci_audit.py`.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[3]
AUDIT_TOOL = REPO_ROOT / "tools" / "public_release" / "v17m_ci_audit.py"


def _load_audit_module():
    spec = importlib.util.spec_from_file_location("v17m_w11_pkg_audit", AUDIT_TOOL)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


audit = _load_audit_module()


class TestV17MW11TempRootPackagingRoundtrip(unittest.TestCase):
    def test_01_forbidden_and_unsafe_smoke_roots_fail_closed_without_writes(self) -> None:
        home = Path.home()
        forbidden_targets = [
            home / "Library" / "Application Support" / "Mimi RC",
            home / "Library" / "Application Support" / "Mimi RC" / "sub",
            home / "Library" / "Application Support" / "Mimi",
            home / "Library" / "LaunchAgents" / "mimi-test",
            Path("/Applications/Mimi.app"),
            REPO_ROOT / "inside-checkout-smoke",
            Path("relative/smoke-root"),
        ]
        before_guard = audit._snapshot_untouched_guard()
        for bad_root in forbidden_targets:
            with self.subTest(bad_root=str(bad_root)):
                res = audit.run_temp_root_packaging_smoke(
                    bad_root,
                    source_root=REPO_ROOT,
                    compile_swift=False,
                )
                self.assertFalse(res["ok"], res)
                self.assertEqual(res["receipt"]["status"], "FAIL")
                self.assertEqual(res["receipt"]["blocker_class"], "UNSAFE_SMOKE_ROOT")
                for key in audit.RECEIPT_REQUIRED_KEYS:
                    self.assertIn(key, res["receipt"])

        # Symlinked root must also fail closed
        tmp_parent = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()
        with tempfile.TemporaryDirectory(prefix="w11-sym-", dir=tmp_parent) as tmp:
            base = Path(tmp).resolve()
            real_dir = base / "real"
            real_dir.mkdir()
            sym_dir = base / "link"
            sym_dir.symlink_to(real_dir, target_is_directory=True)
            sym_res = audit.run_temp_root_packaging_smoke(
                sym_dir / "nested",
                source_root=REPO_ROOT,
                compile_swift=False,
            )
            self.assertFalse(sym_res["ok"])
            self.assertEqual(sym_res["receipt"]["blocker_class"], "UNSAFE_SMOKE_ROOT")

        self.assertEqual(audit._snapshot_untouched_guard(), before_guard)

    def test_02_clean_temp_root_macos_bundle_and_extracted_cli_full_roundtrip(self) -> None:
        tmp_parent = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()
        before_guard = audit._snapshot_untouched_guard()

        with tempfile.TemporaryDirectory(prefix="w11r-", dir=tmp_parent) as tmp:
            smoke_root = Path(tmp).resolve() / "s"
            out_json = Path(tmp).resolve() / "packaging-receipt.json"

            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(AUDIT_TOOL),
                    "packaging-smoke",
                    "--root",
                    str(smoke_root),
                    "--source-root",
                    str(REPO_ROOT),
                    "--output",
                    str(out_json),
                ],
                cwd=REPO_ROOT,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(report["ok"], report)

            receipt = report["receipt"]
            for key in audit.RECEIPT_REQUIRED_KEYS:
                self.assertIn(key, receipt)
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["exit"], 0)
            self.assertIsNone(receipt["blocker_class"])

            mac_details = report["details"]["macos_bundle"]
            if sys.platform == "darwin":
                self.assertTrue(mac_details["swift_compiled"])
            self.assertTrue(mac_details["v1_installed"])
            self.assertTrue(mac_details["v2_upgraded"])
            self.assertTrue(mac_details["failed_swap_recovered"])
            self.assertTrue(mac_details["rolled_back_to_v1"])
            self.assertTrue(mac_details["uninstalled_preserving_user_data"])

            cli_details = report["details"]["extracted_cli"]
            self.assertGreaterEqual(cli_details["extracted_file_count"], 686)
            self.assertTrue(cli_details["installed"])
            self.assertTrue(cli_details["updated_synthetic_core"])
            self.assertTrue(cli_details["failed_update_rolled_back"])
            self.assertTrue(cli_details["plugin_roundtrip_v1_v2_v1_removed"])
            self.assertTrue(cli_details["uninstalled_preserving_db"])
            self.assertTrue(cli_details["restored_offline_readback"])
            self.assertTrue(cli_details["reinstalled_cleanly"])
            self.assertTrue(report["details"]["untouched_system_paths_verified"])

            # Verify SBOM, THIRD_PARTY_NOTICES, COMPATIBILITY_MATRIX, and package-lock in extracted artifact
            extracted = smoke_root / "extracted"
            for rel in (
                "runtime/plugin-host/package-lock.json",
                "runtime/plugin-host/THIRD_PARTY_NOTICES.md",
                "runtime/plugin-host/packaging/sbom.cdx.json",
                "runtime/plugin-host/packaging/COMPATIBILITY_MATRIX.json",
            ):
                extracted_file = extracted / rel
                self.assertTrue(extracted_file.is_file(), f"Missing packaging metadata in extracted payload: {rel}")
                self.assertEqual(
                    hashlib.sha256(extracted_file.read_bytes()).hexdigest(),
                    hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest(),
                )

        # Confirm zero side effects on `~/Library/Application Support/Mimi RC` and LaunchAgents
        self.assertEqual(audit._snapshot_untouched_guard(), before_guard)

    def test_03_w11_deliverables_contain_zero_private_home_or_secret_literals(self) -> None:
        w11_files = (
            REPO_ROOT / "tools" / "public_release" / "v17m_ci_audit.py",
            REPO_ROOT / "tests" / "test_v17m_w11_release_ci.py",
            REPO_ROOT / "deploy" / "mimi_cli" / "tests" / "test_v17m_w11_packaging.py",
        )
        rules = (
            ("developer_home_path", re.compile(rb"/Users/[A-Za-z0-9_.-]+/")),
            ("private_key", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
            (
                "credential_token",
                re.compile(
                    rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,})\b"
                ),
            ),
        )
        violations: list[tuple[str, str]] = []
        for path in w11_files:
            self.assertTrue(path.is_file(), f"Missing W11 deliverable: {path}")
            raw = path.read_bytes()
            for name, rx in rules:
                if rx.search(raw):
                    violations.append((path.relative_to(REPO_ROOT).as_posix(), name))
        self.assertEqual(violations, [], f"Privacy violations in W11 files: {violations}")


if __name__ == "__main__":
    unittest.main()
