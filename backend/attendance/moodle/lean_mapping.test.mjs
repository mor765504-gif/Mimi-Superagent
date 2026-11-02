import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { createAssignmentSpooler, moodleAssignmentEnvelopeArgs, moodleChangeEnvelopeArgs } from "./lean_mapping.mjs";
import { makeEnvelope, validateEnvelope } from "./lean_spool.mjs";

const OBSERVED = "2026-09-22T01:02:03.000Z";
const ITEMS = [
  {
    externalId: "123456", courseExternalId: "98765", title: "Assignment 1: Essay — draft",
    url: "https://learning.monash.edu/mod/assign/view.php?id=123456", dueAt: "2026-09-30T13:59:00.000Z",
    dueText: "Wednesday, 30 September 2026, 11:59 PM", submissionStatus: "No attempt", extra: "ignored",
  },
  {
    externalId: "777", courseExternalId: "98765", title: "Quiz",
    url: "https://learning.monash.edu/mod/assign/view.php?id=777", dueAt: null, dueText: null, submissionStatus: null,
  },
];
// Produced by assisthub-lean-integration adapters/mapping/moodle.py
// map_moodle_assignment(item, OBSERVED) for the ITEMS above (json.dumps output).
const EXPECTED = [
  {"contract_version": "1.0", "source": "moodle", "source_event_id": "123456", "idempotency_key": "moodle:123456", "kind": "assignment", "content_hash": "sha256:05c0cd81b8277dcac839ceeef600354340861931774be71fe451a51e2ba68674", "occurred_at": "2026-09-30T13:59:00.000Z", "observed_at": "2026-09-22T01:02:03.000Z", "payload": {"course_external_id": "98765", "title": "Assignment 1: Essay — draft", "url": "https://learning.monash.edu/mod/assign/view.php?id=123456", "due_text": "Wednesday, 30 September 2026, 11:59 PM", "submission_status": "No attempt"}, "blob_refs": []},
  {"contract_version": "1.0", "source": "moodle", "source_event_id": "777", "idempotency_key": "moodle:777", "kind": "assignment", "content_hash": "sha256:a9696dab2b240bdcb20ce42f9085e497520116e99b0b6969136c6aa16ae0f639", "occurred_at": null, "observed_at": "2026-09-22T01:02:03.000Z", "payload": {"course_external_id": "98765", "title": "Quiz", "url": "https://learning.monash.edu/mod/assign/view.php?id=777", "due_text": null, "submission_status": null}, "blob_refs": []},
];

async function tmpdir() {
  return fs.mkdtemp(path.join(os.tmpdir(), "lean-mapping-"));
}

async function listJson(dir) {
  try {
    return (await fs.readdir(dir)).filter((n) => n.endsWith(".json")).sort();
  } catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
}

test("mapping matches the Python canonical mapping byte-for-byte", () => {
  ITEMS.forEach((item, i) => {
    assert.deepEqual(makeEnvelope(moodleAssignmentEnvelopeArgs(item, OBSERVED)), EXPECTED[i]);
  });
});

test("explicit occurredAt overrides dueAt, like the Python occurred_at argument", () => {
  const env = makeEnvelope(moodleAssignmentEnvelopeArgs(ITEMS[0], OBSERVED, "2026-01-01T00:00:00Z"));
  assert.equal(env.occurred_at, "2026-01-01T00:00:00Z");
});

test("flag unset: spool module never imported and no files written", async () => {
  let imports = 0;
  const spooler = createAssignmentSpooler({ spoolDir: undefined, importSpool: () => { imports += 1; return import("./lean_spool.mjs"); } });
  assert.equal(spooler.enabled, false);
  assert.equal(await spooler.append(ITEMS, OBSERVED), 0);
  assert.equal(imports, 0);
  const empty = createAssignmentSpooler({ spoolDir: "", importSpool: () => { imports += 1; } });
  assert.equal(empty.enabled, false);
  assert.equal(imports, 0);
});

