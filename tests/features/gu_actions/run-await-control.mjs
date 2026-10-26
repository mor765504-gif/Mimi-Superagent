// Hash-bound composition of actual U13a4 consumer and I0 runtime; no Git/network.
import {cp,mkdtemp,readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const own=fileURLToPath(new URL('../../../',import.meta.url));
const out=path.join(own,'tests/features/gu_actions/evidence/attempt2');
const mode=process.argv[2]||'green';
if(!['probe','red','green'].includes(mode))throw Error('mode: probe | red | green');
try {await readFile('/Users/run176504/.control-plane/failover/STOP_REQUESTED');throw Error('STOP_REQUESTED present')}catch(e){if(e.code!=='ENOENT')throw e}
const sha=b=>createHash('sha256').update(b).digest('hex');
const manifest=JSON.parse(await readFile(path.join(out,'inputs.json'),'utf8'));
for(const item of Object.values(manifest.inputs)) {
 const bytes=await readFile(path.join(out,'inputs',item.copy));
 if(sha(bytes)!==item.sha256)throw Error('frozen input hash mismatch: '+item.copy);
}
const root=await mkdtemp('/tmp/u14-await-control-');
await cp(path.join(out,'inputs'),root,{recursive:true});
const producer=mode==='green'?path.join(own,'web/features/gu_actions/feature.js'):path.join(out,'feature.before.js');
const bytes=await readFile(producer);await writeFile(path.join(root,'web/features/gu_actions/feature.js'),bytes);
await cp(path.join(own,'tests/features/gu_actions/await-control.test.mjs'),path.join(root,'tests/features/gu_actions/await-control.test.mjs'));
const args=mode==='probe'?['--test','--test-name-pattern=C0 producer probe','tests/features/gu_renderer/restore-consumer.test.mjs']:
 ['--test','--test-skip-pattern=C0 producer probe','tests/features/gu_actions/await-control.test.mjs','tests/features/gu_actions/actions.test.mjs','tests/features/gu_renderer/restore-consumer.test.mjs'];
console.log(JSON.stringify({mode,root,command:[process.execPath,...args],producer_sha256:sha(bytes),inputs_manifest_sha256:sha(await readFile(path.join(out,'inputs.json')))},null,2));
const result=spawnSync(process.execPath,args,{cwd:root,stdio:'inherit'});
if(result.error)throw result.error;
process.exitCode=result.status;
