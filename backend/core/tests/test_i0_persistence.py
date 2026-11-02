"""D02 outer-transaction abort, through an existing test-only command seam.

No Case commands or interpretation evaluator are registered by this test. The
injected command calls real task commands to prove rollback of earlier effects.
"""
import tempfile
import copy
import json
import sqlite3
import unittest
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from assisthub_core import contracts as c
from assisthub_core import tasks
from assisthub_core.store import Store


NOW = datetime(2026, 10, 7, tzinfo=timezone.utc)


def proposal(**changes):
    value = {
        "request_key": "interpretation-parent", "proposal_hash": "0" * 64,
        "observation_refs": [{"source": "gmail", "idempotency_key": "gmail:fixture",
                              "version": 1, "content_hash": "sha256:" + "a" * 64}],
        "expected_versions": [],
        "effects": [{"type": "record_task", "args": {"title": "fixture"}}],
    }
    value.update(changes)
    value["proposal_hash"] = c.interpretation_proposal_hash(value)
    return value


def persistence():
    from assisthub_core import case_persistence
    return case_persistence


def seed_case(conn, case_id="case-a", *, owner_ref="legacy", scope="shared"):
    conn.execute("INSERT INTO cases VALUES (?,?,?,'open',NULL,1,?,?,?,?)",
                 (case_id, "admin", "fixture", NOW.isoformat(), NOW.isoformat(), owner_ref, scope))
    return persistence().load_case(conn, case_id, owner_ref=owner_ref, scope=scope)


def record_intent(**changes):
    result = {"request_key": "case-parent", "kind": "admin", "subject": "fixture",
              "lifecycle": "open", "outcome": None}
    result.update(changes)
    return result


