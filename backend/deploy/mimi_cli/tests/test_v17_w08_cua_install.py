"""VNext17 W08 / Seam-4 Cua Driver installer, diagnostics, permissions, and lifecycle tests."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy.mimi_cli import cua_driver_bundle as cua
from deploy.mimi_cli import doctor, install as mimi_install, uninstall as mimi_uninstall, update as mimi_update

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_fake_cua_script(
    version: str,
    *,
    include_contract_flags: bool = True,
    accessibility: bool = False,
    screen_recording: bool = False,
) -> str:
    subcommands = [
        {"name": "mcp", "args": [{"name": "--socket"}, {"name": "--grant"}] if include_contract_flags else []},
        {
            "name": "serve",
            "args": [
                {"name": "--socket"},
                {"name": "--permission-mode"},
                {"name": "--capability-manifest"},
                {"name": "--approve-capability-manifest"},
                {"name": "--embedded"},
            ] if include_contract_flags else [],
        },
        {"name": "stop", "args": [{"name": "--socket"}] if include_contract_flags else []},
    ]
    manifest = {
        "schema_version": "1",
        "binary_version": version,
        "mcp_invocation": {"command": "cua-driver", "args": ["mcp"]},
        "subcommands": subcommands,
    }
    perms = {
        "accessibility": accessibility,
        "screen_recording": screen_recording,
        "screen_recording_capturable": screen_recording,
        "source": {"attribution": "com.trycua.driver"},
    }
    doc = {
        "ok": True,
        "build": {"version": version},
        "probes": [{"label": "binary", "status": "ok", "message": f"cua-driver {version}"}],
    }
    return (
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"MANIFEST = {json.dumps(manifest)!r}\n"
        f"PERMS = {json.dumps(perms)!r}\n"
        f"DOC = {json.dumps(doc)!r}\n"
        "args = sys.argv[1:]\n"
        "if args == ['--version']:\n"
        f"    print('cua-driver {version}')\n"
        "elif args == ['manifest']:\n"
        "    print(MANIFEST)\n"
        "elif args[:3] == ['permissions', 'status', '--json']:\n"
        "    print(PERMS)\n"
        "elif args[:2] == ['doctor', '--json']:\n"
        "    print(DOC)\n"
        "elif args[:1] == ['stop']:\n"
        "    print('stopped')\n"
        "else:\n"
        "    sys.exit(0)\n"
    )


def _build_synthetic_cua_tarball(
    dest_dir: Path,
    *,
    version: str = "0.62.1",
    include_contract_flags: bool = True,
    accessibility: bool = False,
    screen_recording: bool = False,
    darwin_layout: bool = True,
) -> tuple[Path, str]:
    archive = dest_dir / f"cua-driver-rs-{version}.tar.gz"
    script_bytes = _make_fake_cua_script(
        version,
        include_contract_flags=include_contract_flags,
        accessibility=accessibility,
        screen_recording=screen_recording,
    ).encode("utf-8")
    root_prefix = f"cua-driver-rs-{version}-darwin-universal" if darwin_layout else f"cua-driver-rs-{version}-linux"
    with tarfile.open(archive, "w:gz") as tf:
        def add_bytes(name: str, data: bytes, mode: int = 0o644) -> None:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))

        if darwin_layout:
            add_bytes(f"{root_prefix}/CuaDriver.app/Contents/MacOS/cua-driver", script_bytes, 0o755)
            add_bytes(
                f"{root_prefix}/CuaDriver.app/Contents/Info.plist",
                b"<plist><dict><key>CFBundleIdentifier</key><string>com.trycua.driver</string></dict></plist>\n",
                0o644,
            )
            add_bytes(f"{root_prefix}/cua-driver", script_bytes, 0o755)
        else:
            add_bytes(f"{root_prefix}/cua-driver", script_bytes, 0o755)
        add_bytes(f"{root_prefix}/LICENSE", b"MIT License\nCopyright (c) 2025 Cua AI, Inc.\n", 0o644)
        add_bytes(f"{root_prefix}/THIRD_PARTY_NOTICES.md", b"# Third-party notices\n", 0o644)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    return archive, digest


class CuaDriverBundleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mimi-w08-cua-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.mimi_home = self.root / "mimi-home"
        self.mimi_home.mkdir(mode=0o700)
        self.runtime_root = self.mimi_home / "runtime"
        self.runtime_root.mkdir(mode=0o700)
        self.archives = self.root / "archives"
        self.archives.mkdir(mode=0o700)

    def test_inventory_declares_pinned_version_mit_license_and_honest_platform_matrix(self):
        inv = cua.dependency_inventory()
        self.assertEqual(inv["pinned_version"], "0.62.1")
        self.assertEqual(inv["pinned_tag"], "cua-driver-rs-v0.62.1")
        self.assertEqual(inv["license"], "MIT")
        self.assertEqual(inv["macos_bundle_id"], "com.trycua.driver")
        self.assertIn("darwin-arm64", inv["verified_platforms"])
        for untested in ("darwin-x86_64", "linux-arm64", "linux-x86_64", "windows-arm64", "windows-x86_64"):
            self.assertIn(untested, inv["declared_unverified_platforms"])
            self.assertEqual(inv["platform_assets"][untested]["support_tier"], "declared_unverified")
            self.assertRegex(inv["platform_assets"][untested]["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(len(inv["third_party_notices"]), 6)

    def test_reproduces_missing_driver_under_narrow_finder_path_and_resolves_after_install(self):
        narrow_env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(self.root / "empty-home")}
        before = cua.resolve_cua_driver(mimi_root=self.mimi_home, env=narrow_env, include_system_fallbacks=False)
        self.assertFalse(before["found"])
        self.assertEqual(before["source"], "not_found")

        archive, digest = _build_synthetic_cua_tarball(self.archives, version="0.62.1", darwin_layout=(sys.platform == "darwin"))
        installed = cua.install_bundle(
            self.runtime_root,
            archive_path=archive,
            version="0.62.1",
            expected_sha256=digest,
            allow_unsigned_test=True,
        )
        self.assertEqual(installed["state"], "installed")
        self.assertEqual(installed["version"], "0.62.1")
        self.assertTrue(Path(installed["binary"]).is_symlink())
        if sys.platform == "darwin":
            self.assertIn("CuaDriver.app/Contents/MacOS/cua-driver", installed["binary_realpath"])

        # Under narrow Finder PATH without manual user PATH changes, Mimi resolves the isolated driver.
        after = cua.resolve_cua_driver(mimi_root=self.mimi_home, env=narrow_env, include_system_fallbacks=False)
        self.assertTrue(after["found"])
        self.assertEqual(after["source"], "mimi_runtime_bin")
        self.assertEqual(after["binary"], str(self.runtime_root / "bin" / "cua-driver"))

        runtime_env = cua.build_runtime_env(self.mimi_home, base_env=narrow_env)
        self.assertEqual(runtime_env["HERMES_CUA_DRIVER_CMD"], str(self.runtime_root / "bin" / "cua-driver"))
        self.assertEqual(runtime_env["CUA_DRIVER_RS_TELEMETRY_ENABLED"], "0")
        self.assertIn(str(self.runtime_root / "bin"), runtime_env["PATH"].split(os.pathsep))

        # Broken explicit HERMES_CUA_DRIVER_CMD override must fail closed (never silently fall back).
        broken = cua.resolve_cua_driver(
            mimi_root=self.mimi_home,
            env={**narrow_env, "HERMES_CUA_DRIVER_CMD": str(self.root / "nonexistent-driver")},
        )
        self.assertFalse(broken["found"])
        self.assertTrue(broken["authoritative_override"])

    def test_sanitized_env_strips_provider_secrets_and_disables_telemetry(self):
        env = cua.sanitized_driver_env({
            "PATH": "/usr/bin:/bin",
            "DEEPSEEK_API_KEY": "sk-secret",
            "OPENAI_API_KEY": "sk-openai",
            "CUSTOM_BEARER": "tok-123",
            "LANG": "en_US.UTF-8",
        })
        self.assertNotIn("DEEPSEEK_API_KEY", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("CUSTOM_BEARER", env)
        self.assertEqual(env["CUA_DRIVER_RS_TELEMETRY_ENABLED"], "0")
        self.assertEqual(env["LANG"], "en_US.UTF-8")

    def test_rejects_sha256_mismatch_path_traversal_and_sub_0_20_contract(self):
        archive, _ = _build_synthetic_cua_tarball(self.archives, version="0.62.1", darwin_layout=(sys.platform == "darwin"))
        with self.assertRaisesRegex(ValueError, "cua_driver_archive_sha256_mismatch"):
            cua.install_bundle(
                self.runtime_root,
                archive_path=archive,
                expected_sha256="0" * 64,
                allow_unsigned_test=True,
            )

        # Path traversal archive must fail closed.
        bad_tar = self.archives / "traversal.tar.gz"
        with tarfile.open(bad_tar, "w:gz") as tf:
            info = tarfile.TarInfo(name="../escape.txt")
            info.size = 4
            tf.addfile(info, io.BytesIO(b"evil"))
        bad_sha = hashlib.sha256(bad_tar.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "archive_path_traversal_refused"):
            cua.install_bundle(
                self.runtime_root,
                archive_path=bad_tar,
                expected_sha256=bad_sha,
                allow_unsigned_test=True,
            )

        # Driver older than 0.20.0 must be rejected by contract gate.
        old_archive, old_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.19.9", darwin_layout=(sys.platform == "darwin")
        )
        with self.assertRaisesRegex(ValueError, "cua_driver_contract_failed: version_below_minimum"):
            cua.install_bundle(
                self.runtime_root,
                archive_path=old_archive,
                version="0.19.9",
                expected_sha256=old_sha,
                allow_unsigned_test=True,
            )

        # Driver missing required 0.20 contract flags must be rejected.
        broken_archive, broken_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.25.0", include_contract_flags=False, darwin_layout=(sys.platform == "darwin")
        )
        with self.assertRaisesRegex(ValueError, "manifest_missing_contract_flags"):
            cua.install_bundle(
                self.runtime_root,
                archive_path=broken_archive,
                version="0.25.0",
                expected_sha256=broken_sha,
                allow_unsigned_test=True,
            )

    def test_honest_macos_permissions_denied_and_granted_with_guided_recovery(self):
        archive_denied, sha_denied = _build_synthetic_cua_tarball(
            self.archives,
            version="0.62.1",
            accessibility=False,
            screen_recording=False,
            darwin_layout=(sys.platform == "darwin"),
        )
        cua.install_bundle(
            self.runtime_root,
            archive_path=archive_denied,
            version="0.62.1",
            expected_sha256=sha_denied,
            allow_unsigned_test=True,
        )
        with patch.object(cua, "verify_macos_app_signature", return_value={"verified": True, "skipped": False, "reason": "", "bundle_id": "com.trycua.driver", "team_id": "YCK386LBJ7"}):
            diag_denied = cua.diagnose_cua_driver(mimi_root=self.mimi_home, probe_mcp=False)
            if sys.platform == "darwin":
                self.assertEqual(diag_denied["state"], "degraded")
                self.assertIn("macos_permissions_missing", diag_denied["reason"])
                self.assertFalse(diag_denied["permissions"]["accessibility"])
                self.assertFalse(diag_denied["permissions"]["screen_recording"])
                recovery_text = json.dumps(diag_denied["recovery"])
                self.assertIn("System Settings -> Privacy & Security -> Accessibility", recovery_text)
                self.assertIn("tccutil reset Accessibility com.trycua.driver", recovery_text)
                self.assertIn("tccutil reset ScreenCapture com.trycua.driver", recovery_text)

        # Simulate genuine permission grant (never bypassed — observed from driver status).
        archive_ok, sha_ok = _build_synthetic_cua_tarball(
            self.archives,
            version="0.62.2",
            accessibility=True,
            screen_recording=True,
            darwin_layout=(sys.platform == "darwin"),
        )
        cua.upgrade_bundle(
            self.runtime_root,
            archive_path=archive_ok,
            version="0.62.2",
            expected_sha256=sha_ok,
            allow_unsigned_test=True,
        )
        with patch.object(cua, "verify_macos_app_signature", return_value={"verified": True, "skipped": False, "reason": "", "bundle_id": "com.trycua.driver", "team_id": "YCK386LBJ7"}):
            diag_ok = cua.diagnose_cua_driver(mimi_root=self.mimi_home, probe_mcp=False)
            if sys.platform == "darwin" and cua.current_platform_key() == "darwin-arm64":
                self.assertEqual(diag_ok["state"], "healthy")
                self.assertTrue(diag_ok["permissions"]["accessibility"])
                self.assertTrue(diag_ok["permissions"]["screen_recording"])
                self.assertEqual(diag_ok["recovery"], [])

    def test_upgrade_rollback_and_clean_uninstall_preserve_user_data_and_unrelated_processes(self):
        user_config = self.mimi_home / "config.json"
        user_config.write_text('{"keep": true}\n', encoding="utf-8")
        v1_archive, v1_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.61.0", darwin_layout=(sys.platform == "darwin")
        )
        v2_archive, v2_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.62.1", darwin_layout=(sys.platform == "darwin")
        )

        # Spawn two real child processes:
        # 1) A Mimi-owned dummy daemon whose cmdline carries our runtime_root.
        # 2) An unrelated user process that must NEVER be touched even if referenced in a spoofed record.
        owned_proc = subprocess.Popen(
            [sys.executable, "-c", "import time, sys; time.sleep(60)", str(self.runtime_root)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        unrelated_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: (owned_proc.kill(), owned_proc.wait()) if owned_proc.poll() is None else None)
        self.addCleanup(lambda: (unrelated_proc.kill(), unrelated_proc.wait()) if unrelated_proc.poll() is None else None)

        r1 = cua.install_bundle(
            self.runtime_root,
            archive_path=v1_archive,
            version="0.61.0",
            expected_sha256=v1_sha,
            allow_unsigned_test=True,
        )
        self.assertEqual(r1["version"], "0.61.0")

        # Register the owned daemon + a spoofed record pointing at the unrelated user process.
        cua.register_managed_daemon(
            self.runtime_root,
            daemon_id="owned-1",
            pid=owned_proc.pid,
            socket_path=self.runtime_root / "cua-driver" / "owned.sock",
            binary_path=Path(r1["binary"]),
        )
        cua.register_managed_daemon(
            self.runtime_root,
            daemon_id="spoofed-unrelated",
            pid=unrelated_proc.pid,
            socket_path=self.runtime_root / "cua-driver" / "unrelated.sock",
            binary_path=Path(r1["binary"]),
        )

        # Upgrade to 0.62.1: must stop ONLY owned_proc, preserve unrelated_proc, keep 0.61.0 for rollback.
        r2 = cua.upgrade_bundle(
            self.runtime_root,
            archive_path=v2_archive,
            version="0.62.1",
            expected_sha256=v2_sha,
            allow_unsigned_test=True,
        )
        self.assertEqual(r2["version"], "0.62.1")
        self.assertEqual(r2["previous_version"], "0.61.0")
        self.assertIn(owned_proc.pid, r2["stopped_daemons"]["stopped_pids"])
        self.assertNotIn(unrelated_proc.pid, r2["stopped_daemons"]["stopped_pids"])
        self.assertIsNone(unrelated_proc.poll(), "Unrelated user process must NEVER be killed")
        self.assertTrue(any(item["pid"] == unrelated_proc.pid for item in r2["stopped_daemons"]["skipped_unowned"]))

        # Rollback back to 0.61.0.
        rb = cua.rollback_bundle(self.runtime_root, allow_unsigned_test=True)
        self.assertEqual(rb["state"], "rolled_back")
        self.assertEqual(rb["version"], "0.61.0")
        self.assertEqual(rb["rolled_back_from"], "0.62.1")
        contract = cua.verify_manifest_contract(rb["binary"])
        self.assertEqual(contract["version"], "0.61.0")

        # Clean uninstall removes Mimi-owned driver only and preserves user config + unrelated process.
        un = cua.uninstall_bundle(self.runtime_root)
        self.assertEqual(un["state"], "uninstalled")
        self.assertFalse((self.runtime_root / "bin" / "cua-driver").exists())
        self.assertFalse((self.runtime_root / "cua-driver").exists())
        self.assertEqual(user_config.read_text(encoding="utf-8"), '{"keep": true}\n')
        self.assertIsNone(unrelated_proc.poll())

    def test_mimi_cli_install_doctor_update_rollback_uninstall_lifecycle(self):
        cli_root = self.root / "cli-root"
        cfg_path = self.root / "desired.json"
        cfg_path.write_text(
            json.dumps({
                "version": 1,
                "profile": "synthetic",
                "timezone": "UTC",
                "model": {
                    "provider": "synthetic",
                    "model": "synthetic",
                    "credential_ref": {"file": str(self.root / "absent-cred"), "key": "api_key"},
                },
                "lark": {"enabled": False},
                "google_accounts": [],
                "memory": {
                    "owner_ref": "synthetic-owner",
                    "owner_user_id": "synthetic-user",
                    "bindings": {"opaque": {"scope": "work:synthetic", "read": True, "write": True}},
                },
                "search_backend": "disabled",
                "packs": [],
            }),
            encoding="utf-8",
        )
        v1_archive, v1_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.61.0", darwin_layout=(sys.platform == "darwin")
        )
        v2_archive, v2_sha = _build_synthetic_cua_tarball(
            self.archives, version="0.62.1", darwin_layout=(sys.platform == "darwin")
        )

        # Install Mimi foundation + isolated Cua Driver.
        res = mimi_install.install(
            cli_root,
            cfg_path,
            install_cua_driver=True,
            cua_driver_archive=v1_archive,
            cua_driver_expected_sha256=v1_sha,
            cua_driver_allow_unsigned_test=True,
        )
        self.assertEqual(res["state"], "prepared")
        self.assertEqual(res["cua_driver"]["version"], "0.61.0")

        # Doctor observes cua_driver check cleanly.
        obs = doctor.observe(cli_root)
        self.assertIn("cua_driver", obs["checks"])
        self.assertEqual(obs["checks"]["cua_driver"]["installed_version"], "0.61.0")

        # Upgrade and rollback via deploy.mimi_cli.update helpers.
        up = mimi_update.update_cua_driver(
            cli_root,
            archive_path=v2_archive,
            version="0.62.1",
            expected_sha256=v2_sha,
            allow_unsigned_test=True,
        )
        self.assertEqual(up["version"], "0.62.1")
        rb = mimi_update.rollback_cua_driver(cli_root, allow_unsigned_test=True)
        self.assertEqual(rb["version"], "0.61.0")

        # Uninstall Cua Driver cleanly via deploy.mimi_cli.uninstall helper.
        un = mimi_uninstall.uninstall_cua_driver(cli_root)
        self.assertEqual(un["state"], "uninstalled")
        self.assertTrue((cli_root / "config/desired.json").is_file())


if __name__ == "__main__":
    unittest.main()
