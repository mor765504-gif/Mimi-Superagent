// V17P-W04 Isolated Node + Cordis Compatibility Host Supervisor
// Enforces P09 OS Isolation Fail-Closed Mandate, spawns isolated worker.mjs,
// authenticates via v17p-ipc/1 HMAC handshake, isolates crashes cleanly without
// killing Mimi or leaving zombie processes, and supports optional 0600 UDS exposure.

import { spawn as childSpawn } from 'node:child_process';
import crypto from 'node:crypto';
import { EventEmitter } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  PluginContractError,
  makeErrorEnvelope,
  sanitizeErrorMessage,
  validateRuntimeTransition,
} from '../contracts/index.mjs';
import { IpcClient, createUnixSocketIpcServer } from './ipc_server.mjs';
import {
  DEFAULT_SANDBOX_EXEC_PATH,
  buildMacosSeatbeltProfile,
  scrubEnvironment,
  verifyOsIsolation,
} from './sandbox.mjs';

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const WORKER_ENTRY_PATH = path.join(THIS_DIR, 'worker.mjs');
const VENDOR_DIR = path.resolve(THIS_DIR, '../vendor/dsh-cordis');
const CONTRACTS_DIR = path.resolve(THIS_DIR, '../contracts');

export class CordisHost extends EventEmitter {
  constructor(options = {}) {
    super();
    this._requireOsIsolation = options.requireOsIsolation !== false;
    this._platform = options.platform ?? process.platform;
    this._sandboxExecPath = options.sandboxExecPath ?? DEFAULT_SANDBOX_EXEC_PATH;
    this._sandboxRunner = options.sandboxRunner ?? null;
    this._nodeExecPath = options.nodeExecPath ?? process.execPath;

    this._pluginRoots = Array.isArray(options.pluginRoots) ? [...options.pluginRoots] : [];
    this._allowedReadPaths = Array.isArray(options.allowedReadPaths) ? [...options.allowedReadPaths] : [];
    this._allowedWritePaths = Array.isArray(options.allowedWritePaths) ? [...options.allowedWritePaths] : [];
    this._grants = {
      subprocess: options.grants?.subprocess === true,
      allowedCwds: Array.isArray(options.grants?.allowedCwds) ? [...options.grants.allowedCwds] : [],
      network: options.grants?.network === true,
      maxOutputBytes: options.grants?.maxOutputBytes ?? 512 * 1024,
      maxTimeoutMs: options.grants?.maxTimeoutMs ?? 300_000,
      tmpDir: options.grants?.tmpDir ?? null,
    };

    this._sessionToken = options.sessionToken ?? crypto.randomBytes(32).toString('hex');
    this._peerId = options.peerId ?? 'mimi-cordis-supervisor';
    this._heartbeatIntervalMs = options.heartbeatIntervalMs ?? 0;

    this._runtimeState = 'stopped';
    this._isolationInfo = null;
    this._seatbeltProfile = null;
    this._child = null;
    this._client = null;
    this._socketServer = null;
    this._heartbeatTimer = null;
    this._lastError = null;
    this._stderrBuffer = [];

    // Supervisor-side authoritative cache of loaded plugins and tools (cleared on unload/crash)
    this._loadedPlugins = new Map();
    this._registeredTools = new Map();
  }

  get runtimeState() {
    return this._runtimeState;
  }

  get workerPid() {
    return this._child?.pid ?? null;
  }

  get sessionToken() {
    return this._sessionToken;
  }

  get isolationInfo() {
    return this._isolationInfo;
  }

  get seatbeltProfile() {
    return this._seatbeltProfile;
  }

  get lastError() {
    return this._lastError;
  }

  get registeredTools() {
    return [...this._registeredTools.keys()];
  }

  get loadedPlugins() {
    return [...this._loadedPlugins.values()];
  }

  _transition(nextState) {
    if (this._runtimeState === nextState) return;
    validateRuntimeTransition(this._runtimeState, nextState);
    this._runtimeState = nextState;
  }

  _clearCachedRegistrations() {
    this._loadedPlugins.clear();
    this._registeredTools.clear();
  }

