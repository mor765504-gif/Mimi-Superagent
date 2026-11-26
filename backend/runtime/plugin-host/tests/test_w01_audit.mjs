import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const AUDIT_DIR = path.resolve(THIS_DIR, '../audit');
const REPO_ROOT = path.resolve(THIS_DIR, '../../..');
const UPSTREAM_DSH_DIR = process.env.DSH_UPSTREAM_DIR || '/Users/jeonchoi/Dev/v17p-runtime/upstream-dsh-4b399c39';
const HAS_UPSTREAM_DSH = fs.existsSync(path.join(UPSTREAM_DSH_DIR, 'package.json'));

const VALID_CLASSIFICATIONS = new Set([
  'direct_reuse',
  'minimal_mit_extraction',
  'thin_mimi_adapter',
  'unsupported',
]);
const SHA256_RE = /^[0-9a-f]{64}$/;
const SRI_RE = /^sha(?:256|384|512)-[A-Za-z0-9+/]+={0,2}$/;

function readJson(filename) {
  const full = path.join(AUDIT_DIR, filename);
  assert.ok(fs.existsSync(full), `Missing required audit file: ${full}`);
  return JSON.parse(fs.readFileSync(full, 'utf8'));
}

function sha256File(fullPath) {
  return crypto.createHash('sha256').update(fs.readFileSync(fullPath)).digest('hex');
}

function computeTreeSha256(rootDir, relDir) {
  const full = path.join(rootDir, relDir);
  const files = [];
  (function walk(dir, prefix = '') {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      if (['node_modules', 'dist', 'lib', 'tests'].includes(ent.name)) continue;
      const rel = prefix ? `${prefix}/${ent.name}` : ent.name;
      if (ent.isDirectory()) walk(path.join(dir, ent.name), rel);
      else files.push(rel);
    }
  })(full);
  const hash = crypto.createHash('sha256');
  for (const rel of files) {
    hash.update(`${rel}:${sha256File(path.join(full, rel))}\n`);
  }
  return hash.digest('hex');
}

function findBunBinary() {
  const candidates = [
    process.env.BUN_BIN,
    '/Users/jeonchoi/.bun/bin/bun',
    'bun',
  ].filter(Boolean);
  for (const bin of candidates) {
    try {
      execFileSync(bin, ['--version'], { stdio: 'pipe' });
      return bin;
    } catch {
      // try next candidate
    }
  }
  return null;
}

test('W01 audit deliverables exist and CLOSURE_REPORT.md documents key sections', () => {
  for (const name of ['REUSE_MATRIX.json', 'CLOSURE_REPORT.md', 'LICENSE_AUDIT.json', 'PINNED_SAMPLES.json']) {
    const full = path.join(AUDIT_DIR, name);
    assert.ok(fs.existsSync(full), `Expected audit deliverable ${name}`);
    assert.ok(fs.statSync(full).size > 200, `Audit deliverable ${name} should be non-trivial`);
  }
  const report = fs.readFileSync(path.join(AUDIT_DIR, 'CLOSURE_REPORT.md'), 'utf8');
  assert.match(report, /v26\.13\.1/);
  assert.match(report, /3\.12\.16/);
  assert.match(report, /ctx\.tools/);
  assert.match(report, /ctx\.subprocess/);
  assert.match(report, /ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX/);
});

