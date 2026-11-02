"""Proves adapters/spool-node/spool.mjs's appendEnvelope() writes a file the
Python FileSpool can drain: same directory layout, same *.json convention,
same contract-valid envelope shape. This is what lets the WhatsApp collector
(Node, appends only) and the Lane D drainer (Python, appends + drains) share
one spool directory safely.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from assisthub_core import contracts as c
from adapters.spool import FileSpool

SPOOL_NODE_DIR = Path(__file__).resolve().parents[1] / "spool-node"
NOW = "2026-09-22T08:00:00+00:00"


class NodeAppendPythonDrainTest(unittest.TestCase):
    def setUp(self):
        if shutil.which("node") is None:
            self.skipTest("node not available on PATH")
        self.root = tempfile.mkdtemp(prefix="litpipe-spool-node-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_moodle_change_mapping_passes_node_and_core_validation(self):
        moodle = SPOOL_NODE_DIR.parents[1] / "attendance" / "moodle"
        script = dedent(
            """
            import { moodleChangeEnvelopeArgs } from %r;
            import { makeEnvelope, validateEnvelope, appendEnvelope } from %r;
            const envelopes = [];
            for (const surface of ["object", "catalog"]) {
              for (const sha256 of ["a".repeat(64), "sha256:" + "a".repeat(64)]) {
                const change = { surface, sha256, previous_sha256: "b".repeat(64),
                  object_ref: {site_ref: "s", account_ref: "a", course_id: 41, kind: "forum", object_id: 1} };
                const envelope = makeEnvelope(moodleChangeEnvelopeArgs(change, %r));
                validateEnvelope(envelope);
                await appendEnvelope(%r, "moodle", envelope);
                envelopes.push(envelope);
              }
            }
            console.log(JSON.stringify(envelopes));
            """
            % (str(moodle / "lean_mapping.mjs"), str(moodle / "lean_spool.mjs"), NOW, self.root)
        )
        result = subprocess.run(["node", "--input-type=module", "-e", script],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "stdout=%s stderr=%s" % (result.stdout, result.stderr))
        envelopes = json.loads(result.stdout)
        self.assertEqual(len(envelopes), 4)
        for envelope in envelopes:
            with self.subTest(kind=envelope["kind"], attempt_id=envelope["payload"]["attempt_id"]):
                c.validate_envelope(envelope)
                self.assertEqual(envelope["payload"]["snapshot_hash"], "sha256:" + "a" * 64)
                self.assertEqual(envelope["payload"]["previous_sha256"], "b" * 64)
        on_disk = [json.loads(p.read_text("utf-8"))
                   for p in (Path(self.root) / "moodle").glob("*.json")]
        self.assertCountEqual(on_disk, envelopes)

    def test_node_appended_envelope_is_valid_and_drainable(self):
        script = dedent(
            """
            import { appendEnvelope, makeEnvelope } from %r;
            const envelope = makeEnvelope({
              source: "whatsapp",
              sourceEventId: "1203630@g.us:3EB0ABCDEF",
              kind: "message",
              payload: { chat_jid: "1203630@g.us", text_body: "hello from node" },
              observedAt: %r,
              occurredAt: null,
            });
            await appendEnvelope(%r, "whatsapp", envelope);
            """
            % (str(SPOOL_NODE_DIR / "spool.mjs"), NOW, self.root)
        )
        script_path = Path(self.root) / "append_one.mjs"
        script_path.write_text(script, encoding="utf-8")
        result = subprocess.run(["node", str(script_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, "stdout=%s stderr=%s" % (result.stdout, result.stderr))

        # The Python spool must see exactly the file Node wrote, as a
        # contract-valid envelope, at the *.json convention it expects.
        spool = FileSpool(self.root, "whatsapp")
        self.assertEqual(spool.status()["queued"], 1)
        files = spool._envelope_files()
        self.assertEqual(len(files), 1)
        on_disk = json.loads(files[0].read_text("utf-8"))
        c.validate_envelope(on_disk)  # raises ContractError if malformed
        self.assertEqual(on_disk["source_event_id"], "1203630@g.us:3EB0ABCDEF")
        self.assertEqual(on_disk["idempotency_key"], "whatsapp:1203630@g.us:3EB0ABCDEF")

        received = []
        drained = spool.drain(lambda env: (received.append(env), c.validate_receipt({
            "receipt_id": "r1", "idempotency_key": env["idempotency_key"], "status": "accepted",
            "content_hash": env["content_hash"], "recorded_at": NOW, "detail": None,
        }))[1])
        self.assertEqual(drained, 1)
        self.assertEqual(spool.status()["queued"], 0)
        self.assertEqual(received[0]["payload"]["text_body"], "hello from node")


class EnvelopeValidationParityTest(unittest.TestCase):
    """The same immutable cases exercise Core and all four spool copies."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        cls.repo = Path(__file__).resolve().parents[2]
        cls.fixture = SPOOL_NODE_DIR / "fixtures/envelope_validation.json"
        cls.cases = json.loads(cls.fixture.read_text())
        spec = importlib.util.spec_from_file_location(
            "parity_lean_spool", cls.repo / "attendance/extractor/attendance/lean_spool.py")
        cls.lean = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.lean)
        cls.node = shutil.which("node")

    def test_core_and_both_python_writers_share_validation_cases(self):
        import adapters.spool.spool as adapter
        for case in self.cases:
            envelope, expected = case["envelope"], case["valid"]
            for label, validate in [("core", c.validate_envelope),
                                    ("adapter", adapter.contracts.validate_envelope),
                                    ("lean", self.lean.validate_envelope)]:
                with self.subTest(case=case["name"], implementation=label):
                    try:
                        validate(envelope)
                        accepted = True
                    except (ValueError, TypeError, KeyError):
                        accepted = False
                    self.assertEqual(accepted, expected)
            for label in ("adapter", "lean"):
                with self.subTest(case=case["name"], writer=label), tempfile.TemporaryDirectory() as root:
                    source = envelope.get("source", "moodle") if isinstance(envelope, dict) else "moodle"
                    # Keep the writer's directory argument valid so this tests
                    # envelope validation rather than source preflight.
                    if source not in c.SOURCES:
                        source = "moodle"
                    spool = FileSpool(root, source) if label == "adapter" else None
                    try:
                        written = (spool.append(envelope) if spool else
                                   self.lean.append_envelope(root, source, envelope))
                        accepted = True
                        self.assertEqual(json.loads(written.read_text()), envelope)
                    except (ValueError, TypeError, KeyError):
                        accepted = False
                    self.assertEqual(accepted, expected)
                    files = [p for p in (Path(root) / source).rglob("*") if p.is_file()]
                    self.assertEqual(len(files), int(expected))

    def test_both_node_copies_validate_and_reject_before_any_file_is_created(self):
        if self.node is None:
            self.skipTest("node not available on PATH")
        # Node's own exceptions and files are read back by Python; no fake
        # native lock backend. Every negative case must leave even root empty.
        script = r'''
import fs from "node:fs/promises";
import path from "node:path";
const api = await import(process.argv[1]);
const cases = JSON.parse(await fs.readFile(process.argv[2], "utf8"));
const results = [];
for (const [i, c] of cases.entries()) {
  const root = path.join(process.argv[3], String(i));
  await fs.mkdir(root);
  let validated = false, appended = false, validationError, onDisk;
  try { api.validateEnvelope(c.envelope); validated = true; }
  catch (error) { validationError = {contract: error instanceof api.ContractError, message: error.message}; }
  try {
    const written = await api.appendEnvelope(root, c.envelope?.source ?? "moodle", c.envelope);
    appended = true;
    onDisk = JSON.parse(await fs.readFile(written, "utf8"));
  } catch {}
  results.push({validated, appended, validationError, onDisk, files: await fs.readdir(root),
    nodeHash: c.number_parity ? api.contentHash(c.envelope.payload) : null});
}
console.log(JSON.stringify(results));
'''
        for module in [SPOOL_NODE_DIR / "spool.mjs", self.repo / "attendance/moodle/lean_spool.mjs"]:
            with tempfile.TemporaryDirectory() as root:
                result = subprocess.run([self.node, "--input-type=module", "-e", script,
                                         module.as_uri(), str(self.fixture), root],
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                outcomes = json.loads(result.stdout)
                self.assertEqual(len(outcomes), len(self.cases))
                for case, outcome in zip(self.cases, outcomes):
                    with self.subTest(module=str(module), case=case["name"]):
                        self.assertEqual(outcome["validated"], case["valid"])
                        self.assertEqual(outcome["appended"], case["valid"])
                        if not case["valid"]:
                            self.assertEqual(outcome["files"], [])
                        if case.get("number_parity"):
                            # Invalid numeric cases carry the correct NODE hash:
                            # rejection must come from the number guard, not a
                            # stale hash. Valid cases prove actual wire readback.
                            self.assertEqual(outcome["nodeHash"], case["envelope"]["content_hash"])
                            if case["valid"]:
                                c.validate_envelope(outcome["onDisk"])
                                self.assertEqual(c.content_hash(outcome["onDisk"]["payload"]), outcome["nodeHash"])
                            else:
                                self.assertTrue(outcome["validationError"]["contract"])
                                self.assertIn("python/js number formatting mismatch", outcome["validationError"]["message"])

    def test_rejected_node_poison_cannot_block_later_python_drain(self):
        if self.node is None:
            self.skipTest("node not available on PATH")
        script = r'''
import assert from "node:assert/strict";
import fs from "node:fs/promises";
const api = await import(process.argv[1]);
const root = process.argv[2];
const envelope = api.makeEnvelope({source: "moodle", sourceEventId: "first", kind: "assignment",
  payload: {pending_usage: {status: "unknown"}}, observedAt: "2026-10-18T00:00:00Z"});
await assert.rejects(api.appendEnvelope(root, "moodle", {...envelope, content_hash: "wrong"}), api.ContractError);
for (const value of [0.00001, 1e-7, -3e-5, NaN, Infinity, -Infinity]) {
  const payload = {nested: [{value}]};
  await assert.rejects(api.appendEnvelope(root, "moodle", {...envelope, payload,
    content_hash: api.contentHash(payload)}), api.ContractError);
}
assert.deepEqual(await fs.readdir(root), []);
await api.appendEnvelope(root, "moodle", envelope);
await api.appendEnvelope(root, "moodle", {...envelope, source_event_id: "second", idempotency_key: "moodle:second"});
'''
        for module in [SPOOL_NODE_DIR / "spool.mjs", self.repo / "attendance/moodle/lean_spool.mjs"]:
            with self.subTest(module=str(module)), tempfile.TemporaryDirectory() as root:
                result = subprocess.run([self.node, "--input-type=module", "-e", script,
                                         module.as_uri(), root], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                spool = FileSpool(root, "moodle")
                seen = []
                def submit(envelope):
                    seen.append(envelope)
                    return {"receipt_id": "r-"+envelope["source_event_id"], "idempotency_key": envelope["idempotency_key"],
                            "status": "accepted", "content_hash": envelope["content_hash"], "recorded_at": NOW, "detail": None}
                self.assertEqual(spool.status()["queued"], 2)
                self.assertEqual(spool.drain(submit), 2)
                self.assertEqual(spool.status()["queued"], 0)
                self.assertEqual([e["source_event_id"] for e in seen], ["first", "second"])
                self.assertTrue(all(e["payload"]["pending_usage"] == {"status": "unknown"} for e in seen))


    def test_both_python_writers_reject_unsafe_or_mismatched_source(self):
        envelope = c.make_envelope("moodle", "source-check", "assignment", {}, NOW)
        for source in ("../escape", "/tmp/escape", ".", "..", "moodle/../../escape", "moodle\\escape",
                       "moodle\n", "", None, 42, "gmail", "unknown-source"):
            for label in ("adapter", "lean"):
                with self.subTest(source=source, writer=label), tempfile.TemporaryDirectory() as parent:
                    root = Path(parent) / "spool"
                    with self.assertRaises(ValueError):
                        if label == "adapter":
                            FileSpool(root, source).append(envelope)
                        else:
                            self.lean.append_envelope(root, source, envelope)
                    # Safe mismatches may initialize the adapter's lock and
                    # empty source directory, but cannot commit spool data.
                    self.assertEqual(list(root.rglob("*.json")), [])
                    self.assertEqual(list(root.rglob("*.tmp")), [])
                    self.assertFalse((Path(parent) / "escape").exists())


if __name__ == "__main__":
    unittest.main()
