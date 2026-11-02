import {cp,mkdir,mkdtemp,readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const own=fileURLToPath(new URL('../../../',import.meta.url));
const out=path.join(own,'tests/features/gu_renderer/evidence/attempt4');
const snapshot=JSON.parse(await readFile(path.join(out,'native-snapshot.json'),'utf8')).snapshot;
const mode=process.argv[2]||'green',root=await mkdtemp('/tmp/u13-restore-unit-');
const inputs={};
async function copy(source,relative) {
 const dest=path.join(root,relative);await mkdir(path.dirname(dest),{recursive:true});
 const bytes=await readFile(source);await writeFile(dest,bytes);
 inputs[source]=createHash('sha256').update(bytes).digest('hex');
}
await cp(path.join(own,'web/shared/genui'),path.join(root,'web/shared/genui'),{recursive:true});
for(const relative of ['web/shared/genui-state.js','tests/features/gu_renderer/restore-consumer.test.mjs','tests/features/gu_renderer/identity-fixture.mjs'])await copy(path.join(own,relative),relative);
await copy(path.join(snapshot,'web/features/gu_actions/actions.js'),'web/features/gu_actions/actions.js');
await copy(path.join(snapshot,'web/features/gu_actions/feature.js'),'web/features/gu_actions/feature.js');
await copy(mode==='red'?path.join(out,'feature.before.js'):path.join(own,'web/features/gu_renderer/feature.js'),'web/features/gu_renderer/feature.js');
console.log(JSON.stringify({mode,root,inputs},null,2));
const result=spawnSync(process.execPath,['--test','tests/features/gu_renderer/restore-consumer.test.mjs'],{cwd:root,stdio:'inherit'});
if(result.error)throw result.error;process.exitCode=result.status;