test('REUSE_MATRIX.json schema completeness, exclusions, and Mimi baseline anchors', () => {
  const matrix = readJson('REUSE_MATRIX.json');
  assert.equal(matrix.schema_version, 'v17p-w01-reuse-matrix/1');
  assert.equal(matrix.workstream, 'V17P-W01');
  assert.equal(matrix.upstream.commit, '4b399c39a6d1479cd84ca591b4d7c88e24d38a96');
  assert.equal(matrix.upstream.version, '0.2.3-alpha.2');
  assert.equal(matrix.upstream.license, 'MIT');

  for (const [file, digest] of Object.entries(matrix.upstream.root_file_digests)) {
    assert.match(digest, SHA256_RE, `Invalid root SHA-256 for ${file}`);
  }

  assert.ok(Array.isArray(matrix.modules) && matrix.modules.length >= 25);
  const seenIds = new Set();
  const seenPaths = new Set();
  for (const mod of matrix.modules) {
    assert.ok(typeof mod.id === 'string' && mod.id.length > 0);
    assert.ok(!seenIds.has(mod.id), `Duplicate module id: ${mod.id}`);
    seenIds.add(mod.id);
    assert.ok(!seenPaths.has(mod.upstream_path), `Duplicate upstream_path: ${mod.upstream_path}`);
    seenPaths.add(mod.upstream_path);
    assert.ok(VALID_CLASSIFICATIONS.has(mod.classification), `Invalid classification for ${mod.id}: ${mod.classification}`);
    assert.equal(mod.license, 'MIT', `Expected MIT for DSH module ${mod.id}`);
    assert.ok(mod.file_digests && Object.keys(mod.file_digests).length > 0, `Missing file_digests for ${mod.id}`);
    for (const [k, v] of Object.entries(mod.file_digests)) {
      assert.match(v, SHA256_RE, `Invalid digest for ${mod.id}:${k}`);
    }
    assert.ok(Array.isArray(mod.direct_external_deps));
    assert.ok(Array.isArray(mod.transitive_external_deps));
    if (mod.classification === 'unsupported') {
      assert.equal(mod.target_destination, null, `Unsupported module ${mod.id} must have null target_destination`);
    } else {
      assert.ok(
        typeof mod.target_destination === 'string' &&
          (mod.target_destination.startsWith('runtime/plugin-host/') || mod.target_destination.startsWith('adapters/plugin_gateway/')),
        `Unexpected target_destination for ${mod.id}: ${mod.target_destination}`,
      );
    }
    assert.ok(typeof mod.rationale === 'string' && mod.rationale.length > 10);
    assert.ok(typeof mod.rollback === 'string' && mod.rollback.length > 5);
  }

  // Verify mandatory DSH modules and exclusions are covered
  for (const reqPath of [
    'vendor/cordis',
    'vendor/cosmokit',
    'vendor/schemastery',
    'vendor/group',
    'vendor/include',
    'vendor/loader',
    'vendor/hmr',
    'vendor/timer',
    'packages/util/plugin-market-index',
    'packages/util/package-manifest',
    'packages/util/official-bundles',
    'packages/util/atomic-write',
    'packages/util/plugin-detail',
    'packages/boot/plugin-manager',
    'packages/boot/plugin-manager/src/install-spec.ts',
    'packages/boot/plugin-market',
    'packages/boot/app-boot',
    'packages/boot/app-boot/src/plugin-compatibility.ts',
    'packages/mcp/mcp-manager',
    'packages/mcp/mcp-client',
    'packages/mcp/mcp-resources',
    'packages/mcp/mcp-account',
    'packages/core/agent-loop',
    'packages/typert/protocol',
    'packages/core/session',
    'apps/desktop',
    'apps/web',
  ]) {
    assert.ok(seenPaths.has(reqPath), `REUSE_MATRIX.json missing required path: ${reqPath}`);
  }

  const exclusionCats = new Set(matrix.explicit_exclusions.map(e => e.category));
  for (const cat of ['dsh_agent_loop', 'typert_rpc_server', 'electron_and_react_web_ui', 'session_memory_storage_stores']) {
    assert.ok(exclusionCats.has(cat), `Missing explicit exclusion category: ${cat}`);
  }

  // Every recorded Mimi baseline anchor must exist in this worktree
  assert.ok(Array.isArray(matrix.mimi_baseline_anchors) && matrix.mimi_baseline_anchors.length >= 9);
  for (const anchor of matrix.mimi_baseline_anchors) {
    assert.ok(fs.existsSync(path.join(REPO_ROOT, anchor.path)), `Missing Mimi baseline anchor in repo: ${anchor.path}`);
  }
});

