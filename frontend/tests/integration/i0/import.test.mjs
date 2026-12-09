import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
const manifest = JSON.parse(await readFile('web/shell/import-manifest.json', 'utf8'));
const sha = value => createHash('sha256').update(value).digest('hex');
test('original CSS and reviewed workspace body match recorded baselines', async () => {
  const css = await readFile('web/styles/base.css', 'utf8');
  assert.equal(sha(css.slice(0, manifest.original_css_length)), manifest.original_css_sha256);
  const html = await readFile('index.html', 'utf8');
  assert.equal(manifest.original_body_sha256, '14411047748058872f23314ec5aafcc5d6ef42c0c6368eec7fce72ccc5449c92');
  assert.equal(sha(html.split('<body>')[1].split('<script type="module"')[0]), manifest.reviewed_body_sha256);
});
test('every original data-act switch action remains wired and mapped', async () => {
  const js = await readFile('web/shell/prototype.js', 'utf8');
  const mapping = JSON.parse(await readFile('contracts/common/action-map.json', 'utf8'));
  for (const action of manifest.original_actions) {
    assert.ok(js.includes(`case '${action}':`), action);
    assert.ok(mapping.some(row => row.action === action), action);
  }
  assert.equal(manifest.original_actions.length, 86);
});