  async start({ handshakeTimeoutMs = 10_000 } = {}) {
    if (this._child && !this._child.killed && this._child.exitCode === null) {
      return {
        pid: this._child.pid,
        runtime_state: this._runtimeState,
        isolation: this._isolationInfo,
      };
    }

    // P09 Fail-Closed OS Isolation Gate: refuse to launch untrusted worker without verified OS isolation.
    if (this._requireOsIsolation) {
      this._isolationInfo = verifyOsIsolation({
        platform: this._platform,
        sandboxExecPath: this._sandboxExecPath,
        sandboxRunner: this._sandboxRunner,
      });
    } else {
      this._isolationInfo = Object.freeze({
        mode: 'unisolated_explicit_override',
        platform: this._platform,
        verified: false,
      });
    }

    this._lastError = null;
    this._stderrBuffer = [];
    this._transition('starting');

    const safeEnv = scrubEnvironment({}, {
      nodeBinDir: path.dirname(this._nodeExecPath),
      tmpDir: this._grants.tmpDir,
    });

    const allReadPaths = [
      ...this._allowedReadPaths,
      ...this._grants.allowedCwds,
    ];
    const allWritePaths = [
      ...this._allowedWritePaths,
      ...(this._grants.tmpDir ? [this._grants.tmpDir] : []),
    ];

    let child;
    if (this._isolationInfo.mode === 'macos_seatbelt') {
      this._seatbeltProfile = buildMacosSeatbeltProfile({
        hostRootDir: THIS_DIR,
        vendorDir: VENDOR_DIR,
        contractsDir: CONTRACTS_DIR,
        pluginRoots: this._pluginRoots,
        allowedReadPaths: allReadPaths,
        allowedWritePaths: allWritePaths,
        allowSubprocess: this._grants.subprocess,
        allowNetwork: this._grants.network,
        nodeExecPath: this._nodeExecPath,
      });
      child = childSpawn(
        this._sandboxExecPath,
        ['-p', this._seatbeltProfile, this._nodeExecPath, WORKER_ENTRY_PATH],
        {
          env: safeEnv,
          stdio: ['pipe', 'pipe', 'pipe', 'pipe'],
          shell: false,
          windowsHide: true,
        },
      );
    } else if (this._isolationInfo.mode === 'custom_runner') {
      child = await this._sandboxRunner({
        command: this._nodeExecPath,
        args: [WORKER_ENTRY_PATH],
        env: safeEnv,
        stdio: ['pipe', 'pipe', 'pipe', 'pipe'],
        pluginRoots: this._pluginRoots,
        allowedReadPaths: allReadPaths,
        allowedWritePaths: allWritePaths,
        grants: this._grants,
      });
    } else {
      child = childSpawn(
        this._nodeExecPath,
        [WORKER_ENTRY_PATH],
        {
          env: safeEnv,
          stdio: ['pipe', 'pipe', 'pipe', 'pipe'],
          shell: false,
          windowsHide: true,
        },
      );
    }

    this._child = child;
    child.stderr?.on('data', (chunk) => {
      const line = sanitizeErrorMessage(chunk.toString('utf8'), { maxLen: 1024 });
      if (line) {
        this._stderrBuffer.push(line);
        if (this._stderrBuffer.length > 100) this._stderrBuffer.shift();
      }
    });

    // Deliver bootstrap config + sessionToken strictly via fd 3 pipe (never in env/argv)
    const bootstrapPayload = JSON.stringify({
      sessionToken: this._sessionToken,
      pluginRoots: this._pluginRoots,
      grants: this._grants,
    });
    child.stdio[3].end(bootstrapPayload);

    this._client = new IpcClient({
      input: child.stdout,
      output: child.stdin,
    });

    const onUnexpectedExit = (code, signal) => {
      if (this._heartbeatTimer) {
        clearInterval(this._heartbeatTimer);
        this._heartbeatTimer = null;
      }
      const wasStopping = this._runtimeState === 'stopping' || this._runtimeState === 'stopped';
      const crashedChild = this._child;
      this._child = null;

      if (!wasStopping) {
        const msg = signal
          ? `Isolated Cordis worker exited unexpectedly via signal ${signal}`
          : `Isolated Cordis worker exited unexpectedly with code ${code}`;
        this._lastError = makeErrorEnvelope('E_TRANSPORT_FAILURE', msg, {
          details: { exit_code: code, signal: signal ?? null },
        });
        this._clearCachedRegistrations();
        this._client?.close(new PluginContractError('E_TRANSPORT_FAILURE', msg));
        this._client = null;
        try {
          this._transition('failed');
        } catch {
          this._runtimeState = 'failed';
        }
        this.emit('crash', {
          pid: crashedChild?.pid ?? null,
          exitCode: code,
          signal,
          error: this._lastError,
        });
      }
    };

    child.once('exit', onUnexpectedExit);
    child.once('error', (err) => {
      const safe = sanitizeErrorMessage(err?.message || String(err));
      this._lastError = makeErrorEnvelope('E_TRANSPORT_FAILURE', `Worker spawn error: ${safe}`);
      this._clearCachedRegistrations();
      this._client?.close(new PluginContractError('E_TRANSPORT_FAILURE', safe));
    });

    try {
      await this._client.handshake({
        sessionToken: this._sessionToken,
        peerId: this._peerId,
        deadlineMs: handshakeTimeoutMs,
      });
    } catch (err) {
      await this.shutdown();
      throw err;
    }

    if (this._heartbeatIntervalMs > 0) {
      this._heartbeatTimer = setInterval(() => {
        if (!this._client || this._runtimeState === 'stopped' || this._runtimeState === 'stopping') return;
        this.ping({ deadlineMs: 2000 }).catch((err) => {
          this._lastError = makeErrorEnvelope('E_HEALTH_FAILED', sanitizeErrorMessage(err?.message || 'Heartbeat failed'));
          if (this._runtimeState === 'ready') {
            this._transition('degraded');
          }
        });
      }, this._heartbeatIntervalMs);
      this._heartbeatTimer.unref?.();
    }

    return {
      pid: child.pid,
      runtime_state: this._runtimeState,
      isolation: this._isolationInfo,
    };
  }