test('LICENSE_AUDIT.json schema completeness and permissive license closure', () => {
  const audit = readJson('LICENSE_AUDIT.json');
  const matrix = readJson('REUSE_MATRIX.json');
  assert.equal(audit.schema_version, 'v17p-w01-license-audit/1');
  assert.equal(audit.overall_status, 'PASS_MINIMAL_CLOSURE');
  assert.equal(audit.summary.minimal_runtime_incompatible_count, 0);
  assert.equal(audit.summary.minimal_runtime_missing_license_count, 0);

  const allowed = new Set(audit.policy.allowed_runtime_licenses);
  const auditedExternal = new Map();
  for (const dep of audit.minimal_closure_external_dependencies) {
    assert.ok(allowed.has(dep.license), `Non-permissive license in minimal closure: ${dep.name}@${dep.version} (${dep.license})`);
    assert.equal(dep.status, 'APPROVED');
    assert.match(dep.integrity, SRI_RE, `Invalid SRI integrity for ${dep.name}@${dep.version}`);
    auditedExternal.set(`${dep.name}@${dep.version}`, dep);
  }

  // Cross-check: every external dep of direct_reuse or tier0/tier1/tier2 minimal_mit_extraction is audited (or explicitly flagged as excluded from extracted subset)
  const flaggedNames = new Set(audit.flagged_or_excluded_licenses.map(f => f.name));
  for (const mod of matrix.modules) {
    if (mod.classification === 'direct_reuse') {
      for (const spec of [...mod.direct_external_deps, ...mod.transitive_external_deps]) {
        assert.ok(auditedExternal.has(spec), `Direct-reuse external dep missing from LICENSE_AUDIT.json: ${spec} (from ${mod.id})`);
      }
    }
  }
  assert.ok(flaggedNames.has('lru-cache'), 'Expected BlueOak-1.0.0 lru-cache to be transparently flagged');
  assert.ok(flaggedNames.has('@anthropic-ai/claude-agent-sdk'), 'Expected proprietary claude-agent-sdk to be flagged as excluded');
  assert.ok(flaggedNames.has('@deepseek-ai/libreoffice-kit'), 'Expected MPL-2.0 libreoffice-kit to be flagged as excluded');
});

test('PINNED_SAMPLES.json pins real format-1 index, community Cordis plugins, and MCP Apps sample', () => {
  const samples = readJson('PINNED_SAMPLES.json');
  assert.equal(samples.schema_version, 'v17p-w01-pinned-samples/1');

  // a) Market index
  const idx = samples.market_index;
  assert.equal(idx.format, 1);
  assert.ok(idx.pinned_url.startsWith('https://'));
  assert.match(idx.index_sha256, SHA256_RE);
  assert.match(idx.npm_tarball_integrity, SRI_RE);
  assert.ok(idx.observed_plugin_count > 100);
  assert.ok(idx.offline_cache_policy && typeof idx.offline_cache_policy.strategy === 'string');

  // b) Community Cordis native plugins
  assert.ok(Array.isArray(samples.cordis_native_plugins) && samples.cordis_native_plugins.length >= 1);
  for (const plugin of samples.cordis_native_plugins) {
    assert.ok(typeof plugin.package_name === 'string' && plugin.package_name.length > 0);
    assert.ok(typeof plugin.pinned_version === 'string' && plugin.pinned_version.length > 0);
    assert.equal(plugin.license, 'MIT');
    assert.match(plugin.tarball_sha256, SHA256_RE);
    assert.match(plugin.npm_integrity, SRI_RE);
    assert.ok(Array.isArray(plugin.required_ctx_services) && plugin.required_ctx_services.length >= 1);
    assert.equal(plugin.bounded_harmless_operation.destructive, false);
    assert.equal(plugin.bounded_harmless_operation.requires_credentials, false);
  }

  // c) MCP Apps sample + real MCP server target
  const app = samples.mcp_apps_sample;
  assert.ok(app.resource_uri.startsWith('ui://'));
  assert.equal(app.resource_mime_type, 'text/html;profile=mcp-app');
  assert.match(app.pinned_commit, /^[0-9a-f]{40}$/);
  assert.match(app.sdk_npm_integrity, SRI_RE);
  for (const [f, d] of Object.entries(app.file_digests)) {
    assert.match(d, SHA256_RE, `Invalid SHA-256 for MCP Apps file ${f}`);
  }
  assert.equal(app.bounded_harmless_operation.destructive, false);

  const srv = samples.mcp_server_test_target;
  assert.equal(srv.package_name, '@modelcontextprotocol/server-everything');
  assert.match(srv.dsh_lock_npm_integrity, SRI_RE);
  assert.ok(Array.isArray(srv.bounded_harmless_operations) && srv.bounded_harmless_operations.length >= 3);
});

