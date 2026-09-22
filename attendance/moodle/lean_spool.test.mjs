import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { appendEnvelope, canonicalJson, contentHash, makeEnvelope } from "./lean_spool.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));

test("contentHash matches the cross-language hash fixture (drift guard for the copied writer)", async () => {
  const cases = JSON.parse(await fs.readFile(path.join(here, "fixtures", "hash_fixture.json"), "utf8"));
  assert.ok(cases.length >= 8);
  for (const { payload, expected_hash: expected } of cases) {
    assert.equal(contentHash(payload), expected, canonicalJson(payload));
  }
});

test("appendEnvelope writes one canonical JSON file under <spool>/<source>/ and no temp files", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "lean-spool-"));
  try {
    const env = makeEnvelope({ source: "moodle", sourceEventId: 1, kind: "assignment", payload: { b: 1, a: "x" }, observedAt: "2026-09-22T00:00:00Z" });
    const written = await appendEnvelope(dir, "moodle", env);
    assert.equal(path.dirname(written), path.join(dir, "moodle"));
    assert.match(path.basename(written), /^\d{20}-\d{6}\.json$/);
    assert.equal(await fs.readFile(written, "utf8"), canonicalJson(env));
    const entries = (await fs.readdir(path.join(dir, "moodle"))).sort();
    assert.deepEqual(entries, [path.basename(written), "dead-letter"].sort());
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});
