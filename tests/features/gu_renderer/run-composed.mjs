// Compose isolated owner trees without changing either producer or replacing semantics.
import { cp, mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const u14 = resolve(process.env.UI26_U14_ROOT || root);
const u01 = resolve(process.env.UI26_U01_ROOT || resolve(root,'../U01'));
const u26 = resolve(process.env.UI26_U26_ROOT || root);
const ownTests = ['renderer.test.mjs', 'consumers.test.mjs', 'action-contract.test.mjs', 'identity.test.mjs', 'u01-identity.test.mjs'];
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
await mkdir(resolve(root, '.local'), {recursive:true});
const assembly = await mkdtemp(resolve(root, '.local/test-gu-renderer-'));
const inputs = [];
async function copy(source, relative) {
  const destination = resolve(assembly, relative);
  await mkdir(dirname(destination), {recursive:true});
  const bytes = await readFile(source);
  await cp(source, destination);
  if (!bytes.equals(await readFile(destination))) throw Error(`Copy differs: ${relative}`);
  inputs.push({source, assembled:relative, sha256:sha(bytes)});
}
try {
  for (const name of ['catalog.js', 'renderer.js', 'blocks.js', 'validate.mjs']) {
    await copy(resolve(root, 'web/shared/genui', name), `web/shared/genui/${name}`);
  }
  await copy(resolve(root, 'web/shared/genui-state.js'), 'web/shared/genui-state.js');
  await copy(resolve(root, 'web/features/gu_renderer/feature.js'), 'web/features/gu_renderer/feature.js');
  await copy(resolve(root, 'tests/features/gu_renderer/identity-fixture.mjs'), 'tests/features/gu_renderer/identity-fixture.mjs');
  await copy(resolve(u14, 'web/features/gu_actions/actions.js'), 'web/features/gu_actions/actions.js');
  await copy(resolve(u14, 'web/features/gu_actions/feature.js'), 'web/features/gu_actions/feature.js');
  for (const name of ownTests) await copy(resolve(root, 'tests/features/gu_renderer', name), `tests/features/gu_renderer/${name}`);
  // Run U14's unchanged test file against the byte-identical composed action module too.
  await copy(resolve(u14, 'tests/features/gu_actions/actions.test.mjs'), 'tests/features/gu_actions/actions.test.mjs');
  for (const relative of ['tools/export-genui-catalog.mjs', 'prompts/genui/capability.md', 'prompts/genui/examples.json', 'prompts/genui/catalog.generated.json', 'prompts/genui/catalog.generated.md']) {
    const source = resolve(u26, relative);
    inputs.push({source, sha256:sha(await readFile(source))});
  }
  for(const name of ['session.js','send.js','stream.js']) {
    const source=resolve(u01,'web/shared/chat',name);inputs.push({source,sha256:sha(await readFile(source))});
  }
  console.log(JSON.stringify({node:process.version, assembly, inputs}, null, 2));
  const result = spawnSync(process.execPath, ['--test', ...ownTests.map(name => `tests/features/gu_renderer/${name}`), 'tests/features/gu_actions/actions.test.mjs'], {
    cwd:assembly, env:{...process.env, UI26_U14_ROOT:assembly, UI26_U26_ROOT:u26, UI26_U01_ROOT:u01}, stdio:'inherit',
  });
  if (result.error) throw result.error;
  if (result.signal) throw Error(`Tests terminated: ${result.signal}`);
  for (const input of inputs) {
    if (sha(await readFile(input.source)) !== input.sha256) throw Error(`Producer changed during checks: ${input.source}`);
  }
  process.exitCode = result.status;
} finally {
  await rm(assembly, {recursive:true, force:true});
}
