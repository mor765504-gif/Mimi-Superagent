import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

test('actual task drafts survive Today repaint and retain item isolation', () => {
  const fixture = fileURLToPath(new URL('./file_browser_check.py', import.meta.url));
  const result = spawnSync(process.env.UI26_PYTHON || 'python3', [fixture], {encoding: 'utf8', timeout: 60000});
  assert.equal(result.status, 0, `browser fixture failed: ${result.stdout}\n${result.stderr}\n${result.error || ''}`);
  const report = JSON.parse(result.stdout);
  assert.equal(report.status, 'PASS');
  assert.equal(report.checks.length, 4);
  assert.ok(report.checks.every(check => check.status === 'PASS'));
});
