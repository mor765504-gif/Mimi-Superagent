// V17P-W04 Isolated Cordis Worker Process
// Runs inside the OS-level sandbox (macOS Seatbelt / injected sandboxRunner).
// Receives bootstrap config + session token over fd 3 (never in process.env/argv),
// redirects console output away from stdout IPC framing, and exposes minimal Cordis services.

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { Context, FiberState } from '../vendor/dsh-cordis/index.mjs';
import {
  CONTRACT_VERSION,
  PluginContractError,
  requireInt,
  requireNonblankStr,
  requireObject,
  sanitizeErrorMessage,
  validatePluginId,
  validatePluginInvocationResult,
  validateSemver,
} from '../contracts/index.mjs';
import { IpcServerSession } from './ipc_server.mjs';
import { isPathWithinAllowedRoots } from './sandbox.mjs';
import {
  McpManagerService,
  MimiTimerService,
  SubprocessService,
  SystemPromptService,
  ToolsService,
  checkPluginInjectServices,
  installRedactedLogger,
} from './services.mjs';

// Reserve raw stdout exclusively for authenticated v17p-ipc/1 JSON-RPC frames.
// Redirect console.log/info/debug to stderr so third-party plugin output cannot corrupt IPC.
const ipcStdoutWrite = process.stdout.write.bind(process.stdout);
const writeStderr = (line) => {
  try {
    process.stderr.write(`${sanitizeErrorMessage(String(line), { maxLen: 2048 })}\n`);
  } catch {
    // Ignore stderr errors
  }
};
console.log = (...args) => writeStderr(args.map(String).join(' '));
console.info = (...args) => writeStderr(args.map(String).join(' '));
console.debug = (...args) => writeStderr(args.map(String).join(' '));
console.warn = (...args) => writeStderr(args.map(String).join(' '));
console.error = (...args) => writeStderr(args.map(String).join(' '));

function readBootstrapConfig() {
  let raw = '';
  try {
    raw = fs.readFileSync(3, 'utf8');
  } catch {
    if (process.env.MIMI_CORDIS_BOOTSTRAP_JSON) {
      raw = process.env.MIMI_CORDIS_BOOTSTRAP_JSON;
      delete process.env.MIMI_CORDIS_BOOTSTRAP_JSON;
    } else {
      throw new PluginContractError('E_AUTH_REQUIRED', 'Worker bootstrap config missing on fd 3');
    }
  }
  // Ensure no bootstrap secrets linger in process.env
  delete process.env.MIMI_CORDIS_BOOTSTRAP_JSON;
  delete process.env.MIMI_CORDIS_IPC_TOKEN;

  const parsed = JSON.parse(raw);
  if (!parsed || typeof parsed !== 'object') {
    throw new PluginContractError('E_BAD_MANIFEST', 'Malformed worker bootstrap JSON');
  }
  return parsed;
}

function resolvePluginEntry(mod) {
  if (!mod || (typeof mod !== 'object' && typeof mod !== 'function')) {
    throw new PluginContractError('E_BAD_MANIFEST', 'Plugin module did not export a valid Cordis plugin');
  }
  if (typeof mod.apply === 'function') {
    return mod;
  }
  if (mod.default && (typeof mod.default === 'function' || typeof mod.default.apply === 'function')) {
    return mod.default;
  }
  throw new PluginContractError('E_BAD_MANIFEST', 'Plugin module must export apply(ctx, config) or default Cordis plugin');
}

