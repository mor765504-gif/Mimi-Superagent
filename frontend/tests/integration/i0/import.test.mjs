import test from 'node:test';
import assert from 'node:assert/strict';
import { readdir, readFile, stat } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { posix as path, sep } from 'node:path';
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

test('shell and feature module dependencies match the manifest and resolve locally', async () => {
  const references = [
    /^[ \t]*import\s*(?:[^;'"]+?\s+from\s*)?(['"])([^'"\r\n]+)\1/gm,
    /^\s*export\s+(?:\{[^}]*\}|\*(?:\s+as\s+\w+)?)\s+from\s+(['"])([^'"\r\n]+)\1/gm,
    /\bimport\s*\(\s*(['"])([^'"\r\n]+)\1/g,
  ];
  // Enterprise's computed import receives module paths through these calls.
  const enterpriseLoads = /\b(?:load\s*\(\s*|mount\s*\(\s*['"][^'"]+['"]\s*,\s*)(['"])([^'"\r\n]+)\1/g;
  const observed = {};
  for (const directory of ['web/shell', 'web/features']) {
    for (const entry of await readdir(directory, { recursive: true })) {
      if (!/\.m?js$/.test(entry) || /(?:^|\/)tests\/|\.test\.m?js$/.test(entry.split(sep).join("/"))) continue;
      const file = path.join(directory, entry.split(sep).join('/'));
      const source = await readFile(file, 'utf8');
      const patterns = file === 'web/shell/enterprise.js' ? [...references, enterpriseLoads] : references;
      const specifiers = [...new Set(patterns.flatMap(pattern =>
        Array.from(source.matchAll(pattern), match => match[2])))].sort();
      if (specifiers.length) observed[file] = specifiers;
      for (const specifier of specifiers) {
        const isWebAbsolute = specifier.startsWith('/web/');
        assert.ok(isWebAbsolute || specifier.startsWith('./') || specifier.startsWith('../'), `${file}: ${specifier}`);
        const target = isWebAbsolute ? path.normalize(specifier.slice(1))
          : path.normalize(path.join(path.dirname(file), specifier));
        assert.ok(target.startsWith('web/'), `${file}: ${specifier} leaves web/`);
        assert.ok((await stat(target)).isFile(), `${file}: ${specifier} must resolve to a file`);
      }
    }
  }
  assert.deepEqual(observed, manifest.module_dependencies);
});
