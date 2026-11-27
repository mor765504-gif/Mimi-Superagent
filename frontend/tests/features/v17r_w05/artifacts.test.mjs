import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import test from 'node:test';

import { artifactToTurnObject } from '../../../web/features/workshop/artifacts.js';
import {
  canonicalArtifactRevision,
  createArtifactVersionStore,
  verifyArtifactIntegrity,
} from '../../../web/shared/workshop/artifacts.js';

function sha256(text) {
  return crypto.createHash('sha256').update(Buffer.from(text, 'utf8')).digest('hex');
}

function createMemoryStorage() {
  const map = new Map();
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: key => map.delete(key),
    clear: () => map.clear(),
  };
}

test('W05-5: artifactToTurnObject aligns canonical revision without mismatched r-prefix', () => {
  const body = 'quarter=Q4\nrevenue=4200\n';
  const digest = sha256(body);
  const rawItem = {
    output_ref: 'out:report.csv',
    name: 'report.csv',
    material_ref: {
      revision: '1',
      sha256: digest,
      original_name: 'report.csv',
    },
  };
  const turnObj = artifactToTurnObject(rawItem);
  assert.equal(turnObj.kind, 'artifact');
  assert.equal(turnObj.ref_id, 'out:report.csv');
  assert.equal(turnObj.version, '1');
  assert.equal(turnObj.checksum, `sha256:${digest}`);
  assert.equal(canonicalArtifactRevision('r1'), '1');
  assert.equal(canonicalArtifactRevision('1'), '1');
  assert.equal(canonicalArtifactRevision('v2'), 'v2');

  // Explicit v2 version preserved; raw host path rejected
  const v2Obj = artifactToTurnObject({ output_ref: 'out:report.csv', version: 'v2', sha256: digest });
  assert.equal(v2Obj.version, 'v2');
  assert.throws(
    () => artifactToTurnObject({ output_ref: '/etc/passwd', name: 'passwd' }),
    err => err?.code === 'TURN_CONTEXT_FORGED_PATH',
  );
});

test('W05-5: verifyArtifactIntegrity rejects synthetic placeholder repeated-hex SHA-256', () => {
  const bytes = new TextEncoder().encode('tampered bytes');
  const realSha = sha256('tampered bytes');
  const syntheticSha = 'a'.repeat(64);

  assert.throws(
    () => verifyArtifactIntegrity(bytes, { expectedSha256: syntheticSha }),
    err => err?.code === 'ARTIFACT_SHA256_MISMATCH',
  );
  assert.throws(
    () => verifyArtifactIntegrity({ sha256: syntheticSha }, bytes),
    err => err?.code === 'ARTIFACT_SHA256_MISMATCH',
  );
  assert.equal(verifyArtifactIntegrity(bytes, { expectedSha256: realSha }), realSha);
  assert.equal(verifyArtifactIntegrity({ sha256: realSha }, bytes), realSha);
});

test('W05-5: artifact version store persists across restart and hydrates from backend authority', async () => {
  const storage = createMemoryStorage();
  const v1Text = 'v1 accepted report';
  const v2Text = 'v2 accepted report';
  const v1Sha = sha256(v1Text);
  const v2Sha = sha256(v2Text);

  const store1 = createArtifactVersionStore({ storage });
  store1.record('sess-1', {
    output_ref: 'out:report.md',
    name: 'report.md',
    material_ref: { revision: '1', sha256: v1Sha, original_name: 'report.md' },
    content: v1Text,
  });
  store1.record('sess-1', {
    output_ref: 'out:report.md',
    name: 'report.md',
    material_ref: { revision: '2', sha256: v2Sha, original_name: 'report.md' },
    content: v2Text,
  });
  assert.equal(store1.listVersions('sess-1', 'out:report.md').length, 2);

  // Simulate cold restart with fresh store backed by same persistent storage
  const store2 = createArtifactVersionStore({ storage });
  const restored = store2.listVersions('sess-1', 'out:report.md');
  assert.equal(restored.length, 2);
  assert.equal(store2.getVersion('sess-1', 'out:report.md', 'r1')?.sha256, v1Sha);
  assert.equal(store2.getVersion('sess-1', 'out:report.md', '1')?.sha256, v1Sha);
  assert.equal(store2.getVersion('sess-1', 'out:report.md', '2')?.sha256, v2Sha);
  assert.deepEqual(store2.listVersions('sess-other', 'out:report.md'), []);

  // Backend hydration on empty storage restores historical versions without cross-session leakage
  const store3 = createArtifactVersionStore();
  const hydrated = await store3.hydrateFromBackend('sess-1', {
    fetcher: async () => ({
      items: [
        {
          session_id: 'sess-1',
          output_ref: 'out:report.md',
          name: 'report.md',
          material_ref: { revision: '1', sha256: v1Sha, original_name: 'report.md' },
        },
        {
          session_id: 'sess-VICTIM',
          output_ref: 'out:report.md',
          name: 'secret.md',
          material_ref: { revision: '9', sha256: sha256('secret'), original_name: 'secret.md' },
        },
      ],
    }),
  });
  assert.equal(hydrated.length, 1);
  assert.equal(store3.listVersions('sess-1', 'out:report.md').length, 1);
  assert.equal(store3.getVersion('sess-1', 'out:report.md', '1')?.sha256, v1Sha);
});
