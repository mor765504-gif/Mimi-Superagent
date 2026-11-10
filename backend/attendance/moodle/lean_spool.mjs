// COPIED VERBATIM (below this header) from assisthub-lean-integration:
//   adapters/spool-node/spool.mjs
// Copied because the Docker build context is moodle/. Do not edit the body
// here; change the source and re-copy. Drift is caught by
// moodle/lean_spool.test.mjs against moodle/fixtures/hash_fixture.json
// (copied from adapters/spool-node/fixtures/hash_fixture.json).
//
// Node equivalent of adapters/spool/spool.py -- append only. Draining is
// done by the Python drainer, which is the only thing that ever deletes,
// moves, or releases a spool file. This module writes the SAME on-disk
// format: one JSON envelope per file, temp + fsync + atomic rename +
// directory fsync, under ASSISTHUB_SPOOL_DIR/<source>/.
//
// canonicalJson()/contentHash() must match
// core/assisthub_core/contracts.py's canonical_json()/content_hash() byte
// for byte: json.dumps(obj, sort_keys=True, separators=(",", ":"),
// ensure_ascii=False), sha256 of the UTF-8 encoding, "sha256:" prefixed.
// See adapters/tests/test_spool_node_hashes.py + fixtures/hash_fixture.json
// for the cross-language proof.
import crypto from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import * as syncFs from "node:fs";
import { AsyncLocalStorage } from "node:async_hooks";
import { createRequire } from "node:module";

// Same POSIX kernel protocol as Python and standalone extractor. No mkdir
// lock, TTL, signal handler or process-global fork interception. Host owns
// stop of ALL processes/isolates and the daemon's final status/health drain.
const require = createRequire(import.meta.url);
const scope = new AsyncLocalStorage();
let registryPid = process.pid;
let managers = new Map();
let nativeBackend;

export class SpoolBusy extends Error {}
export class SpoolStopped extends Error {}
export class InvalidLockToken extends Error {}
export class LockCleanupError extends Error {}

function backend() {
  if (!nativeBackend) {
    if (require("fs-ext/package.json").version !== "2.1.1") {
      throw new Error("spool requires fs-ext@2.1.1");
    }
    nativeBackend = require("fs-ext");
  }
  return nativeBackend;
}

function processRegistry() {
  if (registryPid !== process.pid) {
    if ([...managers.values()].some(m => m._leases.size || m._inflight || m._activity)) {
      throw new InvalidLockToken("spool_fork_with_active_writer");
    }
    managers = new Map();
    registryPid = process.pid;
  }
}

export function spoolManager(root) {
  processRegistry();
  // Lock-only initialization. Preserve existing host setgid/group permissions.
  // New directories use the process umask, without special bits.
  syncFs.mkdirSync(root, {recursive: true});
  const resolved = syncFs.realpathSync(root);
  if (!managers.has(resolved)) managers.set(resolved, new SpoolManager(resolved));
  return managers.get(resolved);
}

