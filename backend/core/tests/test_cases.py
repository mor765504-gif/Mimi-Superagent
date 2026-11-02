"""S1 component acceptance using TEST-ONLY dispatch injection.

Case tools are deliberately unregistered. Injection into the scoped context
command map exercises Store.command's real lock/BEGIN/commit/rollback; it does
not prove registry, socket, MCP or live acceptance. No substitute persistence.
"""
import importlib
import hashlib
import socket
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts as c, context
from assisthub_core.store import Store

NOW = datetime(2026, 10, 7, 4, tzinfo=timezone.utc)


def cases():
    return importlib.import_module("assisthub_core.cases")


def intent(key="create", **changes):
    return {"kind": "visa", "subject": "Visa application", "lifecycle": "open",
            "outcome": None, "request_key": key, **changes}


class CaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="assisthub-s1-")
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "core.db", self.root / "blobs")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def command(self, name, args, *, owner="legacy", scope="shared", now=NOW):
        # TEST-ONLY: route lane callables through the real scoped Store branch.
        with patch.dict(context.COMMANDS, cases().COMMANDS):
            return self.store.command(name, args, now, owner_ref=owner, scope=scope)

    def mutate(self, fn, *, owner="legacy", scope="shared", now=NOW):
        with patch.dict(context.COMMANDS, {"s1_test_only": fn}):
            return self.store.command("s1_test_only", {}, now, owner_ref=owner, scope=scope)

    def create(self, key="create", **kwargs):
        return self.command("record_case", intent(key), **kwargs)["case"]

    def update(self, item, key="update", **changes):
        return self.command("update_case", {"case_id": item["case_id"],
            "expected_version": item["version"], "request_key": key, **changes})

    def link(self, item, kind, target, *, relation_type="step", source_ref=None,
             owner="legacy", scope="shared"):
        args = {"case_id": item["case_id"], "object_kind": kind, "object_id": target,
                "relation_type": relation_type, "source_ref": source_ref}
        return self.mutate(lambda conn, args_unused, now, **binding:
            cases().link_case_object(conn, args, now, **binding), owner=owner, scope=scope)

    def counts(self):
        return tuple(self.store.conn.execute("SELECT count(*) FROM " + table).fetchone()[0]
                     for table in ("cases", "case_events", "case_relations"))

    def test_create_scoped_full_row_and_durable_original_receipt(self):
        args = intent(subject="  Visa\n application  ", kind="visa_2026")
        result = self.command("record_case", args, owner="alice", scope="admin")
        item = result["case"]
        self.assertEqual((result["applied"], result["reason"]), (True, None))
        self.assertEqual((item["kind"], item["subject"], item["lifecycle"], item["outcome"],
                          item["version"], item["owner_ref"], item["scope"]),
                         ("visa_2026", "Visa application", "open", None, 1, "alice", "admin"))
        self.assertEqual((item["created_at"], item["updated_at"]), (NOW.isoformat(), NOW.isoformat()))
        stored = self.store.conn.execute("SELECT receipt_json FROM case_events").fetchone()[0]
        self.assertEqual(json.loads(stored), result)
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_decision_close_and_reopen_are_explicit_versioned_changes(self):
        item = self.create()
        decided = self.update(item, "decision", outcome="granted")["case"]
        self.assertEqual((decided["lifecycle"], decided["outcome"], decided["version"]),
                         ("open", "granted", 2))
        closed = self.update(decided, "close", lifecycle="closed")["case"]
        self.assertEqual((closed["lifecycle"], closed["outcome"], closed["version"]),
                         ("closed", "granted", 3))
        opened = self.update(closed, "reopen", lifecycle="open", outcome=None)["case"]
        self.assertEqual((opened["lifecycle"], opened["outcome"], opened["version"]), ("open", None, 4))
        self.assertEqual(opened["created_at"], item["created_at"])

    def test_scope_closed_filter_and_deterministic_read_order(self):
        a = self.create("a", owner="alice", scope="admin")
        self.create("b", owner="bob", scope="admin")
        self.create("c", owner="alice", scope="school")
        d = self.create("d", owner="alice", scope="admin")
        self.command("update_case", {"case_id": d["case_id"], "expected_version": 1,
            "request_key": "close", "lifecycle": "closed"}, owner="alice", scope="admin")
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="alice", scope="admin"), [a])
        rows = cases().get_cases(self.store.conn, True, owner_ref="alice", scope="admin")
        self.assertEqual([r["case_id"] for r in rows], sorted([a["case_id"], d["case_id"]]))
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="unknown", scope="admin"), [])
        with self.assertRaises(c.ContractError):
            cases().get_cases(self.store.conn, "false", owner_ref="alice", scope="admin")

    def test_replay_original_create_after_updates_and_restart(self):
        args = intent()
        original = self.command("record_case", args)
        self.update(original["case"], outcome="rejected", lifecycle="closed")
        self.store.close()
        self.store = Store(self.root / "core.db", self.root / "blobs")
        replay = self.command("record_case", dict(args, subject=" Visa   application "), now=NOW + timedelta(days=1))
        self.assertEqual(replay, original)
        self.assertEqual(self.counts(), (1, 2, 0))

    def test_replay_original_update_before_current_cas_checks(self):
        item = self.create()
        args = {"case_id": item["case_id"], "expected_version": 1,
                "request_key": "decide", "outcome": "granted"}
        original = self.command("update_case", args)
        self.update(original["case"], "close", lifecycle="closed")
        self.assertEqual(self.command("update_case", args, now=NOW + timedelta(hours=1)), original)
        self.assertEqual(self.counts(), (1, 3, 0))
        saved = self.store.conn.execute("SELECT receipt_json FROM case_events WHERE request_key='decide'").fetchone()[0]
        self.assertEqual(json.loads(saved), original)

    def test_changed_intent_same_key_refuses_without_new_success(self):
        item = self.create()
        for change in ({"subject": "Other"}, {"kind": "travel"}, {"lifecycle": "closed"},
                       {"outcome": "granted"}):
            with self.subTest(change=change):
                self.assertEqual(self.command("record_case", intent(**change)),
                                 {"applied": False, "reason": "idempotency_conflict"})
        args = {"case_id": item["case_id"], "expected_version": 1,
                "request_key": "decision", "outcome": "granted"}
        self.command("update_case", args)
        other = self.create("other")
        for change in ({"expected_version": 2}, {"case_id": other["case_id"]},
                       {"outcome": "rejected"}, {"lifecycle": "open"}):
            with self.subTest(change=change):
                self.assertEqual(self.command("update_case", {**args, **change}),
                                 {"applied": False, "reason": "idempotency_conflict"})
        self.assertEqual(self.counts(), (2, 3, 0))
        self.assertEqual(self.command("update_case", {**args, "request_key": "create"})["reason"],
                         "idempotency_conflict")

    def test_same_request_key_is_isolated_by_both_host_dimensions(self):
        items = [self.create(owner=o, scope=s) for o, s in
                 (("alice", "admin"), ("bob", "admin"), ("alice", "school"))]
        self.assertEqual(len({i["case_id"] for i in items}), 3)
        self.assertEqual(self.counts(), (3, 3, 0))

    def test_missing_target_wrong_owner_and_scope_refuse(self):
        item = self.create(owner="alice", scope="admin")
        args = {"case_id": item["case_id"], "expected_version": 1,
                "request_key": "change", "subject": "Changed"}
        for owner, scope, reason in (("bob", "admin", "authority_unavailable"),
                                     ("alice", "school", "authority_unavailable")):
            self.assertEqual(self.command("update_case", args, owner=owner, scope=scope),
                             {"applied": False, "reason": reason})
        self.assertEqual(self.command("update_case", {**args, "case_id": "missing"},
                         owner="alice", scope="admin"), {"applied": False, "reason": "not_found"})
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_stale_cas_has_no_row_or_receipt_change(self):
        item = self.create()
        current = self.update(item, subject="Updated")["case"]
        refused = self.update(item, "stale-close", lifecycle="closed")
        self.assertEqual(refused, {"applied": False, "reason": "version_conflict",
                                  "case": current})
        self.assertEqual(self.counts(), (1, 2, 0))
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="legacy", scope="shared"), [current])

    def test_update_strict_integer_cas_and_exact_patch_structure(self):
        item = self.create()
        base = {"case_id": item["case_id"], "expected_version": 1, "request_key": "bad", "subject": "New"}
        invalid = [{**base, "expected_version": v} for v in (True, False, "1", 1.0, None, 0, -1)]
        invalid += [{k: v for k, v in base.items() if k != "expected_version"},
                    {k: v for k, v in base.items() if k != "subject"},
                    {**base, "owner_ref": "model"}, {**base, "scope": "model"},
                    {**base, "metadata": {}}, {**base, "version": 8}, {**base, "lifecycle": "acknowledged"}]
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(c.ContractError):
                self.command("update_case", args)
            self.assertFalse(self.store.conn.in_transaction)
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_create_rejects_labels_unbounded_subject_and_model_authority(self):
        invalid = [{"kind": ""}, {"kind": "Bad"}, {"kind": "admin-x"}, {"outcome": "APPROVED"},
                   {"subject": " "}, {"subject": "a" * 501}, {"lifecycle": "submitted"},
                   {"request_key": " "}, {"request_key": "a" * 257}, {"owner_ref": "model"},
                   {"scope": "model"}, {"case_id": "model"}, {"case_steps": []}, {"metadata": {}}]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(c.ContractError):
                self.command("record_case", intent(**change))
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_all_writes_require_outer_transaction(self):
        with self.assertRaises(c.ContractError):
            cases().record_case(self.store.conn, intent(), NOW, owner_ref="legacy", scope="shared")
        item = self.create()
        with self.assertRaises(c.ContractError):
            cases().update_case(self.store.conn, {"case_id": item["case_id"], "expected_version": 1,
                "request_key": "up", "subject": "New"}, NOW, owner_ref="legacy", scope="shared")
        with self.assertRaises(c.ContractError):
            cases().link_case_object(self.store.conn, {"case_id": item["case_id"], "object_kind": "task",
                "object_id": "missing", "relation_type": "step", "source_ref": None}, NOW,
                owner_ref="legacy", scope="shared")

    def test_later_typed_refusal_rolls_back_case_receipt_and_relation(self):
        target = self.store.command("record_task", {"title": "Existing step"}, NOW)["task"]
        def batch(conn, args, now, **binding):
            item = cases().record_case(conn, intent(), now, **binding)["case"]
            cases().link_case_object(conn, {"case_id": item["case_id"], "object_kind": "task",
                "object_id": target["task_id"], "relation_type": "step", "source_ref": None}, now, **binding)
            cases().update_case(conn, {"case_id": item["case_id"], "expected_version": 99,
                "request_key": "bad", "lifecycle": "closed"}, now, **binding)
        result = self.mutate(batch)
        self.assertEqual(result["reason"], "version_conflict")
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)
        self.assertFalse(self.store.conn.in_transaction)

    def test_unexpected_failure_during_receipt_save_rolls_back_row(self):
        with patch("assisthub_core.case_persistence.save_case_receipt", side_effect=RuntimeError("disk failure")):
            with self.assertRaisesRegex(RuntimeError, "disk failure"):
                self.command("record_case", intent())
        self.assertEqual(self.counts(), (0, 0, 0))
        item = self.create()
        with patch("assisthub_core.case_persistence.save_case_receipt", side_effect=RuntimeError("disk failure")):
            with self.assertRaises(RuntimeError):
                self.update(item, lifecycle="closed")
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="legacy", scope="shared"), [item])

    def test_legacy_task_waiting_event_links_and_exact_relation_retry(self):
        item = self.create()
        task = self.store.command("record_task", {"title": "Supply evidence"}, NOW)["task"]
        waiting = self.store.command("record_waiting", {"subject": "Await decision"}, NOW)["waiting"]
        event = self.store.command("record_event", {"title": "Appointment",
            "starts_at": "2026-10-08T09:00:00+08:00", "ends_at": "2026-10-08T10:00:00+08:00"}, NOW)["event"]
        for kind, target in (("task", task["task_id"]), ("waiting", waiting["waiting_id"]),
                             ("event", event["event_id"])):
            first = self.link(item, kind, target, source_ref="manual:source")
            self.assertEqual(self.link(item, kind, target, source_ref="manual:source"), first)
        self.assertEqual(self.counts(), (1, 1, 3))
        rows = cases().get_case_relations(self.store.conn, item["case_id"], owner_ref="legacy", scope="shared")
        self.assertEqual({r["object_kind"] for r in rows}, {"task", "waiting", "event"})
        self.assertEqual(self.store.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_relation_type_and_provenance_are_distinct_intent(self):
        item = self.create()
        task = self.store.command("record_task", {"title": "Step"}, NOW)["task"]
        first = self.link(item, "task", task["task_id"])
        self.assertEqual(self.link(item, "task", task["task_id"]), first)
        second = self.link(item, "task", task["task_id"], relation_type="supporting_2026")
        third = self.link(item, "task", task["task_id"], source_ref="gmail:other")
        self.assertEqual(len({r["relation"]["relation_id"] for r in (first, second, third)}), 3)

    def test_relation_authority_uses_real_context_binding_not_source_locator(self):
        item = self.create(owner="alice", scope="admin")
        good = self.store.command("upsert_context", {"subject_key": "good", "summary": "Submitted"}, NOW,
                                  owner_ref="alice", scope="admin")["context"]
        wrong_owner = self.store.command("upsert_context", {"subject_key": "bad", "summary": "Other"}, NOW,
                                         owner_ref="bob", scope="admin")["context"]
        wrong_scope = self.store.command("upsert_context", {"subject_key": "bad", "summary": "Other"}, NOW,
                                         owner_ref="alice", scope="school")["context"]
        self.assertTrue(self.link(item, "context", good["context_id"], relation_type="admin_phase",
                                  owner="alice", scope="admin")["applied"])
        for ctx in (wrong_owner, wrong_scope):
            self.assertEqual(self.link(item, "context", ctx["context_id"], source_ref="alice:admin:trusted",
                             owner="alice", scope="admin")["reason"], "authority_unavailable")
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_unscoped_and_unresolved_targets_refuse_without_success(self):
        item = self.create(owner="alice", scope="admin")
        task = self.store.command("record_task", {"title": "Legacy task"}, NOW)["task"]
        for kind, target, reason in (("task", task["task_id"], "authority_unavailable"),
                                     ("waiting", "anything", "authority_unavailable"),
                                     ("event", "anything", "authority_unavailable"),
                                     ("material", "anything", "authority_unavailable"),
                                     ("evidence", "anything", "authority_unavailable"),
                                     ("context", "missing", "not_found")):
            with self.subTest(kind=kind):
                self.assertEqual(self.link(item, kind, target, owner="alice", scope="admin"),
                                 {"applied": False, "reason": reason})
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_material_relation_uses_current_core_ticket_at_read(self):
        from assisthub_core.material_authority import MaterialAuthority
        from assisthub_core.notification_delivery import NotificationFence
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        key = b'x' * 32
        signer = TurnSigner(key, owner='owner', chat='chat')
        authority = MaterialAuthority(TurnVerifier(key, owner='owner', chat='chat'))
        authority.effect_fence = NotificationFence(self.store.db_path + '.notification-fence')
        source, peer = socket.socketpair()
        self.addCleanup(source.close)
        self.addCleanup(peer.close)
        self.addCleanup(lambda: (setattr(authority, 'effect_fence', None), authority.close()))
        event = dict(sender='owner', chat='chat', profile='secretary-school',
                     event_id='request-1', text='Read this attachment')
        ref = dict(source_ref={'surface':'school-lark', 'event_id':'request-1'},
                   revision='request-1', sha256=hashlib.sha256(b'synthetic').hexdigest(),
                   mime='image/png', original_name=None, blob_ref='blob:school-media/'+('a'*64),
                   fetched_at='2026-10-09T00:00:00Z', locators=[], kind='original')
        challenge = authority.call('challenge', {}, source)
        payload = dict(challenge=challenge, materials=[ref], actions=['read'])
        binding = authority.call('issue', dict(payload=payload, credential=signer.issue(event, 'material_issue', payload)), source)
        payload = dict(binding=binding, material=ref, action='read', tool='inspect_media', arguments={'material_ref':ref})
        ticket = authority.call('begin', dict(payload=payload, credential=signer.issue(event, 'material_read', payload)), source)['ticket']
        host_map = {(kind, 'doc'): dict(owner_ref='alice', scope='admin', binding=binding,
                                        material=ref, ticket=ticket) for kind in ('material', 'evidence')}
        item = self.create(owner='alice', scope='admin')
        def link(kind, target='doc'):
            args = dict(case_id=item['case_id'], object_kind=kind, object_id=target,
                        relation_type='step', source_ref='source')
            return self.mutate(lambda conn, unused, now, **kw: cases().link_case_object(
                conn, args, now, authority=authority, host_map=host_map, **kw), owner='alice', scope='admin')
        def read(kind, target='doc', owner='alice', scope='admin', callback=lambda material: material['sha256']):
            return cases().read_case_material(self.store.conn, item['case_id'], kind, target,
                owner_ref=owner, scope=scope, authority=authority, host_map=host_map, read_target=callback)
        for kind in ('material', 'evidence'):
            first = link(kind)
            self.assertTrue(first['applied'])
            self.assertEqual(link(kind), first)
            self.assertEqual(read(kind), ref['sha256'])
            self.assertEqual(link(kind, 'missing')['reason'], 'authority_unavailable')
            with self.assertRaises(c.CommandAbort): read(kind, 'missing')
            with self.assertRaises(c.CommandAbort): read(kind, owner='bob')
            with self.assertRaises(c.CommandAbort): read(kind, scope='other')
            saved = host_map[(kind, 'doc')]
            for changed in (dict(saved, material=dict(ref, revision='wrong')),
                            dict(saved, scope='other'), dict(saved, owner_ref='bob')):
                host_map[(kind, 'doc')] = changed
                with self.assertRaises(c.CommandAbort): read(kind)
            host_map[(kind, 'doc')] = saved
        # A mapping can change between lookups without taking authority.lock.
        # The callback must only see the exact ref checked against the ticket,
        # even though the later change check rejects the result.
        class ChangingMap:
            def __init__(self, first, second):
                self.first, self.second, self.lookups = first, second, 0

            def __getitem__(self, key):
                self.lookups += 1
                return self.first if self.lookups == 1 else self.second

            def get(self, key):
                return self[key]

        granted = host_map[('material', 'doc')]
        changed = dict(granted, material=dict(ref, revision='ungranted'))
        changing = ChangingMap(granted, changed)
        observed = []
        with self.assertRaises(c.CommandAbort):
            cases().read_case_material(self.store.conn, item['case_id'], 'material', 'doc',
                owner_ref='alice', scope='admin', authority=authority, host_map=changing,
                read_target=lambda material: observed.append(material))
        self.assertEqual(observed, [ref])
        self.assertEqual(changing.lookups, 2)

        # A callback cannot modify the snapshot used by the post-read check.
        def mutate_callback_ref(material):
            material['revision'] = 'callback-change'
            return 'read'
        self.assertEqual(read('material', callback=mutate_callback_ref), 'read')
        self.assertEqual(host_map[('material', 'doc')]['material'], ref)
        from assisthub_core.admin_cases import read_admin_case
        view = read_admin_case(self.store.conn, item['case_id'], owner_ref='alice', scope='admin',
                               authority=authority, host_map=host_map)
        self.assertNotIn('admin_material_authority_unavailable', view['gaps'])
        self.assertNotIn('admin_evidence_authority_unavailable', view['gaps'])
        payload = {'binding': binding}
        stop = dict(event, event_id='stop-1', text='/stop')
        def revoke_during_read(material):
            authority.call('revoke', dict(payload=payload,
                credential=signer.issue(stop, 'material_revoke', payload)), source)
            return 'must not escape'
        with self.assertRaises(c.CommandAbort): read('material', callback=revoke_during_read)
        called = []
        for kind in ('material', 'evidence'):
            self.assertEqual(link(kind)['reason'], 'authority_unavailable')
            with self.assertRaises(c.CommandAbort): read(kind, callback=lambda ref: called.append(ref))
        self.assertEqual(called, [])
        view = read_admin_case(self.store.conn, item['case_id'], owner_ref='alice', scope='admin',
                               authority=authority, host_map=host_map)
        self.assertIn('admin_material_authority_unavailable', view['gaps'])
        self.assertIn('admin_evidence_authority_unavailable', view['gaps'])
        # Metadata remains Case-authorized, even after target revocation.
        self.assertEqual(len(cases().get_case_relations(self.store.conn, item['case_id'], owner_ref='alice', scope='admin')), 2)
        self.assertEqual(self.counts(), (1, 1, 2))

    def test_relation_source_case_authority_and_structure_are_checked(self):
        item = self.create(owner="alice", scope="admin")
        self.assertEqual(self.link(item, "context", "missing", owner="bob", scope="admin")["reason"],
                         "authority_unavailable")
        for change in ({"object_kind": "sql"}, {"relation_type": "bad-type"}, {"source_ref": " "},
                       {"owner_ref": "alice"}, {"object_id": " "}):
            args = {"case_id": item["case_id"], "object_kind": "context", "object_id": "missing",
                    "relation_type": "step", "source_ref": None, **change}
            with self.subTest(change=change), self.assertRaises(c.ContractError):
                self.mutate(lambda conn, unused, now, **binding:
                    cases().link_case_object(conn, args, now, **binding), owner="alice", scope="admin")
        with self.assertRaises(c.CommandAbort):
            cases().get_case_relations(self.store.conn, item["case_id"], owner_ref="bob", scope="admin")
        self.assertEqual(self.counts(), (1, 1, 0))

    def test_closing_one_step_or_case_never_closes_sibling_work(self):
        a, b = self.create("a"), self.create("b")
        tasks = [self.store.command("record_task", {"title": name}, NOW)["task"] for name in ("A", "B")]
        waits = [self.store.command("record_waiting", {"subject": name, "counterparty": "Same office"}, NOW)["waiting"]
                 for name in ("Wait A", "Wait B")]
        for item, task, waiting in zip((a, b), tasks, waits):
            self.link(item, "task", task["task_id"])
            self.link(item, "waiting", waiting["waiting_id"])
        self.store.command("complete_task", {"task_id": tasks[0]["task_id"]}, NOW)
        self.assertEqual(len(cases().get_cases(self.store.conn, owner_ref="legacy", scope="shared")), 2)
        self.update(a, lifecycle="closed", outcome="granted")
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="legacy", scope="shared"), [b])
        self.assertEqual(self.store.conn.execute("SELECT status FROM tasks WHERE task_id=?", (tasks[1]["task_id"],)).fetchone()[0], "open")
        self.assertEqual([r[0] for r in self.store.conn.execute("SELECT status FROM waiting")], ["waiting", "waiting"])
        self.assertEqual(len(cases().get_case_relations(self.store.conn, b["case_id"], owner_ref="legacy", scope="shared")), 2)

    def test_phase_builder_is_finite_evidence_backed_and_separate_from_lifecycle(self):
        item = self.create(owner="alice", scope="admin")
        self.assertEqual(cases().ADMIN_PHASES, ("preparing", "submitted", "acknowledged", "needs_more",
                                              "processing", "decided", "closed"))
        for phase in cases().ADMIN_PHASES:
            args = cases().admin_phase_context_args(item["case_id"], phase, source_ref="manual:evidence",
                                                    expected_version=0, request_key="phase-" + phase)
            self.assertEqual((args["subject_key"], args["domain"], args["summary"]),
                             ("case:" + item["case_id"] + ":admin_phase", "admin_phase", phase))
            self.assertEqual(args["expected_version"], 0)
            self.assertNotIn("owner_ref", args)
        args = cases().admin_phase_context_args(item["case_id"], "acknowledged", source_ref="gmail:message",
                                                expected_version=0, request_key="ack")
        ctx = self.store.command("upsert_context", args, NOW, owner_ref="alice", scope="admin")["context"]
        self.link(item, "context", ctx["context_id"], relation_type="admin_phase", source_ref="gmail:message",
                  owner="alice", scope="admin")
        self.assertEqual(cases().get_cases(self.store.conn, owner_ref="alice", scope="admin"), [item])
        for changes in ({"phase": "approved"}, {"source_ref": None}, {"source_ref": " "},
                        {"expected_version": True}, {"expected_version": "1"}, {"expected_version": -1},
                        {"request_key": " "}):
            kwargs = {"phase": "submitted", "source_ref": "manual:source", "expected_version": 0,
                      "request_key": "phase", **changes}
            with self.subTest(changes=changes), self.assertRaises(c.ContractError):
                cases().admin_phase_context_args(item["case_id"], **kwargs)

    def test_host_binding_and_aware_time_are_required(self):
        for owner, scope in ((None, "shared"), (" ", "shared"), ("legacy", "")):
            with self.assertRaises(c.ContractError):
                self.command("record_case", intent(), owner=owner, scope=scope)
        with self.assertRaises(c.ContractError):
            self.command("record_case", intent(), now=NOW.replace(tzinfo=None))
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_equal_patch_is_a_new_version_but_same_request_replays(self):
        item = self.create()
        args = {"case_id": item["case_id"], "expected_version": 1,
                "request_key": "confirm", "subject": item["subject"]}
        receipt = self.command("update_case", args)
        self.assertEqual(receipt["case"]["version"], 2)
        self.assertEqual(self.command("update_case", args), receipt)
        self.assertEqual(self.counts(), (1, 2, 0))

    def test_checkpoint_does_not_register_public_tools_or_link_command(self):
        # D15 integration supersedes the S1 unregistered checkpoint.
        self.assertEqual(set(cases().COMMANDS), {"record_case", "update_case"})
        for name in ("record_case", "update_case", "get_cases"):
            self.assertIn(name, c.NAMED_TOOLS)
        for name in ("link_case", "link_case_object", "apply_interpretation"):
            self.assertNotIn(name, c.NAMED_TOOLS)
            if name == "apply_interpretation":
                before = self.store.conn.total_changes
                with self.assertRaisesRegex(c.ContractError, "^proposal fields mismatch$"):
                    self.store.command(name, {}, NOW)
                self.assertEqual(self.store.conn.total_changes, before)
                self.assertFalse(self.store.conn.in_transaction)
            else:
                with self.assertRaises(KeyError):
                    self.store.command(name, {}, NOW)


if __name__ == "__main__":
    unittest.main()