  _requireActiveClient() {
    if (!this._client || !this._child || this._runtimeState === 'failed' || this._runtimeState === 'stopped') {
      throw new PluginContractError(
        'E_TRANSPORT_FAILURE',
        this._lastError?.message || 'Isolated Cordis worker is not running',
      );
    }
    return this._client;
  }

  async ping({ deadlineMs = 3000 } = {}) {
    const client = this._requireActiveClient();
    return client.request('ipc/ping', { sent_at_ms: Date.now() }, { deadlineMs });
  }

  async cancel(targetRequestId, { deadlineMs = 3000 } = {}) {
    const client = this._requireActiveClient();
    return client.request('ipc/cancel', { target_request_id: targetRequestId }, { deadlineMs });
  }

  async loadPlugin({
    pluginId,
    version = '0.0.0',
    installationId = null,
    generation = 1,
    entryPath,
    config = {},
    reload = false,
    deadlineMs = 15_000,
  }) {
    const client = this._requireActiveClient();
    const res = await client.request(
      'plugin/load',
      {
        plugin_id: pluginId,
        version,
        installation_id: installationId ?? `inst-${pluginId}`,
        generation,
        entry_path: entryPath,
        config,
        reload,
      },
      { deadlineMs },
    );

    this._loadedPlugins.set(res.plugin_id, {
      plugin_id: res.plugin_id,
      version: res.version,
      installation_id: res.installation_id,
      generation: res.generation,
      owned_tools: res.owned_tools ?? [],
    });
    this._registeredTools.clear();
    for (const cap of res.capabilities ?? []) {
      this._registeredTools.set(cap.raw_name, cap);
    }
    if (this._runtimeState === 'starting' || this._runtimeState === 'degraded') {
      this._transition('ready');
    }
    return res;
  }

  async unloadPlugin({ pluginId, deadlineMs = 10_000 }) {
    const client = this._requireActiveClient();
    const res = await client.request('plugin/unload', { plugin_id: pluginId }, { deadlineMs });
    this._loadedPlugins.delete(pluginId);
    const remaining = new Set(res.remaining_capabilities ?? []);
    for (const toolName of [...this._registeredTools.keys()]) {
      if (!remaining.has(toolName)) this._registeredTools.delete(toolName);
    }
    return res;
  }

  async reloadPlugin({
    pluginId,
    version = '0.0.0',
    installationId = null,
    generation = 2,
    entryPath,
    config = {},
    deadlineMs = 15_000,
  }) {
    return this.loadPlugin({
      pluginId,
      version,
      installationId,
      generation,
      entryPath,
      config,
      reload: true,
      deadlineMs,
    });
  }

  async probePlugin({ pluginId = null, deadlineMs = 5000 } = {}) {
    if (!this._client || !this._child) {
      return {
        healthy: false,
        plugin_id: pluginId,
        runtime_state: this._runtimeState,
        probe_observed_at: new Date().toISOString(),
        callable_capabilities: [],
        error: this._lastError,
      };
    }
    const params = pluginId ? { plugin_id: pluginId } : {};
    return this._client.request('plugin/health', params, { deadlineMs });
  }

  async listCapabilities({ deadlineMs = 5000 } = {}) {
    if (!this._client || !this._child) {
      return { capabilities: [], mcp_servers: [] };
    }
    return this._client.request('capability/list', {}, { deadlineMs });
  }