async function main() {
  const bootstrap = readBootstrapConfig();
  const sessionToken = requireNonblankStr(bootstrap.sessionToken, '$.sessionToken', { code: 'E_AUTH_REQUIRED', maxLen: 256 });
  const pluginRoots = Array.isArray(bootstrap.pluginRoots) ? bootstrap.pluginRoots : [];
  const grants = bootstrap.grants && typeof bootstrap.grants === 'object' ? bootstrap.grants : {};
  const subprocessGranted = grants.subprocess === true;
  const allowedCwds = Array.isArray(grants.allowedCwds) ? grants.allowedCwds : [];
  const startedAt = Date.now();

  const ctx = new Context();
  const redactedLogs = installRedactedLogger(ctx, {
    onLog: (rec) => writeStderr(`[cordis:${rec.level}:${rec.name}] ${rec.message}`),
  });

  const timerFiber = ctx.plugin(MimiTimerService);
  const toolsFiber = ctx.plugin(ToolsService);
  const mcpFiber = ctx.plugin(McpManagerService);
  const promptFiber = ctx.plugin(SystemPromptService);
  const serviceFibers = [timerFiber.await(), toolsFiber.await(), mcpFiber.await(), promptFiber.await()];

  if (subprocessGranted) {
    const subFiber = ctx.plugin(SubprocessService, {
      allowedCwds,
      maxOutputBytes: grants.maxOutputBytes ?? 512 * 1024,
      maxTimeoutMs: grants.maxTimeoutMs ?? 300_000,
      nodeBinDir: path.dirname(process.execPath),
      tmpDir: grants.tmpDir ?? null,
    });
    serviceFibers.push(subFiber.await());
  }

  await Promise.all(serviceFibers);

  const toolsService = ctx.get('tools');
  const mcpService = ctx.get('mcpManager');
  const promptService = ctx.get('systemPrompt');

  const loadedPlugins = new Map();
  let importNonce = 0;

  async function unloadPluginRecord(pluginId) {
    const rec = loadedPlugins.get(pluginId);
    if (!rec) return false;
    loadedPlugins.delete(pluginId);
    try {
      await rec.fiber.dispose();
    } catch {
      // Ensure cleanup completes even if plugin cleanup throws
    }
    return true;
  }

  const handlers = {
    'plugin/load': async (params) => {
      const obj = requireObject(params, '$.params', 'E_BAD_MANIFEST');
      const pluginId = validatePluginId(obj.plugin_id, '$.params.plugin_id');
      const version = validateSemver(obj.version ?? '0.0.0', '$.params.version');
      const installationId = requireNonblankStr(obj.installation_id ?? `inst-${pluginId}`, '$.params.installation_id', { maxLen: 128 });
      const generation = requireInt(obj.generation ?? 1, '$.params.generation', { minValue: 1 });
      const entryPath = requireNonblankStr(obj.entry_path, '$.params.entry_path', { maxLen: 1024 });
      const config = obj.config !== undefined && obj.config !== null
        ? requireObject(obj.config, '$.params.config', 'E_BAD_MANIFEST')
        : {};
      const reload = obj.reload === true;

      if (!isPathWithinAllowedRoots(entryPath, pluginRoots)) {
        throw new PluginContractError(
          'E_GRANT_DENIED',
          'Plugin entry_path is outside approved pluginRoots boundary',
          { path: '$.params.entry_path' },
        );
      }

      let realEntry;
      try {
        realEntry = fs.realpathSync(path.resolve(entryPath));
      } catch {
        throw new PluginContractError('E_NOT_INSTALLED', 'Plugin entrypoint file does not exist', { path: '$.params.entry_path' });
      }
      if (!isPathWithinAllowedRoots(realEntry, pluginRoots)) {
        throw new PluginContractError('E_GRANT_DENIED', 'Resolved plugin entrypoint escapes approved pluginRoots', { path: '$.params.entry_path' });
      }

      if (loadedPlugins.has(pluginId)) {
        if (!reload) {
          throw new PluginContractError('E_BAD_MANIFEST', `Plugin ${JSON.stringify(pluginId)} is already loaded; set reload=true or unload first`);
        }
        await unloadPluginRecord(pluginId);
      }

      importNonce += 1;
      const moduleUrl = `${pathToFileURL(realEntry).href}?gen=${generation}&n=${importNonce}`;
      let mod;
      try {
        mod = await import(moduleUrl);
      } catch (err) {
        if (err instanceof PluginContractError) throw err;
        throw new PluginContractError('E_BAD_MANIFEST', `Failed to import plugin module: ${sanitizeErrorMessage(err?.message || String(err))}`);
      }

      const pluginEntry = resolvePluginEntry(mod);

      // Fail closed for unsupported DSH host services (agent, llm, sessions, storage, etc.)
      checkPluginInjectServices(pluginEntry, { subprocessGranted });

      const toolsBefore = new Set(toolsService.list().map((t) => t.raw_name));
      const fiber = ctx.plugin(pluginEntry, config);
      try {
        await fiber.await();
      } catch (err) {
        try {
          await fiber.dispose();
        } catch {
          // Ignore secondary dispose error
        }
        if (err instanceof PluginContractError) throw err;
        throw new PluginContractError('E_HEALTH_FAILED', `Plugin startup failed: ${sanitizeErrorMessage(err?.message || String(err))}`);
      }

      const toolsAfter = toolsService.list();
      const ownedTools = toolsAfter.filter((t) => !toolsBefore.has(t.raw_name)).map((t) => t.raw_name);

      const record = {
        pluginId,
        version,
        installationId,
        generation,
        entryPath: realEntry,
        fiber,
        ownedTools,
        loadedAt: new Date().toISOString(),
        runtimeState: 'ready',
      };
      loadedPlugins.set(pluginId, record);

      return {
        plugin_id: pluginId,
        version,
        installation_id: installationId,
        generation,
        runtime_state: 'ready',
        compatibility_class: 'tested_native_cordis',
        subprocess_granted: subprocessGranted,
        capabilities: toolsAfter,
        owned_tools: ownedTools,
        mcp_servers: mcpService.list(),
        system_prompt_sections: promptService.collect(),
      };
    },

    'plugin/unload': async (params) => {
      const obj = requireObject(params, '$.params', 'E_BAD_MANIFEST');
      const pluginId = validatePluginId(obj.plugin_id, '$.params.plugin_id');
      const existed = await unloadPluginRecord(pluginId);
      if (!existed) {
        throw new PluginContractError('E_NOT_INSTALLED', `Plugin ${JSON.stringify(pluginId)} is not loaded`);
      }
      return {
        plugin_id: pluginId,
        unloaded: true,
        runtime_state: 'stopped',
        remaining_capabilities: toolsService.list().map((t) => t.raw_name),
        remaining_mcp_servers: mcpService.list().map((m) => m.name),
        remaining_prompt_sections: promptService.collect().map((s) => s.name),
      };
    },

    'plugin/health': async (params) => {
      const obj = requireObject(params ?? {}, '$.params', 'E_BAD_MANIFEST');
      const targetId = obj.plugin_id ? validatePluginId(obj.plugin_id, '$.params.plugin_id') : null;
      const nowIso = new Date().toISOString();
      const allCaps = toolsService.list().map((t) => t.raw_name);

      if (targetId) {
        const rec = loadedPlugins.get(targetId);
        if (!rec) {
          return {
            healthy: false,
            plugin_id: targetId,
            runtime_state: 'stopped',
            probe_observed_at: nowIso,
            callable_capabilities: [],
          };
        }
        const active = rec.fiber.state === FiberState.ACTIVE;
        const ownedCallable = rec.ownedTools.filter((name) => toolsService.has(name));
        return {
          healthy: Boolean(active),
          plugin_id: targetId,
          version: rec.version,
          generation: rec.generation,
          runtime_state: active ? 'ready' : 'degraded',
          probe_observed_at: nowIso,
          callable_capabilities: ownedCallable,
          subprocess_available: ctx.get('subprocess') !== undefined,
        };
      }

      return {
        healthy: true,
        runtime_state: loadedPlugins.size > 0 ? 'ready' : 'stopped',
        probe_observed_at: nowIso,
        loaded_plugins: [...loadedPlugins.keys()],
        callable_capabilities: allCaps,
        subprocess_available: ctx.get('subprocess') !== undefined,
      };
    },

    'plugin/status': async () => {
      const plugins = [...loadedPlugins.values()].map((rec) => ({
        plugin_id: rec.pluginId,
        version: rec.version,
        installation_id: rec.installationId,
        generation: rec.generation,
        runtime_state: rec.runtimeState,
        loaded_at: rec.loadedAt,
        owned_tools: rec.ownedTools.filter((name) => toolsService.has(name)),
      }));
      return {
        runtime_state: plugins.length > 0 ? 'ready' : 'stopped',
        pid: process.pid,
        uptime_ms: Date.now() - startedAt,
        subprocess_granted: subprocessGranted,
        subprocess_available: ctx.get('subprocess') !== undefined,
        plugins,
        capabilities: toolsService.list(),
        mcp_servers: mcpService.list(),
        system_prompt_sections: promptService.collect(),
        recent_logs: redactedLogs.getEntries().slice(-50),
      };
    },

    'capability/list': async () => ({
      capabilities: toolsService.list(),
      mcp_servers: mcpService.list(),
    }),

    'capability/invoke': async (params, meta) => {
      const {
        installation_id: installationId,
        generation,
        raw_provider_id: rawProviderId,
        raw_server_id: rawServerId,
        raw_tool_name: rawToolName,
        arguments: toolArgs,
      } = params;

      // Match owning loaded plugin for generation fencing and canonical result provenance
      let owner = null;
      for (const rec of loadedPlugins.values()) {
        if (rec.ownedTools.includes(rawToolName) || rec.installationId === installationId) {
          owner = rec;
          break;
        }
      }
      if (!owner) {
        throw new PluginContractError('E_NOT_INSTALLED', `No loaded plugin owns tool ${JSON.stringify(rawToolName)}`);
      }
      if (owner.installationId !== installationId) {
        throw new PluginContractError('E_GRANT_DENIED', 'installation_id does not match loaded plugin installation');
      }
      if (owner.generation !== generation) {
        throw new PluginContractError(
          'E_STALE_GENERATION',
          `Stale plugin generation ${generation} (active generation is ${owner.generation})`,
        );
      }

      const invoked = await toolsService.invoke(rawToolName, toolArgs, {
        deadlineMs: meta.deadlineMs,
        signal: meta.signal,
        requestId: meta.requestId,
        sessionId: meta.peerId,
      });

      return validatePluginInvocationResult({
        schema_version: CONTRACT_VERSION,
        capability_protocol: 'capability/v1',
        plugin_id: owner.pluginId,
        version: owner.version,
        installation_id: owner.installationId,
        generation: owner.generation,
        raw_provider_id: rawProviderId,
        raw_server_id: rawServerId,
        raw_tool_name: rawToolName,
        status: 'ok',
        transport_ok: true,
        data: {
          result: invoked.value,
          ...(invoked.rendered !== null ? { rendered: invoked.rendered } : {}),
          duration_ms: invoked.durationMs,
        },
        evidence_refs: [],
        gaps: [],
        usage_refs: [],
        job_ref: null,
      });
    },
  };

  const session = new IpcServerSession({
    input: process.stdin,
    output: null,
    writeFrame: (buf) => ipcStdoutWrite(buf),
    sessionToken,
    handlers,
    onClose: async () => {
      try {
        await ctx.fiber.dispose();
      } catch {
        // Ignore shutdown errors
      }
      process.exit(0);
    },
  });

  const gracefulShutdown = async () => {
    session.close();
    try {
      await ctx.fiber.dispose();
    } catch {
      // Ignore
    }
    process.exit(0);
  };

  process.on('SIGTERM', () => { void gracefulShutdown(); });
  process.on('SIGINT', () => { void gracefulShutdown(); });
  process.on('uncaughtException', (err) => {
    writeStderr(`worker uncaughtException: ${sanitizeErrorMessage(err?.message || String(err))}`);
    process.exit(1);
  });
  process.on('unhandledRejection', (reason) => {
    writeStderr(`worker unhandledRejection: ${sanitizeErrorMessage(reason instanceof Error ? reason.message : String(reason))}`);
  });
}

main().catch((err) => {
  writeStderr(`worker fatal startup error: ${sanitizeErrorMessage(err?.message || String(err))}`);
  process.exit(1);
});