test('Upstream DSH commit & SHA-256 digests match REUSE_MATRIX.json', { skip: !HAS_UPSTREAM_DSH }, () => {
  const matrix = readJson('REUSE_MATRIX.json');
  const head = execFileSync('git', ['-C', UPSTREAM_DSH_DIR, 'rev-parse', 'HEAD'], { encoding: 'utf8' }).trim();
  assert.equal(head, matrix.upstream.commit, 'Upstream DSH commit mismatch');

  for (const [rel, expected] of Object.entries(matrix.upstream.root_file_digests)) {
    assert.equal(sha256File(path.join(UPSTREAM_DSH_DIR, rel)), expected, `Root digest mismatch for ${rel}`);
  }

  for (const mod of matrix.modules) {
    const base = path.join(UPSTREAM_DSH_DIR, mod.upstream_path);
    const isFile = fs.statSync(base).isFile();
    for (const [key, expected] of Object.entries(mod.file_digests)) {
      if (key === 'tree_sha256') {
        assert.equal(computeTreeSha256(UPSTREAM_DSH_DIR, mod.upstream_path), expected, `Tree SHA-256 mismatch for ${mod.upstream_path}`);
      } else if (isFile) {
        assert.equal(sha256File(path.join(UPSTREAM_DSH_DIR, key)), expected, `File SHA-256 mismatch for ${key}`);
      } else {
        assert.equal(sha256File(path.join(base, key)), expected, `Module file SHA-256 mismatch for ${mod.upstream_path}/${key}`);
      }
    }
  }
});

