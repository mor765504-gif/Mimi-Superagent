"""V17R W05 Delivery Truth (W05-4) & Cross-Restart Artifact Continuation (W05-5) Tests."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _p in (
    _REPO_ROOT,
    _REPO_ROOT / "core",
    _REPO_ROOT / "frontend",
    _REPO_ROOT / "deploy" / "hermes" / "plugins",
    _REPO_ROOT / "deploy" / "hermes",
    _REPO_ROOT / "deploy" / "mimi_cli",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from adapters.notify.outbox import WecomOutboxNotifier, validate_message
from assisthub_core.notification_delivery import NotificationDelivery, NotificationFence, classify_delivery_body
from assisthub_core.store import Store as CoreStore
import feishu_ui_delivery
from mimi_workshop_delivery import NativeDelivery, WorkshopError
from server.features.target_role import turn_context as tc


class V17RW05DeliveryTruthTests(unittest.IsolatedAsyncioTestCase):
    def test_outbox_rejects_empty_whitespace_and_ack_only_final(self):
        with tempfile.TemporaryDirectory() as td:
            notifier = WecomOutboxNotifier(Path(td) / "outbox", source="test")
            with self.assertRaises(ValueError):
                notifier.send_markdown("", dedupe_key="k-empty")
            with self.assertRaises(ValueError):
                notifier.send_markdown("   \n\t ", dedupe_key="k-ws")
            with self.assertRaises(ValueError):
                notifier.send_markdown("收到", dedupe_key="k-ack", delivery_kind="final")
            # Valid non-empty final succeeds
            mid = notifier.send_markdown("Final report ready.", dedupe_key="k-ok", delivery_kind="final")
            self.assertTrue(isinstance(mid, str) and len(mid) > 0)
            # Explicit ack kind is distinguishable from final
            ack_mid = notifier.send_markdown("收到", dedupe_key="k-ack-ok", delivery_kind="ack")
            self.assertTrue(isinstance(ack_mid, str) and len(ack_mid) > 0)

    def test_core_notification_delivery_lease_enforces_non_empty_final_body(self):
        self.assertEqual(classify_delivery_body(""), "empty")
        self.assertEqual(classify_delivery_body("   "), "empty")
        self.assertEqual(classify_delivery_body("收到"), "ack")
        self.assertEqual(classify_delivery_body("Working on it", "ack"), "ack")
        self.assertEqual(classify_delivery_body("Final verified report", "final"), "final")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = CoreStore(root / "core.db", root / "blobs")
            self.addCleanup(store.close)
            fence = NotificationFence(root / "fence.lock")
            with store._lock:
                store.conn.execute(
                    "INSERT INTO ui26_notifications("
                    "notification_id, principal, profile, dedupe_key, intent, reference, channel_id, target, "
                    "outbox_id, outbox_key, source, title, created_at, phase"
                    ") VALUES('n-1', 'u1', 'default', 'dk-1', 'result', 'ref-1', 'ch-1', 'owner', "
                    "'ob-1', 'dk-1', 'test', 'Result', '2026-11-27T00:00:00Z', 'published')"
                )
                store.conn.commit()

            @contextmanager
            def allow_port(row, message):
                req = {
                    "version": "c-a/1.0",
                    "customer": {"id": "c1"},
                    "principal": {"id": "u1"},
                    "object": {"kind": "notification", "id": row["outbox_id"]},
                    "action": "notification.send",
                }
                yield req, {"version": "c-a/1.0", "request": req, "outcome": "allow", "reason": None}

            nd = NotificationDelivery(store, fence, allow_port)
            base_msg = {"id": "ob-1", "to": "owner", "dedupe_key": "dk-1", "source": "test", "kind": "markdown"}

            with self.assertRaises(ValueError):
                with nd.lease({"outbox_id": "ob-1", "message": {**base_msg, "body": {"content": "   "}}}):
                    pass

            with self.assertRaises(PermissionError):
                with nd.lease({"outbox_id": "ob-1", "message": {**base_msg, "body": {"content": "收到"}}}):
                    pass

            with self.assertRaises(PermissionError):
                with nd.lease({"outbox_id": "ob-1", "message": {**base_msg, "delivery_kind": "ack", "body": {"content": "Working..."}}}):
                    pass

            with nd.lease({"outbox_id": "ob-1", "message": {**base_msg, "body": {"content": "Final verified result"}}}) as (_, info):
                self.assertEqual(info["delivery_kind"], "final")

    async def test_feishu_ui_delivery_rejects_empty_and_ack_only_on_result_slot(self):
        with tempfile.TemporaryDirectory() as td:
            fstore = feishu_ui_delivery.UiStore(Path(td).resolve() / "feishu_ui.json")
            tturn = feishu_ui_delivery.TrustedTurn(
                app="cli_test",
                profile="default",
                chat="oc_test",
                user="ou_u1",
                session="sess-f1",
                turn="turn-1",
                root_message_id="om_root_1",
            )
            bound = feishu_ui_delivery.BoundTurn(
                adapter=SimpleNamespace(),
                source=SimpleNamespace(),
                turn=tturn,
                session_key="sk-1",
                store=fstore,
            )
            _, issues = feishu_ui_delivery.validate_plain("")
            self.assertIn("empty", issues)

            sent_calls: list[tuple[str, str]] = []

            async def fake_send(k: str, p: str, uid: str, quote: bool):
                sent_calls.append((k, p))
                return {"status": "delivered", "message_id": f"om_{len(sent_calls)}"}

            async def fake_readback(slot_rec):
                return None

            kind_empty, payload_empty = feishu_ui_delivery.plain_payload(bound, "")
            res_empty = await feishu_ui_delivery.deliver_once(fstore, tturn, kind_empty, payload_empty, fake_send, fake_readback, slot="result")
            self.assertEqual(res_empty["status"], "failed")
            self.assertEqual(res_empty["delivery_kind"], "empty")

            kind_ack, payload_ack = feishu_ui_delivery.plain_payload(bound, "收到")
            res_ack = await feishu_ui_delivery.deliver_once(fstore, tturn, kind_ack, payload_ack, fake_send, fake_readback, slot="result")
            self.assertEqual(res_ack["status"], "failed")
            self.assertEqual(res_ack["delivery_kind"], "ack")
            self.assertEqual(sent_calls, [])

            # Real final text delivers cleanly
            kind_ok, payload_ok = feishu_ui_delivery.plain_payload(bound, "最终报告已生成，核心指标已核对。")
            res_ok = await feishu_ui_delivery.deliver_once(fstore, tturn, kind_ok, payload_ok, fake_send, fake_readback, slot="result")
            self.assertEqual(res_ok["status"], "delivered")
            self.assertEqual(len(sent_calls), 1)


class V17RW05ArtifactContinuationTests(unittest.TestCase):
    def test_turn_context_revision_alignment_top_session_fence_and_forged_sha_rejection(self):
        real_sha = hashlib.sha256(b"quarter=Q4\nrevenue=4200\n").hexdigest()
        forged_sha = "f" * 64
        auth = {"authenticated": True, "principal": "u1", "profile": "default", "allowed_sessions": ["sess-1", "sess-ATTACKER"]}

        # 1) 'r1' and '1' both align with Core material_ref.revision == '1'
        for client_ver in ("r1", "1"):
            res = tc.resolve_turn_context(
                {
                    "schema_version": tc.TURN_CONTEXT_SCHEMA_VERSION,
                    "mode": "normal",
                    "objects": [{"kind": "artifact", "ref_id": "out:report.csv", "version": client_ver, "checksum": f"sha256:{real_sha}"}],
                },
                auth=auth,
                session_id="sess-1",
                config={
                    "resolve_artifact": lambda a, sid, obj: {
                        "task_id": "t1",
                        "session_id": sid,
                        "item": {"output_ref": "out:report.csv", "material_ref": {"revision": "1", "sha256": real_sha, "original_name": "report.csv"}},
                    }
                },
            )
            self.assertTrue(res["objects"][0]["authority_verified"])
            self.assertEqual(res["objects"][0]["version"], "1")

        # Real stale revision still rejected with 409
        with self.assertRaises(tc.TurnContextError) as ctx_stale:
            tc.resolve_turn_context(
                {
                    "schema_version": tc.TURN_CONTEXT_SCHEMA_VERSION,
                    "mode": "normal",
                    "objects": [{"kind": "artifact", "ref_id": "out:report.csv", "version": "2", "checksum": f"sha256:{real_sha}"}],
                },
                auth=auth,
                session_id="sess-1",
                config={
                    "resolve_artifact": lambda a, sid, obj: {
                        "task_id": "t1",
                        "session_id": sid,
                        "item": {"output_ref": "out:report.csv", "material_ref": {"revision": "1", "sha256": real_sha}},
                    }
                },
            )
        self.assertEqual((ctx_stale.exception.status, ctx_stale.exception.code), (409, "TURN_CONTEXT_STALE_REVISION"))

        # 2) Top-level result.get('session_id') mismatch rejected with 403
        with self.assertRaises(tc.TurnContextError) as ctx_cross:
            tc.resolve_turn_context(
                {
                    "schema_version": tc.TURN_CONTEXT_SCHEMA_VERSION,
                    "mode": "normal",
                    "objects": [{"kind": "artifact", "ref_id": "out:secret.txt", "checksum": f"sha256:{real_sha}"}],
                },
                auth=auth,
                session_id="sess-ATTACKER",
                config={
                    "resolve_artifact": lambda a, sid, obj: {
                        "task_id": "t-other",
                        "session_id": "sess-VICTIM",
                        "item": {"output_ref": "out:secret.txt", "sha256": real_sha},
                    }
                },
            )
        self.assertEqual((ctx_cross.exception.status, ctx_cross.exception.code), (403, "TURN_CONTEXT_OBJECT_FORBIDDEN"))

        # 3) Missing Core sha256/version NEVER stamps authority_verified=True or echoes forged client fields
        res_forged = tc.resolve_turn_context(
            {
                "schema_version": tc.TURN_CONTEXT_SCHEMA_VERSION,
                "mode": "normal",
                "objects": [{"kind": "artifact", "ref_id": "out:plain.md", "checksum": f"sha256:{forged_sha}", "version": "v999"}],
            },
            auth=auth,
            session_id="sess-1",
            config={
                "resolve_artifact": lambda a, sid, obj: {
                    "task_id": "t-plain",
                    "session_id": sid,
                    "item": {"output_ref": "out:plain.md"},
                }
            },
        )
        obj_forged = res_forged["objects"][0]
        self.assertFalse(obj_forged["authority_verified"])
        self.assertNotIn("checksum", obj_forged)
        self.assertNotIn("version", obj_forged)

    def test_native_delivery_resolves_historical_accepted_version_without_draft_overwrite(self):
        v1_sha = hashlib.sha256(b"version 1 accepted body").hexdigest()
        v2_sha = hashlib.sha256(b"version 2 accepted body").hexdigest()

        class FakeWorkshop:
            def __init__(self):
                self.scope = ("u1", "default")
                self.profiles = SimpleNamespace(services={}, ports={})

            def _read(self, identity):
                return (
                    None,
                    {"t1": {"task_id": "t1", "ui26_turn_ref": {"operation_id": "op1"}}},
                    {"a1": {"attempt_id": "a1", "quiet": True}, "a2": {"attempt_id": "a2", "quiet": True}},
                    [],
                    [
                        {"result_id": "res-v1", "task_id": "t1", "attempt_id": "a1", "result_ref": "out:report", "version": "1", "sha256": v1_sha, "valid": True, "verified": True},
                        {"result_id": "res-v2", "task_id": "t1", "attempt_id": "a2", "result_ref": "out:report", "version": "2", "sha256": v2_sha, "valid": True, "verified": True},
                        {"result_id": "res-draft", "task_id": "t1", "attempt_id": "a3", "result_ref": "out:draft", "valid": False, "verified": False, "draft": True},
                    ],
                )

        nd = NativeDelivery.__new__(NativeDelivery)
        nd.workshop = FakeWorkshop()
        nd.materials = None
        nd._candidate = lambda payload, identity: (
            {"task_id": "t1", "attempt_id": "a2", "combined_sha": "abc", "accepted": True, "acceptance_mode": "git-head"},
            {"result_id": "res-v2", "result_ref": "out:report"},
            "sess-1",
        )

        # Historical accepted v1 resolves cleanly with real v1 sha256 (not overwritten by v2 or empty draft)
        r1 = nd.call("delivery.resolve_artifact", {"output_ref": "out:report", "version": "r1", "session_id": "sess-1"}, {"principal": "u1"})
        self.assertEqual(r1["session_id"], "sess-1")
        self.assertTrue(r1["item"]["historical"])
        self.assertEqual(r1["item"]["result_id"], "res-v1")
        self.assertEqual(r1["item"]["version"], "1")
        self.assertEqual(r1["item"]["sha256"], v1_sha)

        # Unaccepted/empty draft is still rejected with 409 CANDIDATE_NOT_ACCEPTED
        with self.assertRaises(WorkshopError) as ctx_draft:
            nd.call("delivery.resolve_artifact", {"output_ref": "out:draft", "session_id": "sess-1"}, {"principal": "u1"})
        self.assertEqual((ctx_draft.exception.status, ctx_draft.exception.code), (409, "CANDIDATE_NOT_ACCEPTED"))


if __name__ == "__main__":
    unittest.main()