  async invokeCapability({
    installationId,
    generation,
    rawProviderId = 'cordis-host',
    rawServerId,
    rawToolName,
    arguments: toolArgs = {},
    deadlineMs = 30_000,
  }) {
    const client = this._requireActiveClient();
    return client.request(
      'capability/invoke',
      {
        installation_id: installationId,
        generation,
        raw_provider_id: rawProviderId,
        raw_server_id: rawServerId,
        raw_tool_name: rawToolName,
        arguments: toolArgs,
      },
      { deadlineMs },
    );
  }

  async getStatus({ deadlineMs = 5000 } = {}) {
    if (!this._client || !this._child) {
      return {
        runtime_state: this._runtimeState,
        pid: null,
        isolation: this._isolationInfo,
        plugins: [],
        capabilities: [],
        last_error: this._lastError,
        stderr_tail: this._stderrBuffer.slice(-20),
      };
    }
    try {
      const workerStatus = await this._client.request('plugin/status', {}, { deadlineMs });
      return {
        ...workerStatus,
        supervisor_state: this._runtimeState,
        isolation: this._isolationInfo,
        last_error: this._lastError,
      };
    } catch (err) {
      return {
        runtime_state: this._runtimeState,
        pid: this._child?.pid ?? null,
        isolation: this._isolationInfo,
        plugins: [],
        capabilities: [],
        last_error: this._lastError ?? makeErrorEnvelope('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))),
        stderr_tail: this._stderrBuffer.slice(-20),
      };
    }
  }

  async startSocketServer(socketPath) {
    if (this._socketServer) {
      throw new PluginContractError('E_BAD_MANIFEST', 'IPC Unix socket server is already running');
    }
    const forward = (method) => async (params, meta) => {
      if (method === 'plugin/status' && (!this._client || !this._child)) {
        return this.getStatus({ deadlineMs: meta.deadlineMs });
      }
      const client = this._requireActiveClient();
      const res = await client.request(method, params, { deadlineMs: meta.deadlineMs });
      if (method === 'plugin/load' && res?.plugin_id) {
        this._loadedPlugins.set(res.plugin_id, {
          plugin_id: res.plugin_id,
          version: res.version,
          installation_id: res.installation_id,
          generation: res.generation,
          owned_tools: res.owned_tools ?? [],
        });
        this._registeredTools.clear();
        for (const cap of res.capabilities ?? []) {
          this._registeredTools.set(cap.raw_name, cap);
        }
        if (this._runtimeState === 'starting' || this._runtimeState === 'degraded') {
          this._transition('ready');
        }
      } else if (method === 'plugin/unload' && res?.plugin_id) {
        this._loadedPlugins.delete(res.plugin_id);
        const remaining = new Set(res.remaining_capabilities ?? []);
        for (const toolName of [...this._registeredTools.keys()]) {
          if (!remaining.has(toolName)) this._registeredTools.delete(toolName);
        }
      }
      return res;
    };

    this._socketServer = await createUnixSocketIpcServer({
      socketPath,
      sessionToken: this._sessionToken,
      handlers: {
        'plugin/load': forward('plugin/load'),
        'plugin/unload': forward('plugin/unload'),
        'plugin/health': forward('plugin/health'),
        'plugin/status': forward('plugin/status'),
        'capability/list': forward('capability/list'),
        'capability/invoke': forward('capability/invoke'),
      },
    });
    return this._socketServer;
  }

  async stopSocketServer() {
    if (!this._socketServer) return;
    const srv = this._socketServer;
    this._socketServer = null;
    await srv.close();
  }

  async shutdown({ graceMs = 2000 } = {}) {
    if (this._heartbeatTimer) {
      clearInterval(this._heartbeatTimer);
      this._heartbeatTimer = null;
    }

    await this.stopSocketServer();

    if (this._runtimeState !== 'stopped' && this._runtimeState !== 'stopping') {
      try {
        this._transition('stopping');
      } catch {
        this._runtimeState = 'stopping';
      }
    }

    const child = this._child;
    this._child = null;
    this._clearCachedRegistrations();

    if (this._client) {
      this._client.close(new PluginContractError('E_CANCELLED', 'Cordis host shutting down'));
      this._client = null;
    }

    if (child && child.exitCode === null && child.signalCode === null) {
      await new Promise((resolve) => {
        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          clearTimeout(killTimer);
          resolve();
        };
        child.once('exit', finish);
        child.once('close', finish);
        try {
          child.stdin?.end();
          child.kill('SIGTERM');
        } catch {
          finish();
          return;
        }
        const killTimer = setTimeout(() => {
          try {
            child.kill('SIGKILL');
          } catch {
            // Ignore
          }
          setTimeout(finish, 300).unref?.();
        }, graceMs);
        killTimer.unref?.();
      });
    }

    try {
      this._transition('stopped');
    } catch {
      this._runtimeState = 'stopped';
    }
  }
}