test('Live Node v26.13.1 smoke check on minimal DSH vendor & utility closure', { skip: !HAS_UPSTREAM_DSH }, async () => {
  // 1. Direct erasable-TS native Node v26 imports (zero build step)
  const marketSource = await import(pathToFileURL(path.join(UPSTREAM_DSH_DIR, 'packages/util/plugin-market-index/src/source.ts')).href);
  const parsedGitIndex = marketSource.parseGitMarketIndexSource(
    'git+https://github.com/deepseek-ai/deepseek-harness.git?path=index.json&ref=4b399c39a6d1479cd84ca591b4d7c88e24d38a96',
  );
  assert.equal(parsedGitIndex.repository, 'https://github.com/deepseek-ai/deepseek-harness.git');
  assert.equal(parsedGitIndex.path, 'index.json');
  assert.equal(parsedGitIndex.ref, '4b399c39a6d1479cd84ca591b4d7c88e24d38a96');

  const officialBundles = await import(pathToFileURL(path.join(UPSTREAM_DSH_DIR, 'packages/util/official-bundles/src/index.ts')).href);
  assert.ok(Array.isArray(officialBundles.OPTIONAL_BUNDLES) && officialBundles.OPTIONAL_BUNDLES.length >= 10);

  const dshError = await import(pathToFileURL(path.join(UPSTREAM_DSH_DIR, 'packages/util/error/src/index.ts')).href);
  const err = new dshError.HarnessError('smoke', 'SMOKE_CODE');
  assert.equal(err.code, 'SMOKE_CODE');

  // 2. Confirm Node v26 strip-only boundary on non-erasable TS syntax (parameter properties)
  await assert.rejects(
    () => import(pathToFileURL(path.join(UPSTREAM_DSH_DIR, 'packages/boot/plugin-manager/src/install-spec.ts')).href),
    (e) => e && e.code === 'ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX',
  );

  // 3. Compile zero-external-dep Tier-0 closure to pure ESM and run live in Node v26.13.1
  const bunBin = findBunBinary();
  assert.ok(bunBin, 'Expected bun binary to compile minimal TS closure into pure ESM for Node v26 smoke check');

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'v17p-w01-test-'));
  try {
    const entryPath = path.join(tmpDir, 'entry.ts');
    fs.writeFileSync(entryPath, `
export * as cosmokit from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'vendor/cosmokit/src/index.ts'))};
export { default as Schema } from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'vendor/schemastery/src/index.ts'))};
export * as cordis from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'vendor/cordis/src/index.ts'))};
export { default as TimerPlugin } from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'vendor/timer/src/index.ts'))};
export * as installSpec from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'packages/boot/plugin-manager/src/install-spec.ts'))};
export * as atomicWrite from ${JSON.stringify(path.join(UPSTREAM_DSH_DIR, 'packages/util/atomic-write/src/index.ts'))};
`);
    const buildScript = path.join(tmpDir, 'build.mjs');
    fs.writeFileSync(buildScript, `
const root = ${JSON.stringify(UPSTREAM_DSH_DIR)};
const wsMap = {
  "@deepseek-ai/cosmokit": root + "/vendor/cosmokit/src/index.ts",
  "@deepseek-ai/schemastery": root + "/vendor/schemastery/src/index.ts",
  "@deepseek-ai/cordis": root + "/vendor/cordis/src/index.ts",
  "@deepseek-ai/cordis-plugin-timer": root + "/vendor/timer/src/index.ts",
  "@deepseek-ai/dsh-error": root + "/packages/util/error/src/index.ts",
  "@deepseek-ai/dsh-package-manifest": root + "/packages/util/package-manifest/src/index.ts",
};
const res = await Bun.build({
  entrypoints: [${JSON.stringify(entryPath)}],
  outdir: ${JSON.stringify(tmpDir)},
  target: "node",
  format: "esm",
  naming: "minimal-closure.mjs",
  plugins: [{
    name: "dsh-ws",
    setup(build) {
      build.onResolve({ filter: /^@deepseek-ai\\// }, (args) => {
        if (wsMap[args.path]) return { path: wsMap[args.path] };
      });
    },
  }],
});
if (!res.success) {
  console.error(res.logs);
  process.exit(1);
}
`);
    execFileSync(bunBin, [buildScript], { stdio: 'pipe' });

    const bundlePath = path.join(tmpDir, 'minimal-closure.mjs');
    const mod = await import(pathToFileURL(bundlePath).href);

    // Exercise Cordis Context + Service + inject + reversible effect + fiber.dispose
    const { Context, Service } = mod.cordis;
    const ctx = new Context();
    const timerFiber = ctx.plugin(mod.TimerPlugin);
    let effectStarted = false;
    let effectDisposed = false;
    class ProbeToolsService extends Service {
      constructor(c) {
        super(c, 'tools', true);
        this.registered = new Map();
      }
      register(def) {
        return this.ctx.effect(() => {
          this.registered.set(def.name, def);
          return () => { this.registered.delete(def.name); };
        });
      }
    }
    const toolsFiber = ctx.plugin(ProbeToolsService);
    const pluginFiber = ctx.inject(['tools'], (sub) => {
      effectStarted = true;
      sub.tools.register({ name: 'probe_ping', execute: () => 'pong' });
      sub.effect(() => () => { effectDisposed = true; });
    });
    await Promise.all([timerFiber.await(), toolsFiber.await(), pluginFiber.await()]);
    assert.equal(effectStarted, true);
    assert.equal(ctx.tools.registered.has('probe_ping'), true);
    assert.equal(ctx.tools.registered.get('probe_ping').execute(), 'pong');

    // Unload only the plugin fiber and verify reversible tool unregistration
    await pluginFiber.dispose();
    assert.equal(effectDisposed, true);
    assert.equal(ctx.tools.registered.has('probe_ping'), false);
    await ctx.fiber.dispose();

    // Exercise Schemastery, Cosmokit, InstallSpec, and AtomicWrite
    const configSchema = mod.Schema.object({
      pluginId: mod.Schema.string().required(),
      enabled: mod.Schema.boolean().default(false),
    });
    assert.deepEqual(configSchema({ pluginId: 'dsh-test-autofix' }), { pluginId: 'dsh-test-autofix', enabled: false });
    assert.equal(mod.cosmokit.deepEqual({ a: [1, 2] }, { a: [1, 2] }), true);

    const parsedSpec = mod.installSpec.parseInstallSpec('dsh-test-autofix@0.1.3');
    assert.deepEqual(parsedSpec, {
      kind: 'registry',
      spec: 'dsh-test-autofix@0.1.3',
      name: 'dsh-test-autofix',
      range: '0.1.3',
    });
    assert.throws(() => mod.installSpec.parseInstallSpec('./relative/escape'), /absolute/);

    const atomicTarget = path.join(tmpDir, 'state.json');
    await mod.atomicWrite.writeFileAtomic(atomicTarget, '{"ok":true}\n', { mode: 0o600 });
    assert.equal(fs.readFileSync(atomicTarget, 'utf8'), '{"ok":true}\n');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