class SpoolManager {
  constructor(root) {
    this.root = root;
    this._pid = process.pid;
    this._stopped = false;
    this._failure = null;
    this._inflight = this._activity = 0;
    this._leases = new Set();
    this._records = new WeakMap();
    this._uncertain = new Set();
    this._waiters = new Set();
  }
  _check() {
    this._pidCheck();
    if (this._failure) throw new LockCleanupError("spool_cleanup_uncertain; terminate process", {cause: this._failure});
  }
  _pidCheck() {
    processRegistry();
    if (this._pid !== process.pid) throw new InvalidLockToken("spool_fresh_child_manager_required");
  }
  _notify() {
    for (const wake of this._waiters) wake();
    for (const r of this._leases) {
      if (!r.borrowers) for (const wake of r.waiters) wake();
    }
  }
  _poison(resource, error) {
    this._uncertain.add(resource); // retain FileHandles; never retry close/GC them
    this._failure = error;
    this._notify();
    throw new LockCleanupError("spool_close_uncertain; terminate process", {cause: error});
  }
  _closeLock(record) {
    record.active = false;
    try { syncFs.closeSync(record.fd); }
    catch (error) { this._poison(record, error); }
    this._leases.delete(record);
    this._notify();
  }
  async closeHandle(handle) {
    this._pidCheck();
    if (this._uncertain.has(handle)) this._check();
    try { await handle.close(); }
    catch (error) { this._poison(handle, error); }
  }
  _validate(token, mode, owner) {
    const r = token && this._records.get(token);
    if (!r || !r.active || r.releasing || r.mode !== mode || r.owner !== owner) {
      throw new InvalidLockToken("invalid_spool_token");
    }
    const info = syncFs.lstatSync(path.join(this.root, ".spool.lock"));
    if (!info.isFile() || info.dev !== r.dev || info.ino !== r.ino) {
      throw new InvalidLockToken("spool_lock_inode_changed");
    }
    return r;
  }
  _acquire(mode, owner) {
    const flock = backend(); // missing native backend fails before business dirs
    const lock = path.join(this.root, ".spool.lock");
    const nofollow = syncFs.constants.O_NOFOLLOW || 0;
    let fd, created = false;
    try {
      fd = syncFs.openSync(lock, syncFs.constants.O_RDWR | syncFs.constants.O_CREAT | syncFs.constants.O_EXCL | nofollow, 0o660);
      created = true;
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
      fd = syncFs.openSync(lock, syncFs.constants.O_RDONLY | nofollow);
    }
    const token = Object.freeze(Object.create(null));
    const r = {fd, mode, owner, token, active: true, releasing: false, borrowers: 0, waiters: new Set()};
    this._leases.add(r);
    this._records.set(token, r);
    try {
      if (created) syncFs.fchmodSync(fd, 0o660);
      const info = syncFs.fstatSync(fd);
      if (!info.isFile()) throw new InvalidLockToken("spool_lock_not_regular");
      r.dev = info.dev; r.ino = info.ino;
      try { flock.flockSync(fd, mode === "writer" ? "shnb" : "exnb"); }
      catch (error) {
        if (error.code === "EAGAIN" || error.code === "EWOULDBLOCK") {
          throw new SpoolBusy("spool_recovery_or_writer_active", {cause: error});
        }
        throw error;
      }
      // Compare the public path after acquisition; do not accept a replaced inode.
      this._validate(token, mode, owner);
      return r;
    } catch (error) {
      this._closeLock(r);
      throw error;
    }
  }
  async _run(mode, fn, token) {
    this._check();
    this._activity++;
    let r, owned = false;
    const previous = scope.getStore();
    const owner = previous?.owner || Object.freeze({});
    try {
      token = token === undefined ? previous?.tokens.get(this) : token;
      if (token !== undefined) {
        r = this._validate(token, mode, owner);
        r.borrowers++;
      } else {
        if (mode === "writer" && this._stopped) throw new SpoolStopped("spool_stopped");
        r = this._acquire(mode, owner);
        owned = true;
      }
      const tokens = new Map(previous?.tokens);
      tokens.set(this, r.token);
      const result = await scope.run({owner, tokens, operations: previous?.operations || new Set()}, () => fn(r.token));
      this._check();
      return result;
    } finally {
      if (this._pid === process.pid && r) {
        if (!owned) { r.borrowers--; this._notify(); }
        else {
          r.releasing = true;
          // Escaped but already admitted async work keeps the owner lease alive.
          while (r.borrowers) await new Promise(resolve => r.waiters.add(resolve));
          if (!this._failure) this._closeLock(r);
        }
      }
      this._activity--;
      this._notify();
    }
  }
  withWriter(fn, {token} = {}) { return this._run("writer", fn, token); }
  withRecovery(fn, {token} = {}) { return this._run("recovery", fn, token); }
  async operation(fn, {token} = {}) {
    this._check();
    this._inflight++;
    try {
      return await this.withWriter(live => {
        const current = scope.getStore();
        const operations = new Set(current.operations);
        operations.add(this);
        return scope.run({...current, operations}, () => fn(live));
      }, {token});
    } finally { this._inflight--; this._notify(); }
  }
  stop() { this._check(); this._stopped = true; this._notify(); }
  async join(timeoutMs = null) {
    this._check();
    if (scope.getStore()?.operations.has(this)) throw new Error("spool_join_inside_operation");
    const deadline = timeoutMs === null ? null : performance.now() + timeoutMs;
    while (true) {
      this._check();
      if (!this._inflight) return true; // host-owned scopes remain held
      const remaining = deadline === null ? null : deadline - performance.now();
      if (remaining !== null && remaining <= 0) return false;
      await new Promise(resolve => {
        let timer;
        const wake = () => { clearTimeout(timer); this._waiters.delete(wake); resolve(); };
        this._waiters.add(wake);
        if (remaining !== null) timer = setTimeout(wake, remaining);
      });
    }
  }
}

