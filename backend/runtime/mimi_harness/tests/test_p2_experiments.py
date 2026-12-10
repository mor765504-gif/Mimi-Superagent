"""P2 Experiment Suite Tests: 30-Sample Privacy Mix, GenUI A-E, Search R0-R3, PTC Speedup, Blind Eval."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from runtime.mimi_harness.experiments.ablation_suite import run_p2_full_suite
from runtime.mimi_harness.experiments.privacy_30_benchmark import run_privacy_30_benchmark
from runtime.mimi_harness.genui_probe import resolve_repo_root


class TestP2Experiments(unittest.TestCase):
    def test_privacy_30_sample_mixed_benchmark(self) -> None:
        res = run_privacy_30_benchmark()
        self.assertEqual(res["sample_count"], 30)
        self.assertEqual(res["recall"], 1.0)
        self.assertEqual(res["clean_false_positives"], 0)
        self.assertEqual(res["lossless_restore_count"], 30)
        self.assertGreater(res["warm_cache_hits"], 0)

    def test_full_p2_ablation_and_blind_eval_export(self) -> None:
        repo = resolve_repo_root(Path(__file__))
        with tempfile.TemporaryDirectory() as td:
            report = run_p2_full_suite(repo_root=repo, out_dir=td, scenario_limit=4)
            self.assertEqual(report["genui_v2_10q_probe"]["arm_a_pass"], 10)
            self.assertEqual(report["genui_v2_10q_probe"]["arm_b_pass"], 10)
            # All 5 GenUI arms save > 13,000 static prompt chars vs legacy A0 and have 0 plain-text bug
            for arm in ("A", "B", "C", "D", "E"):
                a = report["genui_arms_ablation"]["arms"][arm]
                self.assertFalse(a["plain_text_bug"])
                self.assertEqual(a["unmounted_search_chars"], 0)
                self.assertGreater(a["chars_saved_vs_a0"], 13000)
            # Search R0->R3 aligned to original variables
            sr = report["search_r0_r3_ablation"]
            self.assertEqual(sr["index_engine"], "tantivy_rust")
            self.assertEqual(sr["R1_prefetch_and_evidence_reuse"]["prefetch_off_count"], 0)
            self.assertGreater(sr["R1_prefetch_and_evidence_reuse"]["prefetch_on_count"], 0)
            self.assertEqual(sr["R1_prefetch_and_evidence_reuse"]["turn2_auto_injected_deduped"], 0)
            self.assertTrue(sr["R1_prefetch_and_evidence_reuse"]["explicit_reread_allowed"])
            r2 = sr["R2_source_routing_and_elastic_concurrency"]
            self.assertGreater(r2["three_way_hits"], r2["single_source_hits"])
            self.assertGreater(r2["ptc_speedup_ratio"], 1.5)
            self.assertTrue(sr["R3_dynamic_reasoning_effort"]["effort_differentiated"])
            # Blind eval exported cleanly
            self.assertEqual(report["blind_eval_packet"]["pair_count"], 4)
            self.assertTrue(Path(report["blind_eval_packet"]["packet_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
