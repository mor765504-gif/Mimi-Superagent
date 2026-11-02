// Compile only the pinned, trusted upstream modules; never accept caller source.
import { readFileSync, writeFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
for (const name of ['article', 'utils']) {
  let source = readFileSync(new URL(`${name}.ts`, import.meta.url), 'utf8');
  if (name === 'article') source = source.replace("'../constants'", "'./constants.mjs'").replace("'./utils'", "'./utils.mjs'");
  const generated = stripTypeScriptTypes(source, { mode: 'strip' }).replace(/[ \t]+$/gm, '');
  writeFileSync(new URL(`${name}.mjs`, import.meta.url), generated);
}
