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
    const keys = Object.keys(value).sort();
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

export async function appendEnvelope(spoolDir, source, envelope) {
  const dir = await ensureDirs(spoolDir, source);
  const data = canonicalJson(envelope);
  const name = nextName();
  const tmpPath = path.join(dir, `${name}.tmp`);
  const finalPath = path.join(dir, `${name}.json`);

  const fh = await fs.open(tmpPath, "wx", 0o640)  // group-readable: the drain runs as another user in the spool group;
  try {
    await fh.writeFile(data, "utf8");
    await fh.sync();
  } finally {
    await fh.close();
  }
  await fs.rename(tmpPath, finalPath); // atomic on the same filesystem
  const dfh = await fs.open(dir, "r");
  try {
    await dfh.sync();
  } finally {
    await dfh.close();
  }
  return finalPath;
}
