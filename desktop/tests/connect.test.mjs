import test from 'node:test';
import assert from 'node:assert/strict';

import {
  normalizeServerUrl,
  normalizeAuthMode,
  resolveAuthStrategy,
  buildAuthRequest,
  resolveWorkspaceTarget,
  redactSecrets,
  classifyConnectionError,
} from '../ui/connect.js';

test('normalizeServerUrl accepts valid http and https origins and strips trailing slash', () => {
  assert.equal(normalizeServerUrl('https://mimi.example.com:18443/'), 'https://mimi.example.com:18443');
  assert.equal(normalizeServerUrl('  http://127.0.0.1:18260  '), 'http://127.0.0.1:18260');
  assert.equal(normalizeServerUrl('https://host.lima.internal:18443'), 'https://host.lima.internal:18443');
});

test('normalizeServerUrl rejects non-http protocols, embedded credentials, paths, and queries', () => {
  assert.throws(() => normalizeServerUrl(''), /enter a Mimi server URL/i);
  assert.throws(() => normalizeServerUrl('javascript:alert(1)'), /Only http:\/\/ and https:\/\//i);
  assert.throws(() => normalizeServerUrl('file:///etc/passwd'), /Only http:\/\/ and https:\/\//i);
  assert.throws(() => normalizeServerUrl('https://user:pass@mimi.example.com'), /embedded credentials/i);
  assert.throws(() => normalizeServerUrl('https://mimi.example.com/subpath'), /without a sub-path/i);
  assert.throws(() => normalizeServerUrl('https://mimi.example.com/?token=abc'), /query parameters/i);
});

test('resolveAuthStrategy picks remote when remoteEnabled or explicit remote mode', () => {
  assert.equal(resolveAuthStrategy({ authMode: 'auto', remoteEnabled: true }), 'remote');
  assert.equal(resolveAuthStrategy({ authMode: 'auto', remoteEnabled: false }), 'local');
  assert.equal(resolveAuthStrategy({ authMode: 'remote', remoteEnabled: false }), 'remote');
  assert.equal(resolveAuthStrategy({ authMode: 'local', remoteEnabled: true }), 'local');
  assert.equal(normalizeAuthMode('UNKNOWN'), 'auto');
});

test('buildAuthRequest constructs exact /api/remote/session request with X-Mimi-CSRF header', () => {
  const req = buildAuthRequest({
    baseUrl: 'https://host.lima.internal:18443/',
    authMode: 'auto',
    remoteEnabled: true,
    password: 'test-secret-password',
    deviceId: 'linux-desktop-01',
    deviceName: 'Ubuntu Desktop',
  });
  assert.equal(req.strategy, 'remote');
  assert.equal(req.url, 'https://host.lima.internal:18443/api/remote/session');
  assert.equal(req.method, 'POST');
  assert.equal(req.headers['Content-Type'], 'application/json');
  assert.equal(req.headers['X-Mimi-CSRF'], '1');
  assert.deepEqual(req.body, {
    password: 'test-secret-password',
    device_id: 'linux-desktop-01',
    device_name: 'Ubuntu Desktop',
  });
});

test('buildAuthRequest constructs exact /api/local-login request for local host', () => {
  const req = buildAuthRequest({
    baseUrl: 'http://127.0.0.1:18260',
    authMode: 'auto',
    remoteEnabled: false,
    password: 'local-secret-password',
  });
  assert.equal(req.strategy, 'local');
  assert.equal(req.url, 'http://127.0.0.1:18260/api/local-login');
  assert.equal(req.method, 'POST');
  assert.deepEqual(req.body, { password: 'local-secret-password' });
  assert.equal(req.headers['X-Mimi-CSRF'], undefined);
});

test('resolveWorkspaceTarget always points to server root without duplicating frontend', () => {
  assert.equal(resolveWorkspaceTarget('https://host.lima.internal:18443'), 'https://host.lima.internal:18443/');
});

test('redactSecrets and classifyConnectionError never leak passwords or remote tokens', () => {
  const secret = 'SuperSecretPass99';
  const leaked = `Failed with password ${secret} and mimi_rt_abcdef123456 and ui26_remote_session=xyz999`;
  const redacted = redactSecrets(leaked, [secret]);
  assert.ok(!redacted.includes(secret));
  assert.ok(!redacted.includes('mimi_rt_abcdef123456'));
  assert.ok(!redacted.includes('xyz999'));

  const classified = classifyConnectionError(`network connect refused ${secret}`, [secret]);
  assert.ok(!classified.includes(secret));
  assert.match(classified, /Could not reach server/i);
});
