// Owning index defines modules; two explicitly server-only modules have no UI.
import { readFile, access } from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
export async function expectedFeatures(root) {
  const {lines}=JSON.parse(await readFile(path.join(root,'docs/worklines/index.json'),'utf8'));
  const server=lines.map(line=>line.feature_id).sort();
  const browser=server.filter(id=>!['gu_injection','enterprise_access'].includes(id));
  assert.equal(new Set(server).size,server.length,'unique owning feature IDs');
  for(const id of server) await access(path.join(root,'server/features',id,'feature.py'));
  for(const id of browser) await access(path.join(root,'web/features',id,'feature.js'));
  const generated=await readFile(path.join(root,'web/shell/feature-registry.generated.js'),'utf8');
  const generatedIds=[...generated.matchAll(/\bid:\s*"([^"]+)"/g)].map(m=>m[1]).sort();
  assert.deepEqual(generatedIds,browser,'generated browser registry matches intended index modules');
  return {server,browser};
}
export function mountedExpression(ids) {
  return `JSON.stringify([...window.ui26.mounted].sort())===${JSON.stringify(JSON.stringify(ids))} && window.ui26.failed.length===0`;
}
