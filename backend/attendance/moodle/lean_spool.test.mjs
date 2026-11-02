import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import syncFs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import { appendEnvelope, canonicalJson, contentHash, makeEnvelope } from "./lean_spool.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));

test("Docker spool copy after its seven-line header is byte-identical to the source", async () => {
  const source = await fs.readFile(path.join(here, "../../adapters/spool-node/spool.mjs"));
  const copy = await fs.readFile(path.join(here, "lean_spool.mjs"));
  let body = 0;
  for (let line = 0; line < 7; line++) {
    body = copy.indexOf(0x0a, body) + 1;
    assert.ok(body > 0, "missing copy header line");
  }
  assert.deepEqual(copy.subarray(body), source);
});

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
    assert.equal(path.dirname(written), path.join(syncFs.realpathSync(dir), "moodle"));
    assert.match(path.basename(written), /^\d{20}-\d{6}\.json$/);
    assert.equal(await fs.readFile(written, "utf8"), canonicalJson(env));
    const entries = (await fs.readdir(path.join(dir, "moodle"))).sort();
    assert.deepEqual(entries, [path.basename(written), "dead-letter"].sort());
  } finally {
    await fs.rm(dir, { recursive: true, force: true });
  }
});

// Exercise the hand-maintained writer and its Docker-build copy independently.
for (const [label, moduleURL] of [
  ["moodle", new URL("./lean_spool.mjs", import.meta.url)],
  ["adapter", new URL("../../adapters/spool-node/spool.mjs", import.meta.url)],
]) {
  const api = await import(moduleURL.href);
  const envelope = () => api.makeEnvelope({source: "moodle", sourceEventId: "recovery", kind: "assignment",
    payload: {text: "恢复 中文 🚀", pending_usage: {status: "unknown"}}, observedAt: "2026-09-22T00:00:00Z"});
  const temporary = async fn => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), "spool-fence-"));
    try { await fn(root); } finally { await fs.rm(root, {recursive: true, force: true}); }
  };

  test(`${label}: hardened mkdir permits append and preserves existing root permissions`, async () => temporary(async tmp => {
    for (const existing of [false, true]) {
      const root = path.join(tmp, existing ? "existing" : "parent/new");
      if (existing) {
        await fs.mkdir(root);
        await fs.chmod(root, 0o710);
      }
      const before = existing ? await fs.stat(root) : null;
      const mkdir = syncFs.mkdirSync;
      let calls = 0;
      syncFs.mkdirSync = (dir, options) => {
        const mode = typeof options === "number" ? options : (options?.mode ?? 0o777);
        if (mode & 0o6000) {
          const error = new Error("RestrictSUIDSGID");
          error.code = "EPERM";
          throw error;
        }
        calls++;
        return mkdir(dir, options);
      };
      syncBuiltinESMExports();
      try {
        const env = envelope();
        const written = await api.appendEnvelope(root, "moodle", env);
        await api.spoolManager(root).withRecovery(async () => {
          assert.equal(await fs.readFile(written, "utf8"), api.canonicalJson(env));
        });
        assert.ok(calls > 0);
        const after = await fs.stat(root);
        assert.equal(after.mode & 0o7777, before ? before.mode & 0o7777 : 0o777 & ~process.umask());
        if (before) assert.equal(after.gid, before.gid);
      } finally {
        syncFs.mkdirSync = mkdir;
        syncBuiltinESMExports();
      }
    }
  }));

  test(`${label}: unsafe numbers in nested payloads and blob refs fail before filesystem writes`, async () => temporary(async root => {
    for (const value of [NaN, Infinity, -Infinity, 0.00001, 1e-7, -3e-5, Number.MIN_VALUE]) {
      const payload = {nested: [{value}]};
      const badPayload = {...envelope(), payload, content_hash: api.contentHash(payload)};
      const badRef = {...envelope(), blob_refs: [{sha256: {nested: [value]}, media_type: "test", bytes: 0}]};
      const badBytes = {...envelope(), blob_refs: [{sha256: "test", media_type: "test", bytes: value}]};
      for (const env of [badPayload, badRef, badBytes]) {
        assert.throws(() => api.validateEnvelope(env), error => error instanceof api.ContractError &&
          /non-finite number|python\/js number formatting mismatch/.test(error.message));
        await assert.rejects(api.appendEnvelope(root, "moodle", env), api.ContractError);
        assert.deepEqual(await fs.readdir(root), []);
      }
    }
  }));

  test(`${label}: unsafe or mismatched source is rejected before filesystem writes`, async () => temporary(async root => {
    for (const source of ["../escape", "/tmp/escape", ".", "..", "moodle/../../escape", "moodle\\escape",
      "moodle\n", "", null, 42, "gmail", "unknown-source"]) {
      await assert.rejects(api.appendEnvelope(root, source, envelope()), api.ContractError);
      assert.deepEqual(await fs.readdir(root), []);
    }
  }));

  for (const stage of ["writeFile", "sync", "rename"]) {
    test(`${label}: ${stage} failure removes uncommitted temp and permits retry`, async () => temporary(async root => {
      const open = fs.open, rename = fs.rename;
      const failure = new Error(`injected ${stage} failure`);
      fs.open = async (...args) => {
        const handle = await open(...args);
        if (String(args[0]).endsWith(".tmp") && stage !== "rename") {
          handle[stage] = async () => { throw failure; };
        }
        return handle;
      };
      if (stage === "rename") fs.rename = async () => { throw failure; };
      try {
        await assert.rejects(api.appendEnvelope(root, "moodle", envelope()), error => error === failure);
      } finally {
        fs.open = open;
        fs.rename = rename;
      }
      assert.deepEqual(await fs.readdir(path.join(root, "moodle")), ["dead-letter"]);
      assert.equal(await api.spoolManager(root).join(0), true);
      const written = await api.appendEnvelope(root, "moodle", envelope());
      assert.deepEqual(JSON.parse(await fs.readFile(written, "utf8")), envelope());
    }));
  }

  test(`${label}: recovery excludes writers and preserves bytes on repeated recovery`, async () => temporary(async root => {
    const written = await api.appendEnvelope(root, "moodle", envelope());
    const original = await fs.readFile(written);
    const manager = api.spoolManager(root);
    for (let i = 0; i < 2; i++) {
      await manager.withRecovery(async () => {
        assert.deepEqual(await fs.readFile(written), original);
        await assert.rejects(api.appendEnvelope(root, "moodle", envelope()), api.InvalidLockToken);
      });
    }
    assert.equal((await fs.readdir(path.dirname(written))).filter(p => p.endsWith(".json")).length, 1);
  }));

  test(`${label}: stop drains admitted append, join retains the outer writer, stale token refused`, async () => temporary(async root => {
    const manager = api.spoolManager(root);
    let stale;
    await manager.withWriter(async token => {
      stale = token;
      manager.stop();
      await api.appendEnvelope(root, "moodle", envelope(), {token});
      assert.equal(await manager.join(0), true);
      // A separate async ownership scope cannot borrow this live token.
      const other = api.spoolManager(await fs.mkdtemp(path.join(root, "other-")));
      await assert.rejects(other.withWriter(() => {}, {token}), api.InvalidLockToken);
    });
    await assert.rejects(api.appendEnvelope(root, "moodle", envelope(), {token: stale}), api.InvalidLockToken);
    await assert.rejects(api.appendEnvelope(root, "moodle", envelope()), api.SpoolStopped);
    assert.equal(await manager.join(0), true);
    await manager.withRecovery(async () => {
      assert.equal((await fs.readdir(path.join(root, "moodle"))).filter(p => p.endsWith(".json")).length, 1);
    });
  }));

  test(`${label}: join waits for admitted async work and cannot join itself`, async () => temporary(async root => {
    const manager = api.spoolManager(root);
    await manager.withWriter(() => {});
    let release, entered;
    const ready = new Promise(resolve => { entered = resolve; });
    const gate = new Promise(resolve => { release = resolve; });
    const operation = manager.operation(async () => {
      entered();
      await assert.rejects(manager.join(0), /spool_join_inside_operation/);
      await gate;
      return api.appendEnvelope(root, "moodle", envelope());
    });
    await ready;
    manager.stop();
    assert.equal(await manager.join(0), false);
    release();
    await operation;
    assert.equal(await manager.join(1000), true);
    await assert.rejects(api.appendEnvelope(root, "moodle", envelope()), api.SpoolStopped);
  }));

  test(`${label}: escaped admitted work keeps the owner lease until completion`, async () => temporary(async root => {
    const manager = api.spoolManager(root);
    await manager.withWriter(() => {});
    let release, child;
    const gate = new Promise(resolve => { release = resolve; });
    let exited = false;
    const outer = manager.withWriter(() => {
      child = manager.operation(async () => { await gate; });
    }).then(() => { exited = true; });
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(exited, false);
    assert.equal(await manager.join(0), false);
    release();
    await Promise.all([outer, child]);
    assert.equal(exited, true);
    assert.equal(await manager.join(0), true);
  }));

  test(`${label}: unknown close outcome poisons lifecycle and is never retried`, async () => temporary(async root => {
    const manager = api.spoolManager(root);
    const close = syncFs.closeSync;
    let attempts = 0;
    syncFs.closeSync = fd => { attempts++; close(fd); throw new Error("injected unknown close"); };
    syncBuiltinESMExports();
    try {
      await assert.rejects(manager.withWriter(() => {}), api.LockCleanupError);
    } finally { syncFs.closeSync = close; syncBuiltinESMExports(); }
    assert.equal(attempts, 1);
    await assert.rejects(manager.join(0), api.LockCleanupError);
    await assert.rejects(api.appendEnvelope(root, "moodle", envelope()), api.LockCleanupError);
    assert.equal(attempts, 1);
  }));
}