class D10PureContractTest(unittest.TestCase):
    def test_extensible_labels_lifecycle_subject_and_model_binding(self):
        self.assertEqual(c.validate_case({"kind": "visa_2026", "subject": "  example  ",
            "lifecycle": "closed", "outcome": "granted"})["subject"], "example")
        for label in ("", "A", "a-b", "a" * 65, "0abc", None, "é", "a\n"):
            for fn in (c.validate_case_kind, c.validate_relation_type):
                with self.subTest(label=label, fn=fn.__name__), self.assertRaises(c.ContractError):
                    fn(label)
        self.assertIsNone(c.validate_case_outcome(None))
        for changes in ({"subject": " \t"}, {"subject": "a" * 501}, {"lifecycle": "approved"},
                        {"owner_ref": "model"}, {"scope": "model"}, {"kind": "bad-kind"}):
            with self.subTest(changes=changes), self.assertRaises(c.ContractError):
                c.validate_case({"kind": "admin", "subject": "valid", "lifecycle": "open",
                                 "outcome": None, **changes})

    def test_relation_structure_not_business_authority(self):
        for kind in ("task", "waiting", "event", "context", "material", "evidence"):
            args = {"case_id": "c", "object_kind": kind, "object_id": "o",
                    "relation_type": "supporting_2026", "source_ref": None}
            self.assertEqual(c.validate_case_relation(args), args)
        for changes in ({"object_kind": "sql"}, {"object_id": " "}, {"relation_type": "bad-type"},
                        {"source_ref": 1}, {"owner_ref": "model"}):
            with self.subTest(changes=changes), self.assertRaises(c.ContractError):
                c.validate_case_relation({**args, **changes})

    def test_proposal_hash_sorts_refs_and_versions_but_preserves_effect_order(self):
        # Independently computed SHA-256 fixture pins the shared JSON/hash seam.
        self.assertEqual(proposal()["proposal_hash"],
                         "b657cb6900179e9a0e3298933edd61b72871901aef244ac5909c661e2513bcd8")
        ref2 = {"source": "manual", "idempotency_key": "manual:fixture", "version": 2,
                "content_hash": "sha256:" + "b" * 64}
        refs = proposal()["observation_refs"] + [ref2]
        versions = [{"object_kind": "task", "object_id": "t", "version": 1},
                    {"object_kind": "case", "object_id": "c", "version": 2}]
        effects = [{"type": "complete_task", "args": {"task_id": "t"}},
                   {"type": "reschedule_task", "args": {"task_id": "t", "due": None}}]
        a = proposal(observation_refs=refs, expected_versions=versions, effects=effects)
        b = proposal(observation_refs=list(reversed(refs)), expected_versions=list(reversed(versions)), effects=effects,
                     request_key="another")
        self.assertEqual(a["proposal_hash"], b["proposal_hash"])
        self.assertNotEqual(a["proposal_hash"], proposal(observation_refs=refs, expected_versions=versions,
            effects=list(reversed(effects)))["proposal_hash"])
        self.assertEqual(c.validate_interpretation_proposal(a), a)
        self.assertEqual(set(c.canonical_interpretation_intent(a)),
                         {"observation_refs", "expected_versions", "effects"})
        changed = copy.deepcopy(a)
        changed["expected_versions"][0]["version"] += 1
        with self.assertRaises(c.ContractError):
            c.validate_interpretation_proposal(changed)

    def test_finite_effects_and_no_model_child_keys_or_bindings(self):
        for name in ("record_task", "complete_task", "record_waiting", "update_waiting",
                     "record_event", "update_case", "link_case", "reschedule_task"):
            self.assertEqual(c.validate_interpretation_proposal(proposal(effects=[{"type": name, "args": {}}]))
                             ["effects"][0]["type"], name)
        bad = [{"type": "execute_approved_action", "args": {}}, {"type": "run_sql", "args": {}},
               {"type": "record_task", "args": {}, "extra": 1}]
        for key in ("owner_ref", "scope", "request_key"):
            bad.append({"type": "record_task", "args": {key: "model"}})
        for effect in bad:
            with self.subTest(effect=effect), self.assertRaises(c.ContractError):
                c.validate_interpretation_proposal(proposal(effects=[effect]))

    def test_proposal_strict_fields_bounds_hashes_and_positive_integer_versions(self):
        good = proposal()
        cases = [dict(good, owner_ref="model"), dict(good, scope="model"), dict(good, request_key=" "),
                 dict(good, request_key="a" * 257), dict(good, proposal_hash="A" * 64),
                 dict(good, observation_refs=[]), dict(good, effects=[]),
                 dict(good, effects=good["effects"] * 65),
                 dict(good, observation_refs=good["observation_refs"] * 129),
                 dict(good, expected_versions=[{"object_kind": "task", "object_id": str(n), "version": 1}
                                               for n in range(129)])]
        for version in (True, False, 0, -1, 1.0, "1"):
            cases.append(dict(good, observation_refs=[{**good["observation_refs"][0], "version": version}]))
            cases.append(dict(good, expected_versions=[{"object_kind": "case", "object_id": "c", "version": version}]))
        for ref in ({**good["observation_refs"][0], "source": "unknown"},
                    {**good["observation_refs"][0], "content_hash": "sha256:" + "A" * 64},
                    {**good["observation_refs"][0], "idempotency_key": " "},
                    {**good["observation_refs"][0], "extra": 1}):
            cases.append(dict(good, observation_refs=[ref]))
        duplicate = {"object_kind": "case", "object_id": "c", "version": 1}
        cases.append(dict(good, expected_versions=[duplicate, duplicate]))
        cases.append(dict(good, expected_versions=[dict(duplicate, object_kind="material")]))
        for value in cases:
            with self.subTest(value=value), self.assertRaises(c.ContractError):
                c.validate_interpretation_proposal(value)

    def test_child_key_is_canonical_scoped_and_indexed(self):
        fn = c.derived_child_request_key
        one = fn("parent", 0, owner_ref="legacy", scope="shared")
        self.assertEqual(one, fn("parent", 0, owner_ref="legacy", scope="shared"))
        self.assertLessEqual(len(one), 256)
        for key, index, owner, scope in (("parent", 1, "legacy", "shared"),
                                       ("parent", 0, "other", "shared"),
                                       ("parent", 0, "legacy", "other"),
                                       ("other", 0, "legacy", "shared")):
            self.assertNotEqual(one, fn(key, index, owner_ref=owner, scope=scope))
        for index in (True, -1, 64, 1.0):
            with self.subTest(index=index), self.assertRaises(c.ContractError):
                fn("parent", index, owner_ref="legacy", scope="shared")

    def test_malformed_json_and_missing_fields_fail_with_contract_error(self):
        good = proposal()
        values = [None, [], {}, {k: v for k, v in good.items() if k != "proposal_hash"}]
        for args in ({"due": float("nan")}, {"due": float("inf")}, {1: "bad"},
                     {"nested": {"scope": "model"}}, {"value": object()}):
            values.append({**good, "effects": [{"type": "reschedule_task", "args": args}]})
        for value in values:
            with self.subTest(value=value), self.assertRaises(c.ContractError):
                c.validate_interpretation_proposal(value)


class CaseReceiptPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "core.db"
        self.blobs = Path(self.temp.name) / "blobs"
        self.store = Store(self.db, self.blobs)
        self.addCleanup(lambda: self.store.close() if self.store is not None else None)

    def mutate(self, fn, *, owner_ref="legacy", scope="shared"):
        def injected(conn, args, now):
            return fn(conn, now)
        with patch.dict(tasks.COMMANDS, {"record_task": injected}):
            return self.store.command("record_task", {}, NOW, owner_ref=owner_ref, scope=scope)

    def test_exact_case_receipt_replays_original_after_later_mutation_and_reopen(self):
        p = persistence()
        intent = record_intent()
        original = self.mutate(lambda conn, now: self.save_seed(conn, now, intent))
        update = {"request_key": "update-parent", "case_id": "case-a", "expected_version": 1,
                  "lifecycle": "closed", "outcome": "granted"}
        def update_rows(conn, now):
            conn.execute("UPDATE cases SET lifecycle='closed',outcome='granted',version=2 WHERE case_id='case-a'")
            result = {"applied": True, "reason": None,
                      "case": p.load_case(conn, "case-a", owner_ref="legacy", scope="shared")}
            p.save_case_receipt(conn, "update_case", update, result, now, owner_ref="legacy", scope="shared")
            return result
        updated = self.mutate(update_rows)
        self.store.close()
        self.store = Store(self.db, self.blobs)
        self.assertEqual(p.replay_case_receipt(self.store.conn, "record_case", intent,
                         owner_ref="legacy", scope="shared"), original)
        self.assertEqual(p.replay_case_receipt(self.store.conn, "update_case", update,
                         owner_ref="legacy", scope="shared"), updated)
        self.assertEqual(original["case"]["version"], 1)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM case_events").fetchone()[0], 2)
        for changed in (dict(intent, subject="changed"), dict(update, expected_version=2), dict(update, case_id="other")):
            command = "record_case" if "subject" in changed else "update_case"
            with self.subTest(changed=changed), self.assertRaises(c.CommandAbort) as error:
                p.replay_case_receipt(self.store.conn, command, changed, owner_ref="legacy", scope="shared")
            self.assertEqual(error.exception.refusal.reason, "idempotency_conflict")

    def save_seed(self, conn, now, intent, *, case_id="case-a", owner_ref="legacy", scope="shared"):
        row = seed_case(conn, case_id, owner_ref=owner_ref, scope=scope)
        result = {"applied": True, "reason": None, "case": row}
        persistence().save_case_receipt(conn, "record_case", intent, result, now, owner_ref=owner_ref, scope=scope)
        return result

    def test_case_keys_scoped_and_refused_or_forged_receipts_not_recorded(self):
        p = persistence()
        first = self.mutate(lambda conn, now: self.save_seed(conn, now, record_intent()))
        second = self.mutate(lambda conn, now: self.save_seed(conn, now, record_intent(),
                            case_id="case-b", owner_ref="other", scope="private"))
        self.assertNotEqual(first["case"]["case_id"], second["case"]["case_id"])
        self.assertIsNone(p.replay_case_receipt(self.store.conn, "record_case", record_intent(),
                         owner_ref="third", scope="private"))
        for result in ({"applied": False, "reason": "version_conflict"},
                       {"applied": True, "case": second["case"]},
                       {**first, "case": {**first["case"], "subject": "forged"}}):
            with self.subTest(result=result), self.assertRaises(c.ContractError):
                self.mutate(lambda conn, now: p.save_case_receipt(conn, "record_case",
                    record_intent(request_key="bad"), result, now, owner_ref="legacy", scope="shared"))
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM case_events").fetchone()[0], 2)

    def test_case_intent_normalization_target_version_and_bad_args(self):
        self.assertEqual(c.case_request_hash("record_case", record_intent()),
                         c.case_request_hash("record_case", record_intent(subject=" fixture ")))
        for args in (record_intent(owner_ref="model"), record_intent(request_key=" "),
                     {"request_key": "u", "case_id": "c", "expected_version": True, "lifecycle": "closed"}):
            with self.subTest(args=args), self.assertRaises(c.ContractError):
                c.case_request_hash("update_case" if "case_id" in args else "record_case", args)
        with self.assertRaises(c.ContractError):
            c.case_request_hash("arbitrary", record_intent())

    def test_relations_actual_authority_and_unavailable_material_evidence(self):
        p = persistence()
        self.mutate(lambda conn, now: seed_case(conn))
        self.mutate(lambda conn, now: seed_case(conn, "private-case", owner_ref="other", scope="private"))
        task = self.store.command("record_task", {"title": "target"}, NOW)["task"]
        context = self.store.command("upsert_context", {"subject_key": "context", "summary": "target"}, NOW,
                                     owner_ref="other", scope="private")["context"]
        args = {"case_id": "case-a", "object_kind": "task", "object_id": task["task_id"],
                "relation_type": "step", "source_ref": "manual:fixture"}
        relation = self.mutate(lambda conn, now: p.insert_case_relation(conn, args, now,
            relation_id="r1", owner_ref="legacy", scope="shared"))
        self.assertEqual(relation["object_id"], task["task_id"])
        context_args = {**args, "case_id": "private-case", "object_kind": "context", "object_id": context["context_id"]}
        self.assertEqual(self.mutate(lambda conn, now: p.insert_case_relation(conn, context_args, now,
            relation_id="r2", owner_ref="other", scope="private"))["case_id"], "private-case")
        negative = [(dict(args, case_id="private-case"), "other", "private"),
                    (context_args, "legacy", "shared"),
                    (dict(args, object_kind="context", object_id=context["context_id"]), "legacy", "shared"),
                    (dict(args, object_kind="material"), "legacy", "shared"),
                    (dict(args, object_kind="evidence"), "legacy", "shared"),
                    (dict(args, object_id="missing"), "legacy", "shared")]
        for candidate, owner, scope in negative:
            with self.subTest(candidate=candidate):
                result = self.mutate(lambda conn, now: p.insert_case_relation(conn, candidate, now,
                    relation_id="bad", owner_ref=owner, scope=scope))
                self.assertFalse(result["applied"])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM case_relations").fetchone()[0], 2)
        self.assertEqual(self.store.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_receipt_and_relations_rollback_together_on_later_abort(self):
        p = persistence()
        target = self.store.command("record_task", {"title": "retained target"}, NOW)["task"]
        def abort(conn, now):
            self.save_seed(conn, now, record_intent())
            p.insert_case_relation(conn, {"case_id": "case-a", "object_kind": "task",
                "object_id": target["task_id"], "relation_type": "step", "source_ref": None}, now,
                relation_id="rolled-back", owner_ref="legacy", scope="shared")
            raise c.CommandAbort(c.CommandRefusal("version_conflict"))
        self.assertFalse(self.mutate(abort)["applied"])
        for table in ("cases", "case_events", "case_relations"):
            self.assertEqual(self.store.conn.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(tasks._row(self.store.conn, target["task_id"]), target)
        with self.assertRaises(c.ContractError):
            p.save_case_receipt(self.store.conn, "record_case", record_intent(), {"applied": True}, NOW,
                                owner_ref="legacy", scope="shared")

    def test_late_duplicate_save_rolls_back_new_effects_without_replacing_receipt(self):
        p = persistence()
        original = self.mutate(lambda conn, now: self.save_seed(conn, now, record_intent()))
        def repeated(conn, now):
            tasks.record_task(conn, {"title": "must roll back"}, now)
            p.save_case_receipt(conn, "record_case", record_intent(), original, now,
                                owner_ref="legacy", scope="shared")
        with self.assertRaisesRegex(c.ContractError, "replay before effects"):
            self.mutate(repeated)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(p.replay_case_receipt(self.store.conn, "record_case", record_intent(),
            owner_ref="legacy", scope="shared"), original)
        value = proposal()
        self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, value, {"applied": True}, now,
                     owner_ref="legacy", scope="shared"))
        def repeated_interpretation(conn, now):
            tasks.record_task(conn, {"title": "must also roll back"}, now)
            p.save_interpretation_receipt(conn, value, {"applied": True}, now,
                                         owner_ref="legacy", scope="shared")
        with self.assertRaisesRegex(c.ContractError, "replay before effects"):
            self.mutate(repeated_interpretation)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM interpretation_receipts").fetchone()[0], 1)

    def test_all_unscoped_effects_refused_outside_legacy_shared(self):
        p = persistence()
        names = ("record_task", "complete_task", "reschedule_task", "record_waiting", "update_waiting", "record_event")
        for name in names:
            for owner, scope in (("other", "shared"), ("legacy", "private")):
                with self.subTest(name=name, owner=owner, scope=scope):
                    value = proposal(request_key=name + scope + owner, effects=[{"type": name, "args": {}}])
                    result = self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, value,
                        {"applied": True}, now, owner_ref=owner, scope=scope))
                    self.assertEqual(result, {"applied": False, "reason": "authority_unavailable"})
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM interpretation_receipts").fetchone()[0], 0)

    def test_scoped_case_context_effect_authority_and_material_fail_closed(self):
        p = persistence()
        self.mutate(lambda conn, now: seed_case(conn, "private", owner_ref="other", scope="private"))
        context = self.store.command("upsert_context", {"subject_key": "bound", "summary": "context"}, NOW,
                                     owner_ref="other", scope="private")["context"]
        value = proposal(effects=[{"type": "link_case", "args": {"case_id": "private",
            "object_kind": "context", "object_id": context["context_id"], "relation_type": "phase"}}],
            expected_versions=[{"object_kind": "context", "object_id": context["context_id"], "version": 1}])
        self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, value, {"applied": True}, now,
                    owner_ref="other", scope="private"))
        negative = [(value, "legacy", "shared")]
        for kind in ("material", "evidence"):
            negative.append((proposal(request_key=kind, effects=[{"type": "link_case", "args": {
                "case_id": "private", "object_kind": kind, "object_id": "opaque"}}]), "other", "private"))
        for proposed, owner, scope in negative:
            with self.subTest(proposed=proposed):
                result = self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, proposed,
                    {"applied": True}, now, owner_ref=owner, scope=scope))
                self.assertEqual(result, {"applied": False, "reason": "authority_unavailable"})
        # Authority guard does not apply effects or fabricate real source/CAS acceptance.
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM case_relations").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM interpretation_receipts").fetchone()[0], 1)

    def test_schema_case_relation_and_interpretation_constraints(self):
        conn = self.store.conn
        self.mutate(lambda conn, now: seed_case(conn))
        base = dict(persistence().load_case(conn, "case-a", owner_ref="legacy", scope="shared"))
        for index, changes in enumerate(({"kind": "Bad"}, {"subject": " "}, {"subject": "\t\n"},
                        {"subject": "fixture\t"}, {"subject": "a" * 501},
                        {"outcome": "bad-value"}, {"lifecycle": "granted"}, {"version": 0})):
            row = {**base, "case_id": "invalid-" + str(index), **changes}
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO cases VALUES (?,?,?,?,?,?,?,?,?,?)", list(row.values()))
        for kind, case_id in (("unsupported", "case-a"), ("task", "missing")):
            with self.subTest(kind=kind, case_id=case_id), self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO case_relations VALUES ('r',?,?, 'target','step',NULL,?)",
                             (case_id, kind, NOW.isoformat()))
        value = proposal()
        self.mutate(lambda conn, now: persistence().save_interpretation_receipt(conn, value,
            {"applied": True}, now, owner_ref="legacy", scope="shared"))
        original = dict(conn.execute("SELECT * FROM interpretation_receipts").fetchone())
        for index, changes in enumerate(({"proposal_hash": "A" * 64}, {"request_key": " "}, {"request_key": "\t\n"}, {"effects_json": '[]'},
                        {"source_refs_json": '{}'}, {"receipt_json": '{"applied":false}'}, {"receipt_json": '{}'})):
            row = {**original, "request_key": "new-" + str(index), **changes}
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO interpretation_receipts VALUES (?,?,?,?,?,?,?,?)", list(row.values()))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO interpretation_receipts VALUES (?,?,?,?,?,?,?,?)", list(original.values()))

    def test_interpretation_intent_and_exact_receipt_scoped_replay_and_abort(self):
        p = persistence()
        value = proposal()
        result = {"applied": True, "reason": None, "effects": [{"task_id": "saved-result", "version": 1}]}
        self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, value, result, now,
                    owner_ref="legacy", scope="shared"))
        self.store.close()
        self.store = Store(self.db, self.blobs)
        self.assertEqual(p.replay_interpretation_receipt(self.store.conn, value,
            owner_ref="legacy", scope="shared"), result)
        row = self.store.conn.execute("SELECT * FROM interpretation_receipts").fetchone()
        self.assertEqual(json.loads(row["effects_json"]), value["effects"])
        self.assertEqual(json.loads(row["receipt_json"]), result)
        self.assertIsNone(p.replay_interpretation_receipt(self.store.conn, value,
            owner_ref="other", scope="private"))
        changed = proposal(effects=[{"type": "record_task", "args": {"title": "changed"}}])
        with self.assertRaises(c.CommandAbort) as error:
            p.replay_interpretation_receipt(self.store.conn, changed, owner_ref="legacy", scope="shared")
        self.assertEqual(error.exception.refusal.reason, "idempotency_conflict")
        self.assertFalse(self.mutate(lambda conn, now: p.save_interpretation_receipt(conn, value, result, now,
            owner_ref="other", scope="private"))["applied"])
        with self.assertRaises(c.ContractError):
            self.mutate(lambda conn, now: p.save_interpretation_receipt(conn,
                proposal(request_key="refused"), {"applied": False, "reason": "stale"}, now,
                owner_ref="legacy", scope="shared"))
        def abort(conn, now):
            p.save_interpretation_receipt(conn, proposal(request_key="rollback"), result, now,
                                         owner_ref="legacy", scope="shared")
            raise c.CommandAbort(c.CommandRefusal("version_conflict"))
        self.assertFalse(self.mutate(abort)["applied"])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM interpretation_receipts").fetchone()[0], 1)

    def test_schema_exact_event_columns_constraints_and_no_speculative_tables(self):
        conn = self.store.conn
        self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(case_events)")],
                         ["owner_ref", "scope", "request_key", "case_id", "command", "request_hash", "receipt_json", "recorded_at"])
        self.mutate(lambda conn, now: self.save_seed(conn, now, record_intent()))
        original = dict(conn.execute("SELECT * FROM case_events").fetchone())
        for index, changes in enumerate(({"command": "generic"}, {"request_key": " "}, {"request_hash": "G" * 64},
                        {"case_id": "missing"}, {"owner_ref": "wrong"}, {"receipt_json": '{}'})):
            row = {**original, "request_key": "new-" + str(index), **changes}
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO case_events VALUES (?,?,?,?,?,?,?,?)", list(row.values()))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO case_events VALUES (?,?,?,?,?,?,?,?)", list(original.values()))
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertNotIn("metadata", [r[1] for r in conn.execute("PRAGMA table_info(cases)")])
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("case_steps", names)
        self.assertNotIn("materials", names)
        self.assertNotIn("recovery_manifests", names)


