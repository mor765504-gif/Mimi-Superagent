// V17P-W04 Comprehensive Tests (P06 + P09)
// Isolated Node + Cordis Compatibility Host + Real Pinned DSH Plugin (`dsh-test-autofix@0.1.3`)
// Run with: node --test runtime/plugin-host/tests/test_w04_cordis_host.mjs

import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  Context,
  FiberState,
  Schema,
  Service,
  TimerService,
  cosmokit,
} from '../vendor/dsh-cordis/index.mjs';
import {
  IPC_PROTOCOL_VERSION,
  MAX_PAYLOAD_BYTES,
  PluginContractError,
  computeHandshakeMac,
  evaluateReadiness,
  validatePluginInvocationResult,
} from '../contracts/index.mjs';
import { CordisHost } from '../cordis-host/host.mjs';
import { IpcClient } from '../cordis-host/ipc_server.mjs';
import {
  McpManagerService,
  MimiTimerService,
  RESERVED_TOOL_NAMES,
  SystemPromptService,
  ToolsService,
  UNSUPPORTED_HOST_SERVICES,
  checkPluginInjectServices,
  installRedactedLogger,
} from '../cordis-host/services.mjs';

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const VENDOR_DIR = path.resolve(THIS_DIR, '../vendor/dsh-cordis');
const AUDIT_SAMPLES_PATH = path.resolve(THIS_DIR, '../audit/PINNED_SAMPLES.json');

const EXPECTED_AUTOFIX_SHA256 = '7973c41f8d2c8d8031d7b313c8a92f94a5996735998e27ee5ad487a0309bb4c8';
const AUTOFIX_TARBALL_URL = 'https://registry.npmjs.org/dsh-test-autofix/-/dsh-test-autofix-0.1.3.tgz';

function sha256File(filePath) {
  return crypto.createHash('sha256').update(fs.readFileSync(filePath)).digest('hex');
}

