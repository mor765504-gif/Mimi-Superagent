"""P3 Extension Tests: MLX Local Model Scale Harness, Post-Training Decision Matrix, and Native iOS JSContext Verification."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from runtime.mimi_harness.contracts import EvidenceLevel
from runtime.mimi_harness.genui_probe import resolve_repo_root
from runtime.mimi_harness.mlx_eval import (
    FailureAttribution,
    build_mlx_provider_route,
    evaluate_post_training_necessity,
    run_mlx_scale_benchmark,
)
from runtime.mimi_harness.providers import build_wire_request


class TestP3Extensions(unittest.TestCase):
    def test_mlx_local_provider_route_and_scale_benchmark(self) -> None:
        route = build_mlx_provider_route("mlx-community/Qwen2.5-14B-Instruct-4bit", reasoning_effort="medium")
        url, headers, body = build_wire_request(
            route,
            instructions="System prompt",
            messages=[{"role": "user", "content": "Hello MLX"}],
        )
        self.assertTrue(url.endswith("/chat/completions"))
        self.assertEqual(body["model"], "mlx-community/Qwen2.5-14B-Instruct-4bit")
        self.assertEqual(body["reasoning_effort"], "medium")

        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "mlx_report.json"
            report = run_mlx_scale_benchmark(out_path=out_json)
            self.assertTrue(out_json.is_file())
            self.assertEqual(report["evidence_level"], EvidenceLevel.FIXTURE.value)
            self.assertEqual(len(report["mlx_tiers"]), 3)
            for tier in report["mlx_tiers"]:
                self.assertEqual(tier["status"], "completed")
                self.assertTrue(tier["privacy_placeholder_preserved"])
                self.assertTrue(tier["genui_fence_emitted"])
            # Fixture run honestly asks for live-model evidence before post-training!
            self.assertEqual(report["post_training_assessment"]["recommendation"], "COLLECT_LIVE_MODEL_EVIDENCE_FIRST")

    def test_post_training_decision_matrix_branches(self) -> None:
        # 1. L1/L2 harness bugs > 5% -> fix harness first, NEVER train around harness bugs
        r_harness = evaluate_post_training_necessity(
            FailureAttribution(100, l1_l2_harness_errors=12, l3_defensiveness_refusals=20, l3_usurpation_errors=0, l3_proposition_drift=0, evidence_level=EvidenceLevel.LIVE_MODEL)
        )
        self.assertEqual(r_harness["recommendation"], "FIX_L1_L2_HARNESS_FIRST")

        # 2. Clean L1/L2 + high L3 pragmatic failure >= 15% -> post-training candidate
        r_train = evaluate_post_training_necessity(
            FailureAttribution(100, l1_l2_harness_errors=1, l3_defensiveness_refusals=10, l3_usurpation_errors=5, l3_proposition_drift=4, evidence_level=EvidenceLevel.LIVE_MODEL)
        )
        self.assertEqual(r_train["recommendation"], "POST_TRAINING_CANDIDATE")

        # 3. Clean L1/L2 + low L3 < 15% -> harness sufficient
        r_ok = evaluate_post_training_necessity(
            FailureAttribution(100, l1_l2_harness_errors=1, l3_defensiveness_refusals=3, l3_usurpation_errors=2, l3_proposition_drift=1, evidence_level=EvidenceLevel.LIVE_MODEL)
        )
        self.assertEqual(r_ok["recommendation"], "HARNESS_SUFFICIENT_NO_POST_TRAINING")

    def test_ios_jscontext_bridge_and_minimal_shell_compile_and_run_on_macos(self) -> None:
        if not shutil.which("swiftc"):
            self.skipTest("swiftc not installed")
        repo = resolve_repo_root(Path(__file__))
        with tempfile.TemporaryDirectory() as td:
            bin_path = Path(td) / "genui_cli_runner"
            cmd = [
                "swiftc",
                "-DLOCAL_CLI_TEST",
                str(repo / "ios/Mimi/GenUICoreBridge.swift"),
                str(repo / "ios/Mimi/MimiMobileShellV2.swift"),
                str(repo / "ios/MimiTests/GenUICoreBridgeCLIRunner.swift"),
                "-o",
                str(bin_path),
            ]
            comp = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertEqual(comp.returncode, 0, msg=f"swiftc compile failed:\n{comp.stderr}")
            run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, msg=f"iOS CLI runner failed:\n{run.stderr}\n{run.stdout}")
            self.assertIn("PASS: iOS GenUICoreBridge (JSContext)", run.stdout)


if __name__ == "__main__":
    unittest.main()
