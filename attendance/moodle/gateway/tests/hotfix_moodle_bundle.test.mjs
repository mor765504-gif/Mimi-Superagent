import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { privateFixture, baseUrl } from './fixtures/transport/helpers.mjs';

// Dual-stack synthetic host: IPv6 is listed first, as the production resolver returned it.
const dualStackHost = 'cdn.hotfix-ipv4.test';
registerHooks({
  load(url, context, nextLoad) {
    if (url !== 'node:dns/promises') return nextLoad(url, context);
    return {
      format: 'module',
      shortCircuit: true,
      source: `import dns from 'node:dns';
const real = dns.promises.lookup;
export async function lookup(host, options) {
  if (host === ${JSON.stringify(dualStackHost)}) return [{address:'2606:4700::1111',family:6},{address:'93.184.216.34',family:4}];
  return real(host, options);
}`,
    };
  },
});

test('resolveHost orders IPv4 addresses before IPv6 for dual-stack hosts', async t => {
  const { createTransport } = await import('../transport.mjs');
  const { ref } = await privateFixture(t);
  const client = createTransport({ authStateRef: ref, baseUrl, policy: {},
    fetchImpl: async () => { throw new Error('no network in this test'); } });
  assert.deepEqual(await client.resolveHost(dualStackHost), ['93.184.216.34', '2606:4700::1111']);
});

test('serializableSafe keeps site_ref exactly as the host value', async () => {
  const { serializableSafe } = await import('../assignment.mjs');
  const siteRef = 'https://learning.monash.edu';
  assert.deepEqual(serializableSafe({ site_ref: siteRef, account_ref: 'a', course_id: 1, kind: 'assignment', object_id: 2 }),
    { site_ref: siteRef, account_ref: 'a', course_id: 1, kind: 'assignment', object_id: 2 });
  assert.deepEqual(serializableSafe([{ site_ref: siteRef }]), [{ site_ref: siteRef }]);
});

test('serializableSafe still strips credentials from non-identity URLs', async () => {
  const { serializableSafe } = await import('../assignment.mjs');
  assert.equal(serializableSafe({ url: 'https://user:pw@learning.monash.edu/mod/assign/view.php?id=1#frag' }).url,
    'https://learning.monash.edu/mod/assign/view.php?id=1');
});