export const CONTRACT_VERSION = "1.0"; // must match assisthub_core.contracts.CONTRACT_VERSION (frozen)
const DEAD_LETTER_DIRNAME = "dead-letter";

let counter = 0;

// -- canonical JSON / content hash (mirrors contracts.canonical_json) ------
export function canonicalJson(value) {
  if (value === null || typeof value === "boolean" || typeof value === "number") {
    return JSON.stringify(value);
  }
  if (typeof value === "string") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map(canonicalJson).join(",") + "]";
  }
  if (typeof value === "object") {
    const keys = Object.keys(value).sort((a, b) => Buffer.compare(Buffer.from(a, "utf8"), Buffer.from(b, "utf8")));
    return "{" + keys.map((k) => canonicalJson(k) + ":" + canonicalJson(value[k])).join(",") + "}";
  }
  throw new TypeError("canonicalJson: unsupported value type " + typeof value);
}

export function contentHash(payload) {
  const digest = crypto.createHash("sha256").update(canonicalJson(payload), "utf8").digest("hex");
  return "sha256:" + digest;
}

// -- envelope construction (mirrors contracts.make_envelope) ---------------
export function makeEnvelope({ source, sourceEventId, kind, payload, observedAt, occurredAt = null, blobRefs = [] }) {
  return {
    contract_version: CONTRACT_VERSION,
    source,
    source_event_id: String(sourceEventId),
    idempotency_key: `${source}:${String(sourceEventId)}`,
    kind,
    content_hash: contentHash(payload),
    occurred_at: occurredAt,
    observed_at: observedAt,
    payload,
    blob_refs: blobRefs,
  };
}

// Field-for-field port of contracts.validate_envelope (not a new schema).
const SOURCES = ["whatsapp", "moodle", "attendance", "gmail", "drive", "zotero", "calendar", "manual", "ops", "hermes"];
const ENVELOPE_FIELDS = ["contract_version", "source", "source_event_id", "idempotency_key", "kind",
  "content_hash", "occurred_at", "observed_at", "payload", "blob_refs"];
export class ContractError extends Error {}
function requireContract(condition, message) {
  if (!condition) throw new ContractError(message);
}
function validateNumbers(value) {
  if (typeof value === "number") {
    requireContract(Number.isFinite(value), "non-finite number in envelope");
    // Keep canonicalJson/contentHash frozen; reject incompatible wire values.
    // JS uses exponents below 1e-6 (e.g. 1e-7) and from 1e21; Python
    // float repr switches below 1e-4 and from 1e16, padding small exponents
    // (1e-07). Reject the whole nonzero |x| < 1e-4 range as required,
    // including subnormals even when an individual representation agrees.
    // Remaining nonintegers use the same shortest fixed decimal. At |x| >=
    // 1e16 every double is integral (already so from 2**52): below 1e21 JS
    // writes integer digits, which Python reads back as int, avoiding repr's
    // earlier exponent switch. From 1e21 both use the same shortest exponent
    // form, with sign and >=2 exponent digits. Zero/-0 serialize as integer 0.
    requireContract(Number.isInteger(value) || Math.abs(value) >= 1e-4,
      "python/js number formatting mismatch: non-integer 0 < |x| < 1e-4");
  } else if (value !== null && typeof value === "object") {
    for (const child of Object.values(value)) validateNumbers(child);
  }
}
function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function exactFields(value, fields) {
  const keys = Object.keys(value);
  return keys.length === fields.length && fields.every(key => Object.hasOwn(value, key));
}
function fullMatch(pattern, value) {
  const match = pattern.exec(value);
  return match && match[0] === value ? match : null;
}
function utcDate(year, month, day) {
  const result = new Date(0);
  result.setUTCFullYear(year, month - 1, day);
  return result;
}
function isAwareIso(value) {
  if (typeof value !== "string") return false;
  // datetime.fromisoformat accepts calendar/basic/week dates, an arbitrary
  // one-character separator, basic/colon times and offsets with seconds.
  // Date.parse alone normalizes invalid dates and accepts timezone-less input.
  const match = fullMatch(/^(\d{4}-\d{2}-\d{2}|\d{8}|\d{4}-W\d{2}(?:-\d)?|\d{4}W\d{2}\d?)([\s\S])([\s\S]+)$/u,
    value.replaceAll("Z", "+00:00"));
  if (!match) return false;
  const date = match[1], year = Number(date.slice(0, 4));
  if (year < 1) return false;
  if (date.includes("W")) {
    const week = fullMatch(/^(\d{4})-?W(\d{2})(?:-?(\d))?$/, date);
    if (!week) return false;
    const w = Number(week[2]), day = Number(week[3] ?? 1);
    if (w < 1 || w > 53 || day < 1 || day > 7) return false;
    const jan4 = utcDate(year, 1, 4);
    const monday = 4 - ((jan4.getUTCDay() + 6) % 7);
    if (utcDate(year, 1, monday + (w - 1) * 7 + 3).getUTCFullYear() !== year) return false;
    if (utcDate(year, 1, monday + (w - 1) * 7 + day - 1).getUTCFullYear() > 9999) return false;
  } else {
    const digits = date.replaceAll("-", "");
    const month = Number(digits.slice(4, 6)), day = Number(digits.slice(6, 8));
    const parsed = utcDate(year, month, day);
    if (parsed.getUTCFullYear() !== year || parsed.getUTCMonth() + 1 !== month || parsed.getUTCDate() !== day) return false;
  }
  const time = fullMatch(/^(.+?)([+-])(.+)$/, match[3]);
  if (!time) return false; // a tz-aware value must have an explicit offset
  const parseTime = text => fullMatch(/^(\d{2})(?:(?::(\d{2})(?::(\d{2}))?)|(?:(\d{2})(\d{2})?))?(?:[.,](\d+))?$/, text);
  const clock = parseTime(time[1]), offset = parseTime(time[3]);
  if (!clock || !offset) return false;
  const parts = parsed => [Number(parsed[1]), Number(parsed[2] ?? parsed[4] ?? 0), Number(parsed[3] ?? parsed[5] ?? 0)];
  const [h, m, s] = parts(clock), [oh, om, os] = parts(offset);
  return h < 24 && m < 60 && s < 60 && oh * 3600 + om * 60 + os + Number(`0.${(offset[6] ?? "0").slice(0, 6)}`) < 86400;
}

