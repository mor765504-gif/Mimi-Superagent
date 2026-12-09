import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { exportCatalog } from '../../../tools/export-genui-catalog.mjs';

test('canonical export is deterministic and all examples compile in actual U13', async () => {
  const catalog = process.env.U13_CATALOG;
  assert.ok(catalog, 'set U13_CATALOG to actual U13 catalog.js');
  const first = await exportCatalog(catalog, process.env.U14_ACTIONS);
  const second = await exportCatalog(catalog, process.env.U14_ACTIONS);
  assert.deepEqual(first, second);
  assert.equal(first.bundle.components.length, 16);
  assert.equal(first.bundle.examples.length, 3);
  assert.equal(first.bundle.catalog_version, 'mimi-ui/1');
  assert.equal(first.serialized, await readFile(new URL('../../../prompts/genui/catalog.generated.json', import.meta.url), 'utf8'));
  assert.equal(first.markdown, await readFile(new URL('../../../prompts/genui/catalog.generated.md', import.meta.url), 'utf8'));
});
