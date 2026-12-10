"""P0 Contract Tests: Authority, Effect Levels (E0-E3), EgressScope, Idempotency, DAG, Capsule, Scheduler."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from runtime.mimi_harness.authority import (
    ApprovalRequiredError,
    ApprovalVerifier,
    AuthorityDeniedError,
    ExternalEgressPrivacyError,
    IdempotencyLedger,
    UnknownEffectStateError,
    UnmountedToolError,
    WriteBoundaryError,
    canonical_request_key,
)
from runtime.mimi_harness.capsule import CapsuleBuilder, consume_capsule, route_capsule, verify_and_accept_capsule
from runtime.mimi_harness.contracts import (
    AuthorityContext,
    CapsuleStage,
    EffectLevel,
    EgressScope,
    EvidenceLevel,
    TaskState,
    ToolCall,
    ToolDescriptor,
)
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry
from runtime.mimi_harness.orchestrator import VersionedTaskDAG
from runtime.mimi_harness.privacy.detectors import ExplicitAssetAndRegexDetector
from runtime.mimi_harness.privacy.gateway import PrivacyGateway
from runtime.mimi_harness.scheduler import PTCBatcher, WriteSetScheduler


class TestAuthorityEffectsAndOrchestration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.allowed_dir = self.root / "workspace"
        self.allowed_dir.mkdir()
        self.outside_dir = self.root / "outside"
        self.outside_dir.mkdir()

        self.authority = AuthorityContext(
            principal="user-1",
            profile="default",
            account="local",
            session_id="sess-1",
            scope="session:sess-1",
            authority_generation=1,
            grants=frozenset({"read", "write_workspace", "external_send"}),
            writable_roots=(str(self.allowed_dir),),
        )
        self.approvals = ApprovalVerifier(b"test-secret-key-32-bytes-minimum!")
        self.ledger = IdempotencyLedger(self.root / "idempotency.sqlite3")
        self.privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])

    def tearDown(self) -> None:
        self.ledger.close()
        self.tmpdir.cleanup()

    def test_unmounted_tool_rejected_g09(self) -> None:
        executor = ToolExecutor(ToolRegistry(), ledger=self.ledger, approvals=self.approvals)
        with self.assertRaises(UnmountedToolError):
            executor.execute(ToolCall(call_id="c1", tool_name="ghost_tool", arguments={}), self.authority)

    def test_e0_read_only_executes_without_approval(self) -> None:
        calls = 0

        def _handler(args, auth):
            nonlocal calls
            calls += 1
            return {"ok": True, "q": args["q"]}

        reg = ToolRegistry([
            ToolDescriptor(
                name="local_lookup",
                summary="Read local index",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.LOCAL_ONLY,
                required_grants=frozenset({"read"}),
                handler=_handler,
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals)
        res = executor.execute(ToolCall("c1", "local_lookup", {"q": "hello"}), self.authority)
        self.assertEqual(res.status, "succeeded")
        self.assertEqual(res.output["q"], "hello")
        self.assertEqual(calls, 1)

    def test_e0_external_network_forbids_placeholder_restoration(self) -> None:
        red = self.privacy.redact_text("search about secret@corp.example", self.authority)
        self.assertIn("<<MIMIPII_EMAIL:", red.redacted_text)
        seen_args: list[dict] = []

        reg = ToolRegistry([
            ToolDescriptor(
                name="web_search",
                summary="Search external web",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.EXTERNAL_NETWORK,
                required_grants=frozenset({"read"}),
                allowed_demask_fields=frozenset({"query"}),
                handler=lambda args, auth: (seen_args.append(args), {"hits": []})[1],
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals, privacy_gateway=self.privacy)
        # Even though E0_READ_ONLY, EXTERNAL_NETWORK must NEVER auto-restore placeholders
        with self.assertRaises(ExternalEgressPrivacyError):
            executor.execute(ToolCall("c1", "web_search", {"query": red.redacted_text}), self.authority)
        self.assertEqual(seen_args, [])

        # Non-placeholder clean external query works without approval
        ok = executor.execute(ToolCall("c2", "web_search", {"query": "python tantivy bm25"}), self.authority)
        self.assertEqual(ok.status, "succeeded")

    def test_forbidden_whole_decrypt_field_rejected_even_local(self) -> None:
        red = self.privacy.redact_text("alice@example.com", self.authority)
        reg = ToolRegistry([
            ToolDescriptor(
                name="local_proc",
                summary="Local helper",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.LOCAL_ONLY,
                allowed_demask_fields=frozenset({"body"}),  # explicitly forbidden whole-decrypt name
                handler=lambda args, auth: args,
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals, privacy_gateway=self.privacy)
        with self.assertRaises(ExternalEgressPrivacyError):
            executor.execute(ToolCall("c1", "local_proc", {"body": red.redacted_text}), self.authority)

    def test_worker_writable_root_boundary_g02(self) -> None:
        reg = ToolRegistry([
            ToolDescriptor(
                name="write_file",
                summary="Write file",
                schema={"type": "object"},
                effect_level=EffectLevel.E1_BOUNDED_REVERSIBLE,
                required_grants=frozenset({"write_workspace"}),
                writable_path_fields=("path",),
                handler=lambda args, auth: {"written": args["path"]},
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals)
        # Escaping path rejected before handler runs
        with self.assertRaises(WriteBoundaryError):
            executor.execute(
                ToolCall("c1", "write_file", {"path": str(self.outside_dir / "pwn.txt")}),
                self.authority,
            )
        # Traversal attempt rejected
        with self.assertRaises(WriteBoundaryError):
            executor.execute(
                ToolCall("c2", "write_file", {"path": str(self.allowed_dir / ".." / "outside" / "pwn.txt")}),
                self.authority,
            )
        # Inside writable root succeeds
        res = executor.execute(
            ToolCall("c3", "write_file", {"path": str(self.allowed_dir / "ok.txt")}),
            self.authority,
        )
        self.assertEqual(res.status, "succeeded")

    def test_e2_approval_token_and_generation_binding(self) -> None:
        executed = 0

        def _send(args, auth):
            nonlocal executed
            executed += 1
            return {"sent": True, "to": args["to"]}

        reg = ToolRegistry([
            ToolDescriptor(
                name="send_email",
                summary="Send external email",
                schema={"type": "object"},
                effect_level=EffectLevel.E2_EXTERNAL_IRREVERSIBLE,
                egress_scope=EgressScope.EXTERNAL_NETWORK,
                required_grants=frozenset({"external_send"}),
                idempotency_key_fields=("to", "subject"),
                handler=_send,
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals)
        args = {"to": "team@public.org", "subject": "Status"}
        rk = canonical_request_key(self.authority, "send_email", args, key_fields=("to", "subject"))

        # Missing token -> blocked
        with self.assertRaises(ApprovalRequiredError):
            executor.execute(ToolCall("c1", "send_email", args), self.authority)
        self.assertEqual(executed, 0)

        # Valid host-signed token -> executes once
        tok = self.approvals.issue(authority=self.authority, tool_name="send_email", request_key=rk)
        r1 = executor.execute(ToolCall("c2", "send_email", args, approval_token=tok), self.authority)
        self.assertEqual(r1.status, "succeeded")
        self.assertFalse(r1.idempotent_replay)
        self.assertEqual(executed, 1)

        # Same request_key replays cached receipt without executing handler a second time (G04)
        r2 = executor.execute(ToolCall("c3", "send_email", args, approval_token=tok), self.authority)
        self.assertTrue(r2.idempotent_replay)
        self.assertEqual(executed, 1)

        # Bumping authority_generation invalidates old token immediately
        revoked_auth = self.authority.with_revocation()
        with self.assertRaises(ApprovalRequiredError):
            executor.execute(ToolCall("c4", "send_email", {"to": "other@public.org", "subject": "B"}, approval_token=tok), revoked_auth)

    def test_unknown_state_forbids_blind_retry_until_reconcile(self) -> None:
        def _flaky(args, auth):
            raise TimeoutError("upstream_connection_dropped_mid_write")

        reg = ToolRegistry([
            ToolDescriptor(
                name="deploy_release",
                summary="Deploy",
                schema={"type": "object"},
                effect_level=EffectLevel.E1_BOUNDED_REVERSIBLE,
                required_grants=frozenset({"write_workspace"}),
                idempotency_key_fields=("release_id",),
                handler=_flaky,
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals)
        args = {"release_id": "r-42"}
        rk = canonical_request_key(self.authority, "deploy_release", args, key_fields=("release_id",))

        with self.assertRaises(UnknownEffectStateError):
            executor.execute(ToolCall("c1", "deploy_release", args), self.authority)

        # Retry while UNKNOWN is strictly refused
        with self.assertRaises(UnknownEffectStateError):
            executor.execute(ToolCall("c2", "deploy_release", args), self.authority)

        # Explicit reconcile settles state to SUCCEEDED -> subsequent call replays safely
        self.ledger.reconcile(rk, observed_status="SUCCEEDED", result={"deployed": "r-42"})
        replayed = executor.execute(ToolCall("c3", "deploy_release", args), self.authority)
        self.assertTrue(replayed.idempotent_replay)
        self.assertEqual(replayed.output, {"deployed": "r-42"})

    def test_result_capsule_anti_skip_and_dag_amend_barrier(self) -> None:
        cap = CapsuleBuilder.create_durable(
            task_id="t1",
            requirement_revision=1,
            authority=self.authority,
            summary="Done t1",
            payload={"ok": True},
            evidence_level=EvidenceLevel.CONTROLLED_CANDIDATE,
        )
        # Skipping DURABLE -> ACCEPTED is forbidden
        with self.assertRaises(ValueError):
            cap.advance_stage(CapsuleStage.ACCEPTED, verifier_id="qa-1")

        cap = consume_capsule(route_capsule(cap))
        accepted = verify_and_accept_capsule(
            cap,
            verifier_id="independent-verifier",
            verifier_fn=lambda c: bool(c.payload.get("ok")),
            expected_requirement_revision=1,
            expected_authority_generation=1,
        )
        self.assertEqual(accepted.stage, CapsuleStage.ACCEPTED)

        dag = VersionedTaskDAG(":memory:")
        dag.add_task("t1", "Build core", writable_roots=(str(self.allowed_dir / "a"),))
        dag.add_task("t2", "Build tests", dependencies=("t1",), writable_roots=(str(self.allowed_dir / "b"),))
        dag.start_task("t1")
        dag.complete_task("t1", accepted)
        # t2 becomes READY; barrier is NOT closed yet because t2 is incomplete
        self.assertFalse(dag.completion_barrier()["closed"])
        self.assertEqual([n.task_id for n in dag.ready_tasks()], ["t2"])

        # Amending t1 bumps revision & invalidates t1 and downstream t2
        dag.amend_task("t1", new_title="Build core v2")
        self.assertEqual(dag.get("t1").requirement_revision, 2)
        self.assertEqual(dag.get("t2").requirement_revision, 2)
        self.assertEqual(dag.get("t2").state, TaskState.PENDING)
        # Old rev-1 capsule rejected on rev-2 task
        with self.assertRaises(ValueError):
            dag.complete_task("t1", accepted)

        # Cold-start reconciliation marks RUNNING -> UNKNOWN (never blind rerun)
        dag.start_task("t1")
        affected = dag.reconcile_cold_start()
        self.assertEqual(affected, ["t1"])
        self.assertEqual(dag.get("t1").state, TaskState.UNKNOWN)
        dag.close()

    def test_write_set_scheduler_and_ptc_batcher(self) -> None:
        dag = VersionedTaskDAG(":memory:")
        dag.add_task("a", "A", writable_roots=(str(self.allowed_dir / "mod_a"),))
        dag.add_task("b", "B", writable_roots=(str(self.allowed_dir / "mod_a" / "sub"),))  # overlaps A
        dag.add_task("c", "C", writable_roots=(str(self.allowed_dir / "mod_c"),))  # disjoint
        wave = WriteSetScheduler.plan_wave(dag.ready_tasks())
        self.assertEqual([n.task_id for n in wave], ["a", "c"])
        dag.close()

        reg = ToolRegistry([
            ToolDescriptor(
                name="read_metric",
                summary="Read metric",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                handler=lambda args, auth: {"metric": args["m"], "v": 42},
            )
        ])
        executor = ToolExecutor(reg, ledger=self.ledger, approvals=self.approvals)
        batcher = PTCBatcher(executor, max_workers=3)
        calls = [ToolCall(f"c{i}", "read_metric", {"m": f"m{i}"}) for i in range(3)]
        self.assertTrue(batcher.can_batch(calls))
        results = batcher.execute_batch(calls, self.authority)
        self.assertEqual([r.output["metric"] for r in results], ["m0", "m1", "m2"])


if __name__ == "__main__":
    unittest.main()