export function validateEnvelope(env) {
  requireContract(isObject(env), "envelope must be an object");
  requireContract(exactFields(env, ENVELOPE_FIELDS), "envelope fields mismatch");
  // Walk the whole envelope, including nested payload arrays and blob refs,
  // before hashing or committing any file; JSON would turn NaN/Infinity into null.
  validateNumbers(env);
  requireContract(env.contract_version === CONTRACT_VERSION, "unsupported contract_version");
  requireContract(SOURCES.includes(env.source), "unknown source");
  requireContract(typeof env.source_event_id === "string" && env.source_event_id.length > 0, "source_event_id required");
  requireContract(env.idempotency_key === `${env.source}:${env.source_event_id}`, "idempotency_key must be source:source_event_id");
  requireContract(typeof env.kind === "string" && env.kind.length > 0, "kind required");
  requireContract(isObject(env.payload), "payload must be an object");
  requireContract(env.content_hash === contentHash(env.payload), "content_hash mismatch");
  const payload = env.payload;
  if (Object.hasOwn(payload, "snapshot_hash")) {
    requireContract(typeof payload.snapshot_hash === "string" &&
      fullMatch(/^sha256:[0-9a-f]{64}$/, payload.snapshot_hash), "snapshot_hash must be a content sha256");
  }
  if (Object.hasOwn(payload, "observed_at")) {
    requireContract(isAwareIso(payload.observed_at), "payload observed_at must be tz-aware ISO-8601");
  }
  if (Object.hasOwn(payload, "snapshot_hash") || Object.hasOwn(payload, "observed_at")) {
    requireContract(payload.attempt_id == null || typeof payload.attempt_id === "string", "attempt_id must be a string or null");
  }
  requireContract(isAwareIso(env.observed_at), "observed_at must be tz-aware ISO-8601");
  requireContract(env.occurred_at === null || isAwareIso(env.occurred_at), "occurred_at must be null or tz-aware ISO-8601");
  // Core iterates blob_refs without an array-type check: preserve its acceptance
  // of empty strings/objects and its intentionally shape-only ref validation.
  const refs = env.blob_refs;
  requireContract(Array.isArray(refs) || typeof refs === "string" || isObject(refs), "blob_refs must be iterable");
  for (const ref of isObject(refs) ? Object.keys(refs) : refs) {
    requireContract(isObject(ref) && exactFields(ref, ["sha256", "media_type", "bytes"]),
      "blob_ref must be {sha256, media_type, bytes}");
  }
  return env;
}