class CommandRefusalContractTest(unittest.TestCase):
    def test_typed_refusal_produces_normal_business_receipt(self):
        refusal = c.CommandRefusal("not_found", {"task": None})
        self.assertEqual(refusal.to_receipt(), {
            "applied": False, "reason": "not_found", "task": None})
        abort = c.CommandAbort(refusal)
        self.assertIs(abort.refusal, refusal)
        with self.assertRaises(FrozenInstanceError):
            refusal.reason = "changed"

    def test_rejects_untyped_success_or_malformed_refusals(self):
        for value in ({"applied": False, "reason": "not_found"}, None, "not_found"):
            with self.subTest(value=value), self.assertRaises(c.ContractError):
                c.CommandAbort(value)
        for reason in ("", " \t", None, 1):
            with self.subTest(reason=reason), self.assertRaises(c.ContractError):
                c.CommandRefusal(reason)
        for details in ([], {"applied": True}, {"reason": "override"}):
            with self.subTest(details=details), self.assertRaises(c.ContractError):
                c.CommandRefusal("not_found", details)

    def test_refusal_isolated_from_later_mutation_of_input_or_receipt(self):
        details = {"task": {"version": 1}}
        refusal = c.CommandRefusal("version_conflict", details)
        details["task"]["version"] = 2
        receipt = refusal.to_receipt()
        receipt["task"]["version"] = 3
        self.assertEqual(refusal.to_receipt()["task"]["version"], 1)


class OuterCommandAbortTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "core.db"
        self.blobs = Path(self.temp.name) / "blobs"
        self.store = Store(self.db, self.blobs)
        self.addCleanup(lambda: self.store.close() if self.store is not None else None)

    def test_later_refusal_rolls_back_created_task_and_event_before_return(self):
        seen = []

        def later_refusal(conn, args, now):
            seen.append(conn.in_transaction)
            result = tasks.record_task(conn, {
                "title": "earlier effect", "request_key": "abort-create"}, now)
            self.assertTrue(result["applied"])
            result = tasks.complete_task(conn, {
                "task_id": "missing", "expected_version": 1}, now)
            self.assertFalse(result["applied"])
            raise c.CommandAbort(c.CommandRefusal(result["reason"], {"task": result["task"]}))

        with patch.dict(tasks.COMMANDS, {"record_task": later_refusal}):
            receipt = self.store.command("record_task", {}, NOW)
        self.assertEqual(seen, [True])
        self.assertEqual(receipt, {"applied": False, "reason": "not_found", "task": None})
        self.assertFalse(self.store.conn.in_transaction)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM task_events").fetchone()[0], 0)
        # The lock/transaction remains usable after the refusal.
        self.assertTrue(self.store.command("record_task", {
            "title": "later real command", "request_key": "abort-create"}, NOW)["applied"])

    def test_abort_restores_existing_object_and_event_history_across_reopen(self):
        task = self.store.command("record_task", {
            "title": "existing", "request_key": "existing"}, NOW)["task"]
        events_before = [tuple(r) for r in self.store.conn.execute("SELECT * FROM task_events")]

        def change_then_refuse(conn, args, now):
            changed = tasks.reschedule_task(conn, {
                "task_id": task["task_id"], "expected_version": 1, "due": "2026-10-10"}, now)
            self.assertTrue(changed["applied"])
            refused = tasks.complete_task(conn, {
                "task_id": task["task_id"], "expected_version": 1}, now)
            self.assertEqual(refused["reason"], "version_conflict")
            # Refusal describes failed effect; speculative post-write task data
            # is deliberately not presented as a persisted object snapshot.
            raise c.CommandAbort(c.CommandRefusal(refused["reason"], {"effect_index": 1}))

        with patch.dict(tasks.COMMANDS, {"record_task": change_then_refuse}):
            self.assertEqual(self.store.command("record_task", {}, NOW), {
                "applied": False, "reason": "version_conflict", "effect_index": 1})
        self.store.close()
        self.store = None
        with Store(self.db, self.blobs) as reopened:
            self.assertEqual(tasks._row(reopened.conn, task["task_id"]), task)
            self.assertEqual([tuple(r) for r in reopened.conn.execute("SELECT * FROM task_events")],
                             events_before)
            self.assertEqual(reopened.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_success_and_ordinary_returned_refusal_keep_existing_semantics(self):
        task = self.store.command("record_task", {"title": "positive"}, NOW)["task"]
        refused = self.store.command("complete_task", {
            "task_id": task["task_id"], "expected_version": 2}, NOW)
        self.assertEqual(refused["reason"], "version_conflict")
        self.assertEqual(tasks._row(self.store.conn, task["task_id"]), task)
        self.assertFalse(self.store.conn.in_transaction)
        self.assertTrue(self.store.command("complete_task", {
            "task_id": task["task_id"], "expected_version": 1}, NOW)["applied"])

    def test_unexpected_exception_rolls_back_and_propagates(self):
        def broken(conn, args, now):
            tasks.record_task(conn, {"title": "rolled back"}, now)
            raise RuntimeError("test failure")

        with patch.dict(tasks.COMMANDS, {"record_task": broken}):
            with self.assertRaisesRegex(RuntimeError, "test failure"):
                self.store.command("record_task", {}, NOW)
        self.assertFalse(self.store.conn.in_transaction)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM task_events").fetchone()[0], 0)

    def test_unimplemented_domain_commands_stay_unregistered(self):
        for name in ("apply_interpretation",):
            with self.subTest(name=name):
                self.assertNotIn(name, c.NAMED_TOOLS)
                before = self.store.conn.total_changes
                with self.assertRaisesRegex(c.ContractError, "^proposal fields mismatch$"):
                    self.store.command(name, {}, NOW)
                self.assertEqual(self.store.conn.total_changes, before)
                self.assertFalse(self.store.conn.in_transaction)


if __name__ == "__main__":
    unittest.main()
