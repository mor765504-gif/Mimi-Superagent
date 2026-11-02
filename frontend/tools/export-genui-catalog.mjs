#!/usr/bin/env node
// U13 owns every tag/property. This exporter never defines a second catalog/parser.
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { resolve, dirname } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
const root = fileURLToPath(new URL('../', import.meta.url));
const stable = value => Array.isArray(value) ? value.map(stable) : value && typeof value === 'object'
  ? Object.fromEntries(Object.keys(value).sort().map(k => [k, stable(value[k])])) : value;
const json = value => JSON.stringify(stable(value), null, 2) + '\n';
const sha = text => createHash('sha256').update(text).digest('hex');

export async function exportCatalog(catalogPath = resolve(root, 'web/shared/genui/catalog.js'),
  actionsPath = resolve(root, 'web/features/gu_actions/actions.js')) {
  const url = pathToFileURL(resolve(catalogPath));
  const { GU_CAT, CATALOG_VERSION } = await import(url.href);
  if (!GU_CAT || typeof CATALOG_VERSION !== 'string') throw new Error('U13 GU_CAT/CATALOG_VERSION exports required');
  const { compileBlock } = await import(new URL('./blocks.js', url));
  const { guBuild } = await import(new URL('./renderer.js', url));
  const { actionKind } = await import(pathToFileURL(resolve(actionsPath)).href);
  const rules = (await readFile(resolve(root, 'prompts/genui/capability.md'), 'utf8')).replace(/\r\n/g, '\n').trim();
  const examples = JSON.parse(await readFile(resolve(root, 'prompts/genui/examples.json'), 'utf8'));
  for (const example of examples) {
    const block = compileBlock({raw_markup:example.markup, closed:true, catalog_version:CATALOG_VERSION,
      status:'complete', session_id:'export-validation', message_id:example.id, block_id:'ui_0', state_revision:0});
    if (!block.valid || !block.actions_enabled) throw new Error(`${example.id}: ${block.diagnostics.join('; ')}`);
    const { root:tree } = guBuild({id:example.id, ui:{src:example.markup, S:{__cl:{}}}});
    const tags = new Set();
    function walk(n) {
      if (!n.t.startsWith('#')) tags.add(n.t);
      if (n.t === 'Button') actionKind(n.a);
      (n.k || []).forEach(walk);
    }
    walk(tree);
    example.components = [...tags].sort();
  }
  const components = Object.keys(GU_CAT).sort();
  const component_lines = Object.fromEntries(components.map(tag => {
    const c = GU_CAT[tag];
    const attrs = Object.keys(c.p).sort().map(key => `${key}${(c.need || []).includes(key)?'*':''}:${Array.isArray(c.p[key])?c.p[key].join('|'):c.p[key]}`);
    return [tag, `${tag}${c.raw?' (raw sandbox)':''}: ${attrs.join(', ') || '(no attributes)'}`];
  }));
  const bundle = {format_version:1, catalog_version:CATALOG_VERSION, protocol_version:'mimi-ui-blocks/1',
    components, component_lines, catalog:stable(GU_CAT), rules, examples};
  bundle.catalog_digest = sha(json(GU_CAT));
  bundle.bundle_digest = sha(json(bundle));
  const markdown = `<!-- Generated from U13 GU_CAT; do not edit. -->\n# ${CATALOG_VERSION}\n\nTypes: s=string (supports interpolation), n=finite number or expression, b=boolean, id=state identifier, x=restricted expression; *=required.\n\n${components.map(t=>'- '+component_lines[t]).join('\n')}\n\n${rules}\n\n${examples.map(e=>`Example ${e.id}: ${e.description}\n\n\`\`\`mimi-ui\n${e.markup}\n\`\`\``).join('\n\n')}\n`;
  return {bundle, markdown, serialized:json(bundle)};
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const option = (name, fallback) => { const i=args.indexOf(name); return i<0?fallback:args[i+1]; };
  const out = resolve(option('--out', resolve(root, 'prompts/genui')));
  const result = await exportCatalog(option('--catalog', resolve(root, 'web/shared/genui/catalog.js')),
    option('--actions', resolve(root, 'web/features/gu_actions/actions.js')));
  await mkdir(out, {recursive:true});
  await writeFile(resolve(out, 'catalog.generated.md'), result.markdown);
  await writeFile(resolve(out, 'catalog.generated.json'), result.serialized);
  console.log(`${result.bundle.catalog_version} ${result.bundle.components.length} components; ${result.bundle.examples.length} U13-validated examples; ${result.bundle.bundle_digest}`);
}
