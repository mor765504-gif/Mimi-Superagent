import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { mountCapabilityCenter } from '../web/shell/capability-center.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '../..');
const RECEIPT_PATH = '/Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_final_mcp_277_disposition.json';

function loadDispositionReceipt() {
  if (fs.existsSync(RECEIPT_PATH)) {
    return JSON.parse(fs.readFileSync(RECEIPT_PATH, 'utf8'));
  }
  const pyBin = fs.existsSync('/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python')
    ? '/Users/jeonchoi/Dev/vnext18-runtime/venv/bin/python'
    : 'python3';
  const raw = execFileSync(
    pyBin,
    [
      '-c',
      'import json; from adapters.plugin_gateway.mcp import audit_277_official_mcp_candidates; print(json.dumps(audit_277_official_mcp_candidates(check_remote_entries=False)))',
    ],
    {
      cwd: REPO_ROOT,
      env: { ...process.env, PYTHONPATH: `${REPO_ROOT}:${REPO_ROOT}/core:${REPO_ROOT}/frontend` },
      encoding: 'utf8',
    },
  );
  return JSON.parse(raw);
}

test('F3 277-Candidate MCP Disposition Honesty: full 277 denominator preserved & 15 demo apps strictly LOCAL_DEMO_ONLY', () => {
  const receipt = loadDispositionReceipt();
  assert.equal(receipt.schema, 'v18-final-mcp-277-disposition/1');
  assert.equal(receipt.total_candidates, 277);
  assert.equal(receipt.expected_total, 277);
  assert.equal(receipt.records.length, 277);
  assert.deepEqual(receipt.omitted_candidates, []);
  assert.equal(receipt.denominator_277_preserved, true);

  const states = ['OFFICIAL_MCP_READY', 'WAIT_AUTH', 'UNAVAILABLE', 'NON_OFFICIAL', 'LOCAL_DEMO_ONLY'];
  assert.deepEqual(Object.keys(receipt.audit_state_counts).sort(), [...states].sort());
  const totalCounted = states.reduce((acc, s) => acc + receipt.audit_state_counts[s], 0);
  assert.equal(totalCounted, 277, 'Five audit states must partition the exact 277 denominator');
  assert.equal(receipt.audit_state_counts.LOCAL_DEMO_ONLY, 0, 'Demo apps must never be counted inside the 277 commercial denominator');
  assert.equal(receipt.audit_state_counts.NON_OFFICIAL, 7, 'All 7 community_mcp entries must be explicitly labeled NON_OFFICIAL');

  // 15 official ext-apps demo apps strictly separated
  assert.equal(receipt.local_demo_apps.length, 15);
  assert.deepEqual(receipt.local_demo_apps_audit_state_counts, { LOCAL_DEMO_ONLY: 15 });
  for (const demo of receipt.local_demo_apps) {
    assert.equal(demo.audit_state, 'LOCAL_DEMO_ONLY');
    assert.equal(demo.counts_toward_277_commercial_denominator, false);
    assert.equal(demo.business_ready, false);
  }

  // Zero non-official or unverified readback records may claim OFFICIAL_MCP_READY
  for (const rec of receipt.records) {
    assert.ok(states.includes(rec.audit_state), `unexpected audit_state: ${rec.audit_state}`);
    assert.equal(rec.fabricated_token, false);
    if (rec.provenance !== 'official_mcp') {
      assert.notEqual(rec.audit_state, 'OFFICIAL_MCP_READY');
      assert.equal(rec.official_mcp_verified, false);
    }
    if (rec.audit_state === 'OFFICIAL_MCP_READY') {
      assert.equal(rec.readback_state, 'READBACK_OK');
      assert.equal(rec.official_mcp_verified, true);
      assert.equal(rec.business_ready, true);
    }
  }

  assert.equal(receipt.honesty_invariants.demo_apps_count, 15);
  for (const [key, val] of Object.entries(receipt.honesty_invariants)) {
    if (key === 'demo_apps_count') continue;
    assert.equal(val, true, `honesty_invariant ${key} must be true`);
  }
});

test('F3 Capability Center UI Contract: never promotes WAIT_AUTH, UNAVAILABLE, or NON_OFFICIAL entries to READY', async () => {
  const createdNodes = [];
  const doc = {
    documentElement: { dataset: { lang: 'zh' } },
    body: {
      append(node) { createdNodes.push(node); },
      querySelector() { return null; },
    },
    createElement(tag) {
      const attrs = new Map();
      const el = {
        tagName: tag.toUpperCase(),
        className: '',
        id: '',
        innerHTML: '',
        textContent: '',
        open: false,
        dataset: {},
        style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.get(k) ?? null; },
        append() {},
        prepend() {},
        replaceChildren() {},
        addEventListener() {},
        removeEventListener() {},
        querySelector() { return null; },
        querySelectorAll() { return []; },
        showModal() { this.open = true; },
        close() { this.open = false; },
        remove() {},
      };
      return el;
    },
    getElementById() { return null; },
  };

  const view = {};
  const ctx = {
    root: { ownerDocument: doc },
    view,
    ui: { toast() {} },
    on() { return () => {}; },
    emit() {},
    http: async reqPath => {
      if (reqPath.startsWith('/api/features/capabilities/catalog')) {
        return {
          entries: [
            {
              id: 'github',
              name: 'GitHub',
              name_zh: 'GitHub',
              category: 'dev',
              preset: 'global',
              provenance: 'official_mcp',
              availability: 'AUTH_REQUIRED',
              official_mcp_verified: false,
              connection: { provider_id: 'github', state: 'AUTH_REQUIRED', receipt_ref: null, reason: 'live_credentials_absent' },
            },
            {
              id: 'train_12306',
              name: '12306',
              name_zh: '12306',
              category: 'travel',
              preset: 'cn',
              provenance: 'community_mcp',
              availability: 'UNVERIFIED',
              official_mcp_verified: false,
              connection: { provider_id: 'train_12306', state: 'UNCONFIGURED', receipt_ref: null, reason: 'community_or_third_party_mcp' },
            },
            {
              id: 'shopify_shop',
              name: 'Shopify Shop',
              name_zh: 'Shopify Shop',
              category: 'shopping',
              preset: 'global',
              provenance: 'official_mcp',
              availability: 'UNVERIFIED',
              official_mcp_verified: false,
              connection: { provider_id: 'shopify_shop', state: 'UNCONFIGURED', receipt_ref: null, reason: 'live_mcp_transport_not_bound' },
            },
          ],
        };
      }
      return { entries: [], plugins: [] };
    },
  };

  const center = mountCapabilityCenter(ctx);
  try {
    center.open('cn');
    await new Promise(r => setImmediate(r));
    const cnSnap = center.snapshot();
    assert.equal(cnSnap.entries.length, 1);
    assert.equal(cnSnap.entries[0].id, 'train_12306');
    assert.notEqual(cnSnap.entries[0].availability, 'READY');

    center.open('global');
    await new Promise(r => setImmediate(r));
    const globalSnap = center.snapshot();
    assert.equal(globalSnap.entries.length, 2);
    for (const entry of globalSnap.entries) {
      assert.notEqual(entry.availability, 'READY', `${entry.id} must NOT project as READY without verified readback`);
    }
  } finally {
    center.dispose?.();
  }
});