function validateSource(source, envelope) {
  requireContract(typeof source === "string" && source.length > 0 && !/[^A-Za-z0-9_-]/.test(source),
    "source must be a safe directory name");
  requireContract(source === envelope.source, "source must match envelope source");
}

// -- durable append ----------------------------------------------------
async function ensureDirs(spoolDir, source) {
  const dir = path.join(spoolDir, source);
  await fs.mkdir(dir, { recursive: true });
  await fs.mkdir(path.join(dir, DEAD_LETTER_DIRNAME), { recursive: true });
  return dir;
}

function nextName() {
  // 20-digit zero-padded ns-scale epoch timestamp + 6-digit tie-breaker
  // counter, same width/convention as adapters/spool/spool.py's
  // "%020d-%06d" so a directory fed by both languages still sorts by
  // creation order. Exact nanosecond precision is not achievable from
  // Date.now() (ms resolution); process.hrtime.bigint()'s low digits are
  // used only to reduce (not guarantee-free) same-millisecond collisions,
  // the counter below is what actually guarantees uniqueness per process.
  const ns = BigInt(Date.now()) * 1_000_000n + (process.hrtime.bigint() % 1_000_000n);
  const c = counter % 1_000_000;
  counter += 1;
  return `${ns.toString().padStart(20, "0")}-${String(c).padStart(6, "0")}`;
}

export async function appendEnvelope(spoolDir, source, envelope, {token} = {}) {
  // Preflight before manager initialization creates even a lock file.
  validateEnvelope(envelope);
  validateSource(source, envelope);
  const manager = spoolManager(spoolDir);
  return manager.operation(async () => {
    const lock = path.join(manager.root, `.spool-append-${source}.lock`);
    const nofollow = syncFs.constants.O_NOFOLLOW || 0;
    let fh, created = false;
    try {
      fh = await fs.open(lock, syncFs.constants.O_CREAT | syncFs.constants.O_EXCL
        | syncFs.constants.O_RDWR | nofollow, 0o660);
      created = true;
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
      fh = await fs.open(lock, syncFs.constants.O_RDONLY | nofollow);
    }
    try {
      if (created) await fh.chmod(0o660);
      const info = await fh.stat();
      if (!info.isFile()) throw new InvalidLockToken("spool_publication_lock_not_regular");
      while (true) {
        manager._check();
        try { backend().flockSync(fh.fd, "exnb"); break; }
        catch (error) {
          if (error.code !== "EAGAIN" && error.code !== "EWOULDBLOCK") throw error;
          // Never occupy libuv workers waiting for a lock whose owner needs
          // that same pool to fsync/close and release its publication lease.
          await new Promise(resolve => setTimeout(resolve, 5));
        }
      }
      const current = await fs.lstat(lock);
      if (info.dev !== current.dev || info.ino !== current.ino) {
        throw new InvalidLockToken("spool_publication_lock_inode_changed");
      }
      return await appendAdmitted(manager, source, envelope);
    } finally {
      await manager.closeHandle(fh);
    }
  }, {token});
}

async function appendAdmitted(manager, source, envelope) {
  // Recheck after admission, then freeze bytes before the first await: callers
  // may have mutated their object while lock acquisition was pending.
  validateEnvelope(envelope);
  validateSource(source, envelope);
  const data = canonicalJson(envelope);
  const dir = await ensureDirs(manager.root, source);
  const name = nextName();
  const tmpPath = path.join(dir, `${name}.tmp`);
  const finalPath = path.join(dir, `${name}.json`);

  const fh = await fs.open(tmpPath, "wx", 0o640); // group-readable by the drain
  try {
    try {
      await fh.writeFile(data, "utf8");
      await fh.sync();
    } finally {
      await manager.closeHandle(fh);
    }
    await fs.rename(tmpPath, finalPath); // atomic on the same filesystem
  } catch (error) {
    // An uncertain close poisons the lifecycle; recovery owns its artifacts.
    // Otherwise remove an uncommitted temp on write/sync/rename failure.
    if (manager._failure === null) {
      try { await fs.unlink(tmpPath); } catch {}
    }
    throw error;
  }
  const dfh = await fs.open(dir, "r");
  try {
    await dfh.sync();
  } finally {
    await manager.closeHandle(dfh);
  }
  return finalPath;
}