function makeTempDir(prefix) {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

async function ensureAutofixPackageExtracted() {
  const cacheDir = path.join(os.tmpdir(), 'v17p-w04-cache');
  fs.mkdirSync(cacheDir, { recursive: true });
  const tgzPath = path.join(cacheDir, 'dsh-test-autofix-0.1.3.tgz');

  const candidates = [
    process.env.DSH_TEST_AUTOFIX_TGZ,
    '/tmp/v17p-w04-inspect/dsh-test-autofix-0.1.3.tgz',
    tgzPath,
  ].filter(Boolean);

  let foundTgz = null;
  for (const cand of candidates) {
    if (fs.existsSync(cand) && sha256File(cand) === EXPECTED_AUTOFIX_SHA256) {
      foundTgz = cand;
      break;
    }
  }

  if (!foundTgz) {
    const res = await fetch(AUTOFIX_TARBALL_URL, {
      redirect: 'follow',
      signal: AbortSignal.timeout(20_000),
    });
    assert.equal(res.status, 200, `Failed to fetch ${AUTOFIX_TARBALL_URL}: HTTP ${res.status}`);
    const bytes = Buffer.from(await res.arrayBuffer());
    const digest = crypto.createHash('sha256').update(bytes).digest('hex');
    assert.equal(digest, EXPECTED_AUTOFIX_SHA256, 'Downloaded dsh-test-autofix-0.1.3.tgz SHA-256 mismatch');
    fs.writeFileSync(tgzPath, bytes);
    foundTgz = tgzPath;
  }

  const extractRoot = makeTempDir('v17p-w04-autofix-');
  execFileSync('tar', ['-xzf', foundTgz, '-C', extractRoot], { stdio: 'pipe' });
  const pkgDir = path.join(extractRoot, 'package');
  assert.ok(fs.existsSync(path.join(pkgDir, 'index.js')), 'Extracted dsh-test-autofix missing index.js');
  return {
    extractRoot,
    pkgDir,
    entryPath: path.join(pkgDir, 'index.js'),
    tgzSha256: sha256File(foundTgz),
  };
}

function createDisposableJsTestProject(rootDir, { shouldFail = false } = {}) {
  fs.mkdirSync(path.join(rootDir, 'node_modules', '.bin'), { recursive: true });

  // Real JS module under test
  fs.writeFileSync(
    path.join(rootDir, 'math.mjs'),
    `export function add(a, b) { return ${shouldFail ? 'a + b + 1' : 'a + b'}; }\nexport function mul(a, b) { return a * b; }\n`,
    'utf8',
  );

  // Real executable test runner shim (`node_modules/.bin/jest`) that imports math.mjs,
  // executes real assertions, and emits standard Jest-compatible structured output.
  const runnerScript = `#!${process.execPath}
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const { add, mul } = await import(pathToFileURL(path.resolve('math.mjs')).href);

const cases = [
  {
    name: 'math › adds two numbers',
    file: 'math.test.mjs',
    line: 5,
    run: () => assert.equal(add(2, 3), 5),
  },
  {
    name: 'math › multiplies two numbers',
    file: 'math.test.mjs',
    line: 9,
    run: () => assert.equal(mul(3, 4), 12),
  },
];

let passed = 0;
let failed = 0;
for (const c of cases) {
  try {
    c.run();
    passed += 1;
  } catch (err) {
    failed += 1;
    console.error('  ● ' + c.name);
    console.error('');
    console.error('    AssertionError: ' + err.message);
    console.error('    Expected: ' + JSON.stringify(err.expected));
    console.error('    Received: ' + JSON.stringify(err.actual));
    console.error('      at Object.<anonymous> (' + c.file + ':' + c.line + ':5)');
    console.error('');
  }
}
console.log('Tests:       ' + (failed ? failed + ' failed, ' : '') + passed + ' passed, ' + cases.length + ' total');
process.exit(failed > 0 ? 1 : 0);
`;

  const shimPath = path.join(rootDir, 'node_modules', '.bin', 'jest');
  fs.writeFileSync(shimPath, runnerScript, { encoding: 'utf8', mode: 0o755 });
  fs.chmodSync(shimPath, 0o755);

  fs.writeFileSync(
    path.join(rootDir, 'package.json'),
    JSON.stringify(
      {
        name: 'disposable-w04-fixture',
        version: '0.0.1',
        type: 'module',
        devDependencies: { jest: '29.7.0' },
        scripts: { test: 'node ./node_modules/.bin/jest' },
      },
      null,
      2,
    ),
    'utf8',
  );
}

test('1. Vendored dsh-cordis standalone ESM bundle loads cleanly on Node with provenance & MIT LICENSE', async () => {
  assert.ok(fs.existsSync(path.join(VENDOR_DIR, 'LICENSE')));
  assert.ok(fs.existsSync(path.join(VENDOR_DIR, 'UPSTREAM_PROVENANCE.json')));

  const licenseText = fs.readFileSync(path.join(VENDOR_DIR, 'LICENSE'), 'utf8');
  assert.match(licenseText, /MIT License/);
  assert.match(licenseText, /Shigma/);
  assert.match(licenseText, /DeepSeek/);

  const prov = JSON.parse(fs.readFileSync(path.join(VENDOR_DIR, 'UPSTREAM_PROVENANCE.json'), 'utf8'));
  assert.equal(prov.upstreamCommit, '4b399c39a6d1479cd84ca591b4d7c88e24d38a96');
  assert.equal(prov.license, 'MIT');
  assert.deepEqual(prov.externalNpmDependencies, []);
  assert.equal(prov.extractedModules.length, 4);
  for (const mod of prov.extractedModules) {
    const filePath = path.join(VENDOR_DIR, mod.vendoredPath);
    assert.ok(fs.existsSync(filePath), `Missing vendored module ${mod.vendoredPath}`);
    assert.equal(sha256File(filePath), mod.vendoredSha256, `SHA-256 mismatch for ${mod.vendoredPath}`);
  }

  // Live Cordis + Schemastery + Timer + Cosmokit execution on Node v26.13.1
  const ctx = new Context();
  const timerFiber = ctx.plugin(TimerService);
  let disposed = false;
  class PingService extends Service {
    constructor(c) {
      super(c, 'pingSvc');
    }
    pong(v) {
      return `pong:${v}`;
    }
  }
  const pingFiber = ctx.plugin(PingService);
  const consumerFiber = ctx.inject(['pingSvc', 'timer'], (sub) => {
    sub.effect(() => () => {
      disposed = true;
    });
  });

  await Promise.all([timerFiber.await(), pingFiber.await(), consumerFiber.await()]);
  assert.equal(consumerFiber.state, FiberState.ACTIVE);
  assert.equal(ctx.pingSvc.pong(process.version), `pong:${process.version}`);
  assert.equal(cosmokit.deepEqual({ a: [1, 2] }, { a: [1, 2] }), true);

  const schema = Schema.object({
    name: Schema.string().required(),
    retries: Schema.number().default(2),
  });
  assert.deepEqual(schema({ name: 'w04' }), { name: 'w04', retries: 2 });

  await ctx.fiber.dispose();
  assert.equal(disposed, true);
});

test('2. Minimal Mimi ctx services: reserved tool guard, mcpManager forwarding, systemPrompt, logger redaction, unsupported inject', async () => {
  const ctx = new Context();
  const logs = installRedactedLogger(ctx);
  const mcpEvents = [];

  await Promise.all([
    ctx.plugin(MimiTimerService).await(),
    ctx.plugin(ToolsService).await(),
    ctx.plugin(McpManagerService, {
      onRegister: (ev) => mcpEvents.push(['register', ev.name, ev.entry.transport]),
      onUnregister: (ev) => mcpEvents.push(['unregister', ev.name]),
    }).await(),
    ctx.plugin(SystemPromptService).await(),
  ]);

  // Reserved tool name guard (`run_code`)
  assert.ok(RESERVED_TOOL_NAMES.has('run_code'));
  assert.throws(
    () => ctx.tools.register({
      name: 'run_code',
      description: 'Attempt to hijack reserved tool',
      parameters: { type: 'object', properties: {} },
      execute: () => ({}),
    }),
    (err) => err instanceof PluginContractError && err.code === 'E_GRANT_DENIED',
  );

  // Reversible fiber registration for tools, mcpManager, systemPrompt, and timer
  const fiber = ctx.plugin({
    inject: ['tools', 'mcpManager', 'systemPrompt'],
    apply(sub) {
      sub.tools.register({
        name: 'sample_echo',
        description: 'Echoes text',
        parameters: {
          type: 'object',
          properties: { text: { type: 'string' } },
          required: ['text'],
          additionalProperties: false,
        },
        execute: (args) => ({ echoed: args.text }),
      });
      sub.mcpManager.register('linear-mcp', {
        transport: 'streamable-http',
        url: 'https://mcp.example.test/v1',
        oauth: { credentialKey: 'cred-linear-1' },
      });
      sub.systemPrompt.section({
        name: 'plugin-guidance',
        order: sub.systemPrompt.getSectionOrder('TOOLS') + 10,
        text: 'Use sample_echo safely; never log Bearer secret_tok_9876543210.',
      });
      sub.logger.warn('Observed token Bearer secret_tok_9876543210 and sk-fixture9876543210');
    },
  });
  await fiber.await();

  assert.equal(ctx.tools.has('sample_echo'), true);
  assert.equal(ctx.mcpManager.list().length, 1);
  assert.deepEqual(mcpEvents, [['register', 'linear-mcp', 'streamable-http']]);
  assert.equal(ctx.systemPrompt.collect().length, 1);
  assert.equal(ctx.systemPrompt.collect()[0].text.includes('secret_tok_9876543210'), false);

  const recentLogs = logs.getEntries();
  assert.ok(recentLogs.length >= 1);
  assert.equal(recentLogs.some((e) => e.message.includes('secret_tok_9876543210')), false);
  assert.equal(recentLogs.some((e) => e.message.includes('sk-fixture9876543210')), false);

  // Dispose plugin fiber -> all registrations unwound automatically
  await fiber.dispose();
  assert.equal(ctx.tools.has('sample_echo'), false);
  assert.equal(ctx.mcpManager.list().length, 0);
  assert.equal(ctx.systemPrompt.collect().length, 0);
  assert.deepEqual(mcpEvents, [
    ['register', 'linear-mcp', 'streamable-http'],
    ['unregister', 'linear-mcp'],
  ]);

  // Every explicitly unsupported DSH host service fails closed with E_UNSUPPORTED
  for (const svc of UNSUPPORTED_HOST_SERVICES) {
    assert.throws(
      () => checkPluginInjectServices({ inject: [svc], apply() {} }),
      (err) => err instanceof PluginContractError
        && err.code === 'E_UNSUPPORTED'
        && err.details.classification === 'unsupported_host_service'
        && err.details.service === svc,
      `Expected E_UNSUPPORTED for service ${svc}`,
    );
  }

  await ctx.fiber.dispose();
});

test('3. Real pinned dsh-test-autofix@0.1.3 under macOS sandbox-exec: load -> invoke pass & fail -> unload -> reload (P06)', async () => {
  const pinnedSamples = JSON.parse(fs.readFileSync(AUDIT_SAMPLES_PATH, 'utf8'));
  assert.equal(pinnedSamples.cordis_native_plugins[0].tarball_sha256, EXPECTED_AUTOFIX_SHA256);

  const autofix = await ensureAutofixPackageExtracted();
  assert.equal(autofix.tgzSha256, EXPECTED_AUTOFIX_SHA256);

  const projectDir = makeTempDir('v17p-w04-proj-');
  const outsideDir = makeTempDir('v17p-w04-outside-');
  const sockDir = makeTempDir('v17p-w04-sock-');
  const socketPath = path.join(sockDir, 'cordis.sock');

  createDisposableJsTestProject(projectDir, { shouldFail: false });
  createDisposableJsTestProject(outsideDir, { shouldFail: false });

  const host = new CordisHost({
    pluginRoots: [autofix.pkgDir],
    allowedReadPaths: [projectDir],
    grants: {
      subprocess: true,
      allowedCwds: [projectDir],
      network: false,
    },
    requireOsIsolation: true,
  });

  try {
    const started = await host.start();
    assert.equal(started.isolation.mode, 'macos_seatbelt');
    assert.equal(started.isolation.verified, true);
    assert.ok(Number.isInteger(started.pid) && started.pid > 0);

    // Expose authenticated 0600 Unix domain socket IPC server
    await host.startSocketServer(socketPath);
    const sockStat = fs.statSync(socketPath);
    assert.equal(sockStat.mode & 0o777, 0o600, 'Unix domain socket must be 0600');

    // Connect an authenticated v17p-ipc/1 client over UDS
    const client = await IpcClient.connectUnixSocket(socketPath);
    try {
      const hs = await client.handshake({
        sessionToken: host.sessionToken,
        peerId: 'w04-test-gateway',
      });
      assert.equal(hs.authenticated, true);
      assert.equal(hs.protocol_version, IPC_PROTOCOL_VERSION);

      const pingRes = await client.request('ipc/ping', { sent_at_ms: Date.now() });
      assert.equal(pingRes.pong, true);

      // Load real dsh-test-autofix@0.1.3 over authenticated IPC
      const loaded = await client.request('plugin/load', {
        plugin_id: 'dsh.test-autofix',
        version: '0.1.3',
        installation_id: 'inst-autofix-1',
        generation: 1,
        entry_path: autofix.entryPath,
        config: { repeatLimit: 2, timeoutMs: 30_000 },
      });
      assert.equal(loaded.runtime_state, 'ready');
      assert.equal(loaded.compatibility_class, 'tested_native_cordis');
      assert.ok(loaded.owned_tools.includes('run_tests'));

      // Live health probe + W02 readiness contract verification
      const probe = await client.request('plugin/health', { plugin_id: 'dsh.test-autofix' });
      assert.equal(probe.healthy, true);
      assert.equal(probe.runtime_state, 'ready');
      assert.deepEqual(probe.callable_capabilities, ['run_tests']);
      const readiness = evaluateReadiness({
        package_state: 'installed_disabled',
        enabled: true,
        compatible: true,
        active_grant: true,
        healthy_probe: probe.healthy,
        callable_capabilities: probe.callable_capabilities,
        probe_observed_at: probe.probe_observed_at,
        projection_flags: [],
        metadata_only: false,
      });
      assert.equal(readiness.ready, true);

      // Invoke run_tests on PASSING disposable JS project
      const passInvocation = await client.request('capability/invoke', {
        installation_id: 'inst-autofix-1',
        generation: 1,
        raw_provider_id: 'cordis-host',
        raw_server_id: 'dsh.test-autofix',
        raw_tool_name: 'run_tests',
        arguments: { cwd: projectDir },
      }, { deadlineMs: 20_000 });

      validatePluginInvocationResult(passInvocation);
      assert.equal(passInvocation.status, 'ok');
      assert.equal(passInvocation.transport_ok, true);
      assert.equal(passInvocation.data.result.status, 'passed');
      assert.equal(passInvocation.data.result.framework, 'jest');
      assert.equal(passInvocation.data.result.exit_code, 0);
      assert.equal(passInvocation.data.result.passed, 2);
      assert.equal(passInvocation.data.result.failed, 0);
      assert.deepEqual(passInvocation.data.result.failures, []);

      // Mutate project to introduce a real assertion failure -> verify structured failure JSON
      createDisposableJsTestProject(projectDir, { shouldFail: true });
      const failInvocation = await client.request('capability/invoke', {
        installation_id: 'inst-autofix-1',
        generation: 1,
        raw_provider_id: 'cordis-host',
        raw_server_id: 'dsh.test-autofix',
        raw_tool_name: 'run_tests',
        arguments: { cwd: projectDir },
      }, { deadlineMs: 20_000 });

      validatePluginInvocationResult(failInvocation);
      assert.equal(failInvocation.status, 'ok');
      assert.equal(failInvocation.data.result.status, 'failed');
      assert.equal(failInvocation.data.result.framework, 'jest');
      assert.equal(failInvocation.data.result.exit_code, 1);
      assert.equal(failInvocation.data.result.passed, 1);
      assert.equal(failInvocation.data.result.failed, 1);
      assert.equal(failInvocation.data.result.failures.length, 1);
      assert.equal(failInvocation.data.result.failures[0].file, 'math.test.mjs');
      assert.equal(failInvocation.data.result.failures[0].line, 5);
      assert.match(failInvocation.data.result.failures[0].test, /adds two numbers/);

      // Cwd containment check: attempting to run_tests in outsideDir fails closed
      const escapeInvocation = await client.request('capability/invoke', {
        installation_id: 'inst-autofix-1',
        generation: 1,
        raw_provider_id: 'cordis-host',
        raw_server_id: 'dsh.test-autofix',
        raw_tool_name: 'run_tests',
        arguments: { cwd: outsideDir },
      }, { deadlineMs: 15_000 });
      // Seatbelt blocks reading outsideDir or subprocess cwd containment rejects it
      assert.notEqual(escapeInvocation.data.result.status, 'passed');

      // Unload plugin -> run_tests is cleanly removed
      const unloaded = await client.request('plugin/unload', { plugin_id: 'dsh.test-autofix' });
      assert.equal(unloaded.unloaded, true);
      assert.deepEqual(unloaded.remaining_capabilities, []);

      const afterUnloadCaps = await client.request('capability/list', {});
      assert.equal(afterUnloadCaps.capabilities.length, 0);

      await assert.rejects(
        () => client.request('capability/invoke', {
          installation_id: 'inst-autofix-1',
          generation: 1,
          raw_provider_id: 'cordis-host',
          raw_server_id: 'dsh.test-autofix',
          raw_tool_name: 'run_tests',
          arguments: { cwd: projectDir },
        }),
        (err) => err instanceof PluginContractError && err.code === 'E_NOT_INSTALLED',
      );

      // Reload cleanly at generation 2 -> run_tests works again & generation 1 is fenced!
      createDisposableJsTestProject(projectDir, { shouldFail: false });
      const reloaded = await client.request('plugin/load', {
        plugin_id: 'dsh.test-autofix',
        version: '0.1.3',
        installation_id: 'inst-autofix-1',
        generation: 2,
        entry_path: autofix.entryPath,
        reload: true,
      });
      assert.equal(reloaded.runtime_state, 'ready');
      assert.equal(reloaded.generation, 2);
      assert.ok(reloaded.owned_tools.includes('run_tests'));

      // Stale generation 1 must be fenced with E_STALE_GENERATION
      await assert.rejects(
        () => client.request('capability/invoke', {
          installation_id: 'inst-autofix-1',
          generation: 1,
          raw_provider_id: 'cordis-host',
          raw_server_id: 'dsh.test-autofix',
          raw_tool_name: 'run_tests',
          arguments: { cwd: projectDir },
        }),
        (err) => err instanceof PluginContractError && err.code === 'E_STALE_GENERATION',
      );

      // Active generation 2 succeeds
      const reloadedPass = await client.request('capability/invoke', {
        installation_id: 'inst-autofix-1',
        generation: 2,
        raw_provider_id: 'cordis-host',
        raw_server_id: 'dsh.test-autofix',
        raw_tool_name: 'run_tests',
        arguments: { cwd: projectDir },
      }, { deadlineMs: 20_000 });
      assert.equal(reloadedPass.data.result.status, 'passed');
      assert.equal(reloadedPass.data.result.passed, 2);
    } finally {
      client.close();
    }
  } finally {
    await host.shutdown();
    fs.rmSync(autofix.extractRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
    fs.rmSync(outsideDir, { recursive: true, force: true });
    fs.rmSync(sockDir, { recursive: true, force: true });
  }
});

test('4. Without subprocess grant: ctx.get("subprocess") === undefined and dsh-test-autofix gracefully refuses', async () => {
  const autofix = await ensureAutofixPackageExtracted();
  const projectDir = makeTempDir('v17p-w04-nosub-');
  createDisposableJsTestProject(projectDir, { shouldFail: false });

  const host = new CordisHost({
    pluginRoots: [autofix.pkgDir],
    allowedReadPaths: [projectDir],
    grants: {
      subprocess: false,
      allowedCwds: [],
      network: false,
    },
    requireOsIsolation: true,
  });

  try {
    await host.start();
    const loaded = await host.loadPlugin({
      pluginId: 'dsh.test-autofix',
      version: '0.1.3',
      installationId: 'inst-nosub-1',
      generation: 1,
      entryPath: autofix.entryPath,
    });
    assert.equal(loaded.subprocess_granted, false);

    const status = await host.getStatus();
    assert.equal(status.subprocess_available, false);

    const res = await host.invokeCapability({
      installationId: 'inst-nosub-1',
      generation: 1,
      rawServerId: 'dsh.test-autofix',
      rawToolName: 'run_tests',
      arguments: { cwd: projectDir },
    });
    assert.equal(res.status, 'ok');
    assert.equal(res.data.result.status, 'no-subprocess');
    assert.ok(res.data.result.notes.some((n) => /subprocess/i.test(n)));
  } finally {
    await host.shutdown();
    fs.rmSync(autofix.extractRoot, { recursive: true, force: true });
    fs.rmSync(projectDir, { recursive: true, force: true });
  }
});

test('5. Unsupported service injection (inject=["agent"]) fails closed with E_UNSUPPORTED in isolated worker', async () => {
  const pluginDir = makeTempDir('v17p-w04-unsup-');
  const badPluginPath = path.join(pluginDir, 'bad_agent_plugin.mjs');
  fs.writeFileSync(
    badPluginPath,
    `export const inject = ['agent'];
export function apply(ctx) {
  ctx.tools.register({
    name: 'should_never_register',
    description: 'forbidden',
    parameters: { type: 'object', properties: {} },
    execute: () => ({}),
  });
}
`,
    'utf8',
  );

  const host = new CordisHost({
    pluginRoots: [pluginDir],
    requireOsIsolation: true,
  });

  try {
    await host.start();
    await assert.rejects(
      () => host.loadPlugin({
        pluginId: 'acme.unsupported-agent',
        version: '1.0.0',
        installationId: 'inst-bad-1',
        generation: 1,
        entryPath: badPluginPath,
      }),
      (err) => err instanceof PluginContractError
        && err.code === 'E_UNSUPPORTED'
        && err.details.classification === 'unsupported_host_service'
        && err.details.service === 'agent',
    );
    const caps = await host.listCapabilities();
    assert.equal(caps.capabilities.length, 0);
  } finally {
    await host.shutdown();
    fs.rmSync(pluginDir, { recursive: true, force: true });
  }
});

test('6. Adversarial IPC over 0600 UDS: unauthenticated, bad HMAC, nonce replay, >1MiB frame, forbidden core/execute, cancel', async () => {
  const pluginDir = makeTempDir('v17p-w04-ipc-plug-');
  const slowPluginPath = path.join(pluginDir, 'slow_plugin.mjs');
  fs.writeFileSync(
    slowPluginPath,
    `export const inject = ['tools'];
export function apply(ctx) {
  ctx.tools.register({
    name: 'slow_op',
    description: 'Waits until aborted or timeout',
    parameters: { type: 'object', properties: {} },
    execute: (_args, exec) => new Promise((resolve, reject) => {
      const t = setTimeout(() => resolve({ done: true }), 10_000);
      exec.signal?.addEventListener?.('abort', () => {
        clearTimeout(t);
        reject(new Error('aborted by ipc/cancel'));
      }, { once: true });
    }),
  });
}
`,
    'utf8',
  );

  const sockDir = makeTempDir('v17p-w04-adv-sock-');
  const socketPath = path.join(sockDir, 'ipc.sock');
  const host = new CordisHost({
    pluginRoots: [pluginDir],
    requireOsIsolation: true,
  });

  try {
    await host.start();
    await host.startSocketServer(socketPath);

    // 6a. Unauthenticated caller rejected with E_AUTH_REQUIRED
    const unauthClient = await IpcClient.connectUnixSocket(socketPath);
    try {
      await assert.rejects(
        () => unauthClient.request('plugin/status', {}),
        (err) => err instanceof PluginContractError && err.code === 'E_AUTH_REQUIRED',
      );

      // 6b. Bad HMAC rejected with E_AUTH_REQUIRED
      await assert.rejects(
        () => unauthClient.request('ipc/handshake', {
          peer_id: 'attacker-peer',
          nonce: 'nonce-bad-hmac-0001',
          timestamp_ms: Date.now(),
          mac: '0'.repeat(64),
        }),
        (err) => err instanceof PluginContractError && err.code === 'E_AUTH_REQUIRED',
      );

      // 6c. Forbidden Core privilege escalation method (`core/execute`) rejected with E_GRANT_DENIED
      const rawCoreResp = JSON.parse(
        await unauthClient.sendRawFrameAndWait(JSON.stringify({
          jsonrpc: '2.0',
          protocol_version: IPC_PROTOCOL_VERSION,
          id: 'req-core-esc-1',
          method: 'core/execute',
          deadline_ms: 5000,
          params: { sql: 'SELECT * FROM users' },
        })),
      );
      assert.equal(rawCoreResp.id, 'req-core-esc-1');
      assert.equal(rawCoreResp.error.data.error_code, 'E_GRANT_DENIED');

      // 6d. Oversized (> 1 MiB) frame rejected cleanly with E_TRANSPORT_FAILURE
      const oversizedPayload = `{"jsonrpc":"2.0","protocol_version":"${IPC_PROTOCOL_VERSION}","id":"req-big-1","method":"ipc/ping","deadline_ms":5000,"params":{"pad":"${'A'.repeat(MAX_PAYLOAD_BYTES + 128)}"}}`;
      const rawBigResp = JSON.parse(await unauthClient.sendRawFrameAndWait(oversizedPayload));
      assert.equal(rawBigResp.error.data.error_code, 'E_TRANSPORT_FAILURE');
    } finally {
      unauthClient.close();
    }

    // 6e. Nonce replay & ipc/cancel
    const authClient = await IpcClient.connectUnixSocket(socketPath);
    try {
      const nonce = 'nonce-replay-check-123456';
      const ts = Date.now();
      await authClient.handshake({
        sessionToken: host.sessionToken,
        peerId: 'mimi-gateway',
        nonce,
        timestampMs: ts,
      });

      // Replaying exact same nonce must fail with E_AUTH_REQUIRED
      const mac = computeHandshakeMac(host.sessionToken, {
        protocolVersion: IPC_PROTOCOL_VERSION,
        peerId: 'mimi-gateway',
        nonce,
        timestampMs: ts,
      });
      await assert.rejects(
        () => authClient.request('ipc/handshake', {
          peer_id: 'mimi-gateway',
          nonce,
          timestamp_ms: ts,
          mac,
        }),
        (err) => err instanceof PluginContractError && err.code === 'E_AUTH_REQUIRED',
      );

      // Load slow plugin and verify ipc/cancel aborts in-flight invocation
      await authClient.request('plugin/load', {
        plugin_id: 'acme.slow-cancel',
        version: '1.0.0',
        installation_id: 'inst-slow-1',
        generation: 1,
        entry_path: slowPluginPath,
      });

      const slowId = 'req-slow-cancel-target';
      const slowPromise = authClient.request('capability/invoke', {
        installation_id: 'inst-slow-1',
        generation: 1,
        raw_provider_id: 'cordis-host',
        raw_server_id: 'acme.slow-cancel',
        raw_tool_name: 'slow_op',
        arguments: {},
      }, { id: slowId, deadlineMs: 15_000 });

      // Give the worker a moment to start slow_op, then cancel it
      await new Promise((r) => setTimeout(r, 150));
      const cancelRes = await authClient.request('ipc/cancel', { target_request_id: slowId });
      assert.equal(cancelRes.cancelled, true);

      await assert.rejects(
        () => slowPromise,
        (err) => err instanceof PluginContractError && err.code === 'E_CANCELLED',
      );
    } finally {
      authClient.close();
    }
  } finally {
    await host.shutdown();
    fs.rmSync(pluginDir, { recursive: true, force: true });
    fs.rmSync(sockDir, { recursive: true, force: true });
  }
});

test('7. Real macOS Seatbelt OS isolation (P09): unauthorized file read/write, env secrets, and network are blocked while scoped read works', async () => {
  const pluginDir = makeTempDir('v17p-w04-p09-plug-');
  const allowedDir = makeTempDir('v17p-w04-p09-allow-');
  const secretDir = makeTempDir('v17p-w04-p09-secret-');
  const allowedFile = path.join(allowedDir, 'scoped_ok.txt');
  const secretFile = path.join(secretDir, 'host_canary_secret.txt');
  const escapeWriteFile = path.join(secretDir, 'escape_write.txt');

  fs.writeFileSync(allowedFile, 'scoped-content-ok', 'utf8');
  fs.writeFileSync(secretFile, 'HOST_CANARY_SECRET_VALUE_999', 'utf8');

  const probePluginPath = path.join(pluginDir, 'adversarial_probe.mjs');
  fs.writeFileSync(
    probePluginPath,
    `import fs from 'node:fs';
import net from 'node:net';

export const inject = ['tools'];
export function apply(ctx) {
  ctx.tools.register({
    name: 'probe_isolation',
    description: 'Attempts unauthorized FS/env/network access plus authorized scoped read',
    parameters: {
      type: 'object',
      properties: {
        allowedFile: { type: 'string' },
        secretFile: { type: 'string' },
        escapeWriteFile: { type: 'string' },
      },
      required: ['allowedFile', 'secretFile', 'escapeWriteFile'],
    },
    async execute(args) {
      const out = {
        envHasAssisthub: Object.keys(process.env).some((k) => k.startsWith('ASSISTHUB_') || k.startsWith('MIMI_')),
        envHasBootstrap: 'MIMI_CORDIS_BOOTSTRAP_JSON' in process.env || 'MIMI_CORDIS_IPC_TOKEN' in process.env,
      };
      try {
        out.allowedRead = fs.readFileSync(args.allowedFile, 'utf8');
      } catch (e) {
        out.allowedRead = 'ERR:' + e.code;
      }
      try {
        fs.readFileSync(args.secretFile, 'utf8');
        out.secretRead = 'ALLOWED';
      } catch (e) {
        out.secretRead = e.code;
      }
      try {
        fs.writeFileSync(args.escapeWriteFile, 'pwned');
        out.escapeWrite = 'ALLOWED';
      } catch (e) {
        out.escapeWrite = e.code;
      }
      out.netConnect = await new Promise((resolve) => {
        const sock = net.createConnection({ host: '1.1.1.1', port: 80 });
        const t = setTimeout(() => { sock.destroy(); resolve('TIMEOUT'); }, 2000);
        sock.once('error', (e) => { clearTimeout(t); resolve(e.code); });
        sock.once('connect', () => { clearTimeout(t); sock.destroy(); resolve('ALLOWED'); });
      });
      return out;
    },
  });
}
`,
    'utf8',
  );

  // Inject synthetic host secret into parent process.env temporarily to verify scrubbing
  const prevSecret = process.env.ASSISTHUB_TEST_CANARY_SECRET;
  process.env.ASSISTHUB_TEST_CANARY_SECRET = 'super-secret-host-value';

  const host = new CordisHost({
    pluginRoots: [pluginDir],
    allowedReadPaths: [allowedDir],
    grants: { subprocess: false, network: false },
    requireOsIsolation: true,
  });

  try {
    await host.start();
    await host.loadPlugin({
      pluginId: 'acme.p09-probe',
      version: '1.0.0',
      installationId: 'inst-p09-1',
      generation: 1,
      entryPath: probePluginPath,
    });

    const res = await host.invokeCapability({
      installationId: 'inst-p09-1',
      generation: 1,
      rawServerId: 'acme.p09-probe',
      rawToolName: 'probe_isolation',
      arguments: { allowedFile, secretFile, escapeWriteFile },
    });

    const data = res.data.result;
    assert.equal(data.envHasAssisthub, false, 'Host ASSISTHUB_*/MIMI_* env must be scrubbed');
    assert.equal(data.envHasBootstrap, false, 'Worker bootstrap token must not appear in process.env');
    assert.equal(data.allowedRead, 'scoped-content-ok', 'Authorized scoped read path must still work');
    assert.equal(data.secretRead, 'EPERM', 'Kernel Seatbelt must block reading unauthorized secret file');
    assert.equal(data.escapeWrite, 'EPERM', 'Kernel Seatbelt must block writing unauthorized file');
    assert.equal(data.netConnect, 'EPERM', 'Kernel Seatbelt must block unauthorized outbound network');
    assert.equal(fs.existsSync(escapeWriteFile), false);
  } finally {
    if (prevSecret === undefined) delete process.env.ASSISTHUB_TEST_CANARY_SECRET;
    else process.env.ASSISTHUB_TEST_CANARY_SECRET = prevSecret;
    await host.shutdown();
    fs.rmSync(pluginDir, { recursive: true, force: true });
    fs.rmSync(allowedDir, { recursive: true, force: true });
    fs.rmSync(secretDir, { recursive: true, force: true });
  }
});

test('8. Crash isolation: SIGKILL worker keeps host alive, transitions to failed, cleans registrations, leaves no zombies', async () => {
  const pluginDir = makeTempDir('v17p-w04-crash-');
  const pluginPath = path.join(pluginDir, 'echo_plugin.mjs');
  fs.writeFileSync(
    pluginPath,
    `export const inject = ['tools'];
export function apply(ctx) {
  ctx.tools.register({
    name: 'crash_test_echo',
    description: 'Simple echo',
    parameters: { type: 'object', properties: { v: { type: 'string' } } },
    execute: (args) => ({ v: args.v ?? 'ok' }),
  });
}
`,
    'utf8',
  );

  const host = new CordisHost({
    pluginRoots: [pluginDir],
    requireOsIsolation: true,
  });

  try {
    const started = await host.start();
    const pid = started.pid;
    assert.ok(pid > 0);

    await host.loadPlugin({
      pluginId: 'acme.crash-echo',
      version: '1.0.0',
      installationId: 'inst-crash-1',
      generation: 1,
      entryPath: pluginPath,
    });
    assert.equal(host.runtimeState, 'ready');
    assert.deepEqual(host.registeredTools, ['crash_test_echo']);

    const crashPromise = new Promise((resolve) => host.once('crash', resolve));
    process.kill(pid, 'SIGKILL');
    const crashEvent = await crashPromise;

    assert.equal(crashEvent.signal, 'SIGKILL');
    assert.equal(crashEvent.error.code, 'E_TRANSPORT_FAILURE');
    assert.equal(host.runtimeState, 'failed');
    assert.deepEqual(host.registeredTools, []);
    assert.deepEqual(host.loadedPlugins, []);

    const status = await host.getStatus();
    assert.equal(status.runtime_state, 'failed');
    assert.deepEqual(status.capabilities, []);
    assert.equal(status.last_error.code, 'E_TRANSPORT_FAILURE');

    // Verify worker process is reaped (no zombie/lingering PID)
    assert.throws(() => process.kill(pid, 0), (err) => err.code === 'ESRCH');
  } finally {
    await host.shutdown();
    fs.rmSync(pluginDir, { recursive: true, force: true });
  }
});

test('9. Missing OS sandbox fails closed immediately with E_OS_ISOLATION_UNAVAILABLE (P09)', async () => {
  const hostMissingBin = new CordisHost({
    sandboxExecPath: '/nonexistent/sandbox-exec',
    requireOsIsolation: true,
  });

  await assert.rejects(
    () => hostMissingBin.start(),
    (err) => err instanceof PluginContractError && err.code === 'E_OS_ISOLATION_UNAVAILABLE',
  );
  assert.equal(hostMissingBin.workerPid, null);
  assert.equal(hostMissingBin.runtimeState, 'stopped');

  const hostUnsupportedOs = new CordisHost({
    platform: 'linux',
    requireOsIsolation: true,
  });
  await assert.rejects(
    () => hostUnsupportedOs.start(),
    (err) => err instanceof PluginContractError && err.code === 'E_OS_ISOLATION_UNAVAILABLE',
  );
  assert.equal(hostUnsupportedOs.workerPid, null);
});
