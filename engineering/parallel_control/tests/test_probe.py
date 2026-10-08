"""Behavioral P0 checks, with isolated executable and process fixtures."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from engineering.parallel_control.probe import (
    HostBindings, ModelObservation, UNKNOWN, probe_parent_exit, probe_runtime,
)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="p0-probe-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def cli(self, body):
        path = self.root / "fake-codex"
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o700)
        self.cli_fixture_path = path
        return path

    def probe_cli_fixture(self, bindings):
        self.assertEqual(bindings.cli_path, self.cli_fixture_path)
        real_run = subprocess.run
        self.fixture_timed_out = False
        self.fixture_timeout_output = None

        def launch_shell_fixture(argv, **kwargs):
            self.assertEqual(argv, [str(self.cli_fixture_path), "--version"])
            self.assertEqual(kwargs["env"], {"PATH": os.defpath, "LC_ALL": "C"})
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(kwargs["timeout"], 1.0)
            self.assertIs(kwargs["check"], False)
            try:
                # Only generated shell fixtures use an explicit interpreter.
                # Forward all production kwargs to a real child unchanged.
                return real_run(["/bin/sh", *argv], **kwargs)
            except subprocess.TimeoutExpired:
                self.fixture_timed_out = True
                output = kwargs["stdout"]
                position = output.tell()
                output.seek(0)
                self.fixture_timeout_output = output.read(257)
                output.seek(position)
                raise

        with patch("engineering.parallel_control.probe.subprocess.run",
                   side_effect=launch_shell_fixture):
            return probe_runtime(bindings)

    def test_probe_no_secret_disclosure(self):
        secret = "synthetic-private-value-never-return"
        cli = self.cli(
            'test "$#" = 1 && test "$1" = --version || exit 7\n'
            'test -z "$P0_SYNTHETIC_SECRET" || exit 8\n'
            "printf 'codex-cli 0.160.0\\n'\n"
            f"printf '{secret}\\n' >&2\n"
        )
        bindings = HostBindings(cli_path=cli, requested_model_id="gpt-6.1-sol",
                                requested_effort="high", model_support=True)
        with patch.dict(os.environ, {"P0_SYNTHETIC_SECRET": secret}):
            result = self.probe_cli_fixture(bindings)
        self.assertEqual(result.runner_version, "codex-cli 0.160.0")
        self.assertEqual(result.runner_version_source, "cli_version")
        self.assertEqual(result.model_id, UNKNOWN)
        self.assertEqual(result.effort, UNKNOWN)
        self.assertEqual(result.model_source, UNKNOWN)
        self.assertEqual(result.model_support, "SUPPORTED")
        self.assertEqual(result.model_support_source, "host_binding")
        self.assertNotIn(secret, json.dumps(asdict(result)))
        self.assertNotIn(str(self.root), repr(bindings))

    def test_probe_legacy_runner(self):
        launcher = self.root / "existing-launcher"
        launcher.write_text("#!/bin/sh\nexit 99\n")
        launcher.chmod(0o700)
        before = launcher.read_bytes()
        result = probe_runtime(HostBindings(
            launcher_path=launcher, runner_kind="legacy", controller_exit_observed=False))
        self.assertEqual(result.runner_kind, "legacy")
        self.assertIs(result.launcher_available, True)
        self.assertIs(result.survive_controller_exit, False)
        self.assertEqual(result.lifecycle_source, "host_observation")
        self.assertEqual(result.succession_mode, "COLD")
        self.assertEqual(launcher.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [launcher])

    def test_probe_authority_mode(self):
        for same_uid in (True, False):
            with self.subTest(same_uid=same_uid):
                result = probe_runtime(HostBindings(
                    same_uid=same_uid, requested_enforcement_mode="ENFORCED"))
                self.assertEqual(result.enforcement_mode, "ADVISORY")
                self.assertIn("enforcement_not_verified", result.unavailable_reasons)
                if same_uid:
                    self.assertIn("same_uid_bypass_possible", result.unavailable_reasons)
                self.assertEqual(result.succession_mode, "COLD")

    def test_default_is_advisory_and_cold(self):
        with patch("subprocess.run", side_effect=AssertionError("unbound command")):
            result = probe_runtime(HostBindings())
        self.assertEqual(result.enforcement_mode, "ADVISORY")
        self.assertTrue(result.same_uid)
        self.assertIsNone(result.survive_controller_exit)
        self.assertEqual(result.context_metric_source, UNKNOWN)
        self.assertEqual(result.succession_mode, "COLD")

    def test_observe_only_remains_observe_only(self):
        result = probe_runtime(HostBindings(requested_enforcement_mode="OBSERVE_ONLY"))
        self.assertEqual(result.enforcement_mode, "OBSERVE_ONLY")

    def test_host_metadata_is_distinct_from_configuration(self):
        result = probe_runtime(HostBindings(
            requested_model_id="configured-model", requested_effort="low",
            model_observation=ModelObservation("gpt-6.1-sol", "high", "receipt-1")))
        self.assertEqual((result.model_id, result.effort), ("gpt-6.1-sol", "high"))
        self.assertEqual(result.model_source, "host_runner_metadata")
        self.assertEqual(result.effort_source, "host_runner_metadata")
        self.assertIn("requested_model_mismatch", result.unavailable_reasons)

    def test_capabilities_remain_per_surface(self):
        cli = probe_runtime(HostBindings(
            runner_kind="cli", requested_model_id="gpt-6-luna", model_support=True,
            model_observation=ModelObservation("gpt-6-luna", "high", "cli-receipt",
                                               provider="openai", runner_kind="cli")))
        native = probe_runtime(HostBindings(
            requested_model_id="gpt-6-luna", model_support=False))
        self.assertEqual(cli.model_id, "gpt-6-luna")
        self.assertEqual(cli.provider, "openai")
        self.assertEqual(cli.provider_source, "host_runner_metadata")
        self.assertEqual(native.model_id, UNKNOWN)
        self.assertEqual(native.model_support, "UNSUPPORTED")
        mismatch = probe_runtime(HostBindings(runner_kind="native",
            model_observation=ModelObservation("gpt-6-luna", "high", "cli-receipt",
                                               runner_kind="cli")))
        self.assertEqual(mismatch.model_id, UNKNOWN)
        self.assertIn("model_observation_surface_mismatch", mismatch.unavailable_reasons)

    def test_typed_boundary_rejects_self_reported_configuration(self):
        for fields in ({"same_uid": "false"}, {"controller_exit_observed": "true"},
                       {"model_support": "true"}, {"runner_kind": "secret"},
                       {"requested_enforcement_mode": "secret"},
                       {"model_observation": {"model_id": "gpt-6-luna"}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError) as error:
                HostBindings(**fields)
            self.assertNotIn("secret", str(error.exception))

    def test_unsupported_role_is_unknown_without_fallback(self):
        result = probe_runtime(HostBindings(
            requested_model_id="luna", requested_effort="high", model_support=False,
            model_observation=ModelObservation("gpt-6.1-sol", "high", "other-run")))
        self.assertEqual((result.model_id, result.effort), (UNKNOWN, UNKNOWN))
        self.assertEqual(result.model_support, "UNSUPPORTED")
        self.assertIn("requested_model_unsupported", result.unavailable_reasons)

    def test_version_failures_do_not_echo_output_or_errors(self):
        slow_body = "printf 'codex-cli 0.160.0\\n'\nexec sleep 3\n"
        for body in ("printf 'codex-cli 0.160.0\\nSECRET\\n'\n",
                     "printf 'SECRET\\n' >&2\nexit 2\n", slow_body):
            with self.subTest(body=body):
                result = self.probe_cli_fixture(HostBindings(cli_path=self.cli(body)))
                self.assertEqual(result.runner_version, UNKNOWN)
                self.assertIn("cli_version_unavailable", result.unavailable_reasons)
                self.assertNotIn("SECRET", repr(result))
                self.assertEqual(self.fixture_timed_out, body == slow_body)
                if body == slow_body:
                    self.assertEqual(self.fixture_timeout_output, b"codex-cli 0.160.0\n")

    def test_missing_and_relative_bindings_are_not_searched(self):
        for path in (self.root / "missing", Path("fake-codex")):
            with self.subTest(path=path):
                result = probe_runtime(HostBindings(cli_path=path, launcher_path=path))
                self.assertEqual(result.runner_version, UNKNOWN)
                self.assertIs(result.launcher_available, False)
                self.assertIn("launcher_unavailable", result.unavailable_reasons)

    def test_unknown_context_and_lifecycle_are_not_inferred(self):
        for metric in ("cumulative_usage", "last_request_input", "model_context_window"):
            result = probe_runtime(HostBindings(
                context_metric_source=metric, controller_exit_observed=True))
            self.assertEqual(result.context_metric_source, UNKNOWN)
            self.assertIs(result.survive_controller_exit, True)
            self.assertEqual(result.succession_mode, "COLD")

    def test_synthetic_parent_exit_and_output_recovery(self):
        result = probe_parent_exit(self.root)
        self.assertIs(result.survive_controller_exit, True)
        self.assertIs(result.output_recovered, True)
        self.assertEqual(result.scope, "synthetic_detached_python")
        evidence = result.evidence_dir
        self.assertEqual(stat.S_IMODE(evidence.stat().st_mode), 0o700)
        for path in evidence.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        ready = json.loads((evidence / "ready.json").read_text())
        done = json.loads((evidence / "done.json").read_text())
        self.assertEqual(ready, done)
        self.assertEqual(done["token"], result.token)
        self.assertEqual(done["pid"], result.child_pid)
        self.assertEqual(done["parent_pid"], result.parent_pid)
        self.assertEqual((evidence / "stdout.log").read_text().splitlines(),
                         [result.token + ":ready", result.token + ":recovered"])
        self.assertEqual((evidence / "stderr.log").read_text(), result.token + ":stderr\n")
        self.assertIs(result.same_uid_can_write_private_state, True)
        self.assertEqual(done["uid"], os.getuid())
        self.assertEqual((evidence / "private-state").read_text(), "modified:" + result.token)
        # A fresh inventory must not inherit synthetic evidence.
        self.assertIsNone(probe_runtime(HostBindings()).survive_controller_exit)


if __name__ == "__main__":
    unittest.main()
