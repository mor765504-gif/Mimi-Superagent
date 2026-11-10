// Owning index defines inventory; registration is distinct from lazy mounting.
import { readFile, access } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';
export async function expectedFeatures(root) {
  const {lines,direct_reuse}=JSON.parse(await readFile(path.join(root,'docs/worklines/index.json'),'utf8'));
  const server=lines.map(line=>line.feature_id).sort();
  const browser=server.filter(id=>!['gu_injection','enterprise_access'].includes(id));
  const all=[...server,...direct_reuse.map(line=>line.feature_id)].sort();
  assert.equal(server.length,30,'fixed owning server inventory');
  assert.equal(browser.length,28,'fixed browser inventory');
  assert.equal(all.length,41,'owners and reuse aliases');
  assert.equal(new Set(all).size,all.length,'unique owning feature IDs and aliases');
  for(const id of server) await access(path.join(root,'server/features',id,'feature.py'));
  for(const id of browser) await access(path.join(root,'web/features',id,'feature.js'));
  // Import only generated descriptors. Their dynamic load functions stay uncalled.
  const {featureEntries}=await import(pathToFileURL(path.join(root,'web/shell/feature-registry.generated.js')).href);
  assert.deepEqual(featureEntries.map(f=>f.id).sort(),server,'generated owning declarations match index');
  assert.deepEqual(featureEntries.filter(f=>typeof f.load==='function').map(f=>f.id).sort(),browser,'generated browser loaders match index');
  assert.deepEqual(featureEntries.flatMap(f=>[f.id,...f.aliases]).sort(),all,'complete generated alias inventory');
  for(const line of lines) assert.equal(featureEntries.find(f=>f.id===line.feature_id).owner,line.id,'owning line');
  for(const alias of direct_reuse) assert.equal(featureEntries.find(f=>f.aliases.includes(alias.feature_id)).owner,alias.owner,'reuse owner');
  return {server,browser,all};
}
export function mountedExpression(ids) {
  return `JSON.stringify([...window.ui26.mounted].sort())===${JSON.stringify(JSON.stringify(ids))} && window.ui26.failed.length===0`;
}
export function registeredInventoryExpression({server,browser,all}) {
  return `(()=>{const entries=window.ui26.entries;return JSON.stringify(entries.map(f=>f.id).sort())===${JSON.stringify(JSON.stringify(server))} && JSON.stringify(entries.filter(f=>f.declaration==='browser').map(f=>f.id).sort())===${JSON.stringify(JSON.stringify(browser))} && JSON.stringify(entries.flatMap(f=>[f.id,...f.aliases]).sort())===${JSON.stringify(JSON.stringify(all))}})()`;
}
export function requiredMountedExpression(ids) {
  return `(${JSON.stringify(ids)}).every(id=>window.ui26.mounted.includes(id)) && window.ui26.failed.length===0`;
}