test("flag set: exactly the expected envelope files under <spool>/moodle/", async () => {
  const dir = await tmpdir();
  try {
    let imports = 0;
    const spooler = createAssignmentSpooler({ spoolDir: dir, importSpool: () => { imports += 1; return import("./lean_spool.mjs"); } });
    assert.equal(spooler.enabled, true);
    assert.equal(await spooler.append(ITEMS, OBSERVED), 2);
    assert.equal(imports, 1);
    const names = await listJson(path.join(dir, "moodle"));
    assert.equal(names.length, 2);
    const written = await Promise.all(names.map(async (n) => JSON.parse(await fs.readFile(path.join(dir, "moodle", n), "utf8"))));
    assert.deepEqual(written, EXPECTED);
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});

test("spool module load failure is logged, never thrown, and never an unhandled rejection", async () => {
  const logs = [];
  const spooler = createAssignmentSpooler({
    spoolDir: "/nonexistent-never-used",
    importSpool: () => Promise.reject(new Error("load boom")),
    log: (...args) => logs.push(args),
  });
  await new Promise((resolve) => setImmediate(resolve)); // an unattached rejection would fail the test run here
  assert.equal(await spooler.append(ITEMS, OBSERVED), 0);
  assert.ok(logs.some((a) => String(a.join(" ")).includes("load boom")));
});

test("synchronous import throw is contained too", async () => {
  const logs = [];
  const spooler = createAssignmentSpooler({ spoolDir: "/x", importSpool: () => { throw new Error("sync boom"); }, log: (...a) => logs.push(a) });
  assert.equal(await spooler.append(ITEMS, OBSERVED), 0);
  assert.ok(logs.some((a) => String(a.join(" ")).includes("sync boom")));
});

test("append failure is logged per item and does not throw into the caller", async () => {
  const logs = [];
  let calls = 0;
  const spooler = createAssignmentSpooler({
    spoolDir: "/x",
    importSpool: async () => ({
      makeEnvelope,
      appendEnvelope: async () => { calls += 1; if (calls === 1) throw new Error("disk full"); return "/x/moodle/ok.json"; },
    }),
    log: (...a) => logs.push(a),
  });
  assert.equal(await spooler.append(ITEMS, OBSERVED), 1);
  assert.equal(calls, 2);
  assert.ok(logs.some((a) => String(a.join(" ")).includes("disk full")));
});

test("real writer failure (spool root is a file) does not throw", async () => {
  const dir = await tmpdir();
  try {
    const file = path.join(dir, "not-a-dir");
    await fs.writeFile(file, "x");
    const logs = [];
    const spooler = createAssignmentSpooler({ spoolDir: file, importSpool: () => import("./lean_spool.mjs"), log: (...a) => logs.push(a) });
    assert.equal(await spooler.append(ITEMS, OBSERVED), 0);
    assert.equal(logs.length, 2);
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});

test('G5 changes use object/catalog kinds while assignment bytes remain unchanged', async () => {
  const { moodleChangeEnvelopeArgs, moodleAssignmentEnvelopeArgs } = await import('./lean_mapping.mjs');
  const item = { externalId:'73', courseExternalId:'41', title:'A2', url:'https://moodle.example.test/mod/assign/view.php?id=73' };
  assert.equal(JSON.stringify(moodleAssignmentEnvelopeArgs(item,'2026-10-03T03:00:00Z')), '{"source":"moodle","sourceEventId":"73","kind":"assignment","payload":{"course_external_id":"41","title":"A2","url":"https://moodle.example.test/mod/assign/view.php?id=73","due_text":null,"submission_status":null},"observedAt":"2026-10-03T03:00:00Z","occurredAt":null}');
  const change = {object_ref:{site_ref:'s',account_ref:'a',course_id:41,kind:'forum',object_id:1},sha256:'a'.repeat(64),scope_key:'s:a:41:forum'};
  assert.equal(moodleChangeEnvelopeArgs(change,'2026-10-03T03:00:00Z').kind,'moodle_object');
  assert.equal(moodleChangeEnvelopeArgs({...change,surface:'catalog'},'2026-10-03T03:00:00Z').kind,'moodle_catalog');
});

test("G5 snapshot hashes satisfy the spool/Core contract without changing attempt or previous hashes", () => {
  const hash = "a".repeat(64);
  const previous = "b".repeat(64);
  for (const surface of ["object", "catalog"]) {
    for (const sha256 of [hash, `sha256:${hash}`]) {
      const change = { surface, object_ref: { site_ref: "s", account_ref: "a", course_id: 41, kind: "forum", object_id: 1 },
        sha256, previous_sha256: previous };
      const envelope = makeEnvelope(moodleChangeEnvelopeArgs(change, OBSERVED));
      assert.equal(envelope.payload.snapshot_hash, `sha256:${hash}`);
      assert.match(envelope.payload.snapshot_hash, /^sha256:[0-9a-f]{64}$/);
      assert.equal(envelope.payload.attempt_id, `${String(Date.parse(OBSERVED)).padStart(20, "0")}:${sha256}`);
      assert.equal(envelope.payload.previous_sha256, previous);
      assert.equal(validateEnvelope(envelope), envelope);
      const explicit = makeEnvelope(moodleChangeEnvelopeArgs({ ...change, attempt_id: "original-attempt" }, OBSERVED));
      assert.equal(explicit.payload.attempt_id, "original-attempt");
      assert.equal(validateEnvelope(explicit), explicit);
    }
  }
});

test("G5 rejects invalid hashes instead of manufacturing a snapshot hash", () => {
  const object_ref = { site_ref: "s", account_ref: "a", course_id: 41, kind: "forum", object_id: 1 };
  for (const sha256 of [null, undefined, 123, "", "a".repeat(63), "a".repeat(65), "g".repeat(64), "A".repeat(64),
    `sha256:${"a".repeat(63)}`, `sha256:sha256:${"a".repeat(64)}`, `${"a".repeat(64)}\n`, `sha256:${"a".repeat(64)}\n`]) {
    assert.throws(() => moodleChangeEnvelopeArgs({ object_ref, sha256 }, OBSERVED), TypeError);
  }
});
