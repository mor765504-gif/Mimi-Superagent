// V17P-W04 Minimal Mimi-Owned Cordis `ctx` Service Adapters
// Implements W01 Section 4 minimal service surface with strict fail-closed rejection
// for unsupported DSH host services (agent, llm, sessions, storage, settings, etc.).

import { spawn as childSpawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import {
  Logger,
  Service,
  TimerService,
} from '../vendor/dsh-cordis/index.mjs';
import {
  PluginContractError,
  assertNoModelAuthorityClaims,
  checkJsonValue,
  containsSecretLiteral,
  hasPathTraversal,
  redactSecrets,
  requireCond,
  requireNonblankStr,
  requireObject,
  sanitizeErrorMessage,
} from '../contracts/index.mjs';
import { isPathWithinAllowedRoots, scrubEnvironment } from './sandbox.mjs';

export const RESERVED_TOOL_NAMES = new Set([
  'run_code',
  'bash',
  'shell',
  'exec',
  'core_execute',
  'host_exec',
]);

export const UNSUPPORTED_HOST_SERVICES = Object.freeze([
  'agent',
  'agents',
  'llm',
  'sessions',
  'sessionQuery',
  'storage',
  'settings',
  'configEditor',
  'hmr',
  'connection',
  'webserver',
  'typert',
  'credentials',
  'ui',
]);

export const SUPPORTED_HOST_SERVICES = Object.freeze([
  'tools',
  'subprocess',
  'mcpManager',
  'systemPrompt',
  'timer',
  'logger',
  'events',
  'reflect',
  'registry',
]);

const UNSUPPORTED_SET = new Set(UNSUPPORTED_HOST_SERVICES);
const SUPPORTED_SET = new Set(SUPPORTED_HOST_SERVICES);

const TOOL_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const MCP_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const JSON_SCHEMA_TYPES = new Set(['object', 'array', 'string', 'number', 'integer', 'boolean', 'null']);

export function extractInjectServiceNames(pluginModule) {
  if (!pluginModule || (typeof pluginModule !== 'object' && typeof pluginModule !== 'function')) {
    return [];
  }
  const raw = pluginModule.inject ?? pluginModule.default?.inject ?? null;
  if (!raw) return [];
  if (Array.isArray(raw)) {
    return raw.map((name) => String(name));
  }
  if (typeof raw === 'object') {
    const names = [];
    for (const [k, v] of Object.entries(raw)) {
      if (v && typeof v === 'object' && v.required === false) continue;
      names.push(k);
    }
    return names;
  }
  return [];
}

export function checkPluginInjectServices(pluginModule, { subprocessGranted = false } = {}) {
  const requested = extractInjectServiceNames(pluginModule);
  for (const serviceName of requested) {
    if (UNSUPPORTED_SET.has(serviceName) || !SUPPORTED_SET.has(serviceName)) {
      throw new PluginContractError(
        'E_UNSUPPORTED',
        `Plugin requires unsupported host service ${JSON.stringify(serviceName)} (unsupported_host_service)`,
        {
          path: '$.inject',
          details: {
            classification: 'unsupported_host_service',
            service: serviceName,
          },
        },
      );
    }
    if (serviceName === 'subprocess' && !subprocessGranted) {
      throw new PluginContractError(
        'E_GRANT_DENIED',
        'Plugin requires ctx.subprocess but subprocess grant was not approved',
        {
          path: '$.inject',
          details: { service: 'subprocess' },
        },
      );
    }
  }
  return requested;
}

function validateToolSchemaDefinition(schema, fieldPath) {
  const obj = requireObject(schema, fieldPath, 'E_BAD_MANIFEST');
  checkJsonValue(obj, fieldPath, { code: 'E_BAD_MANIFEST' });
  if (Object.hasOwn(obj, 'type') && obj.type !== undefined) {
    if (typeof obj.type === 'string') {
      requireCond(JSON_SCHEMA_TYPES.has(obj.type), 'E_BAD_MANIFEST', `Invalid JSON Schema type ${JSON.stringify(obj.type)}`, { path: `${fieldPath}.type` });
    } else if (Array.isArray(obj.type) && obj.type.length > 0) {
      for (const item of obj.type) {
        requireCond(typeof item === 'string' && JSON_SCHEMA_TYPES.has(item), 'E_BAD_MANIFEST', 'Invalid JSON Schema union type', { path: `${fieldPath}.type` });
      }
    } else {
      throw new PluginContractError('E_BAD_MANIFEST', 'Invalid JSON Schema type', { path: `${fieldPath}.type` });
    }
  }
  if (Object.hasOwn(obj, 'properties') && obj.properties !== undefined) {
    const props = requireObject(obj.properties, `${fieldPath}.properties`, 'E_BAD_MANIFEST');
    for (const [k, v] of Object.entries(props)) {
      requireObject(v, `${fieldPath}.properties.${k}`, 'E_BAD_MANIFEST');
    }
  }
  if (Object.hasOwn(obj, 'required') && obj.required !== undefined) {
    requireCond(
      Array.isArray(obj.required) && obj.required.every((r) => typeof r === 'string' && r.trim().length > 0),
      'E_BAD_MANIFEST',
      'JSON Schema required must be an array of non-empty strings',
      { path: `${fieldPath}.required` },
    );
  }
  return obj;
}

function matchesJsonType(value, expectedType) {
  if (expectedType === 'null') return value === null;
  if (expectedType === 'array') return Array.isArray(value);
  if (expectedType === 'object') return value !== null && typeof value === 'object' && !Array.isArray(value);
  if (expectedType === 'integer') return typeof value === 'number' && Number.isInteger(value);
  if (expectedType === 'number') return typeof value === 'number' && Number.isFinite(value);
  if (expectedType === 'string') return typeof value === 'string';
  if (expectedType === 'boolean') return typeof value === 'boolean';
  return false;
}

export function validateAgainstJsonSchema(schema, value, fieldPath = '$.arguments') {
  if (!schema || typeof schema !== 'object') return;
  if (Array.isArray(schema.oneOf)) {
    let matched = 0;
    for (const branch of schema.oneOf) {
      try {
        validateAgainstJsonSchema(branch, value, fieldPath);
        matched += 1;
      } catch {
        // branch mismatch
      }
    }
    if (matched !== 1) {
      throw new PluginContractError('E_BAD_MANIFEST', 'Value did not satisfy JSON Schema oneOf constraint', { path: fieldPath });
    }
    return;
  }

  if (schema.type !== undefined) {
    const allowedTypes = Array.isArray(schema.type) ? schema.type : [schema.type];
    if (!allowedTypes.some((t) => matchesJsonType(value, t))) {
      throw new PluginContractError('E_BAD_MANIFEST', `Expected type ${allowedTypes.join('|')}`, { path: fieldPath });
    }
  }

  if (Array.isArray(schema.enum)) {
    if (!schema.enum.includes(value)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Value must be one of: ${schema.enum.join(', ')}`, { path: fieldPath });
    }
  }

  if (typeof value === 'string') {
    if (typeof schema.minLength === 'number' && value.length < schema.minLength) {
      throw new PluginContractError('E_BAD_MANIFEST', `String shorter than minLength ${schema.minLength}`, { path: fieldPath });
    }
    if (typeof schema.maxLength === 'number' && value.length > schema.maxLength) {
      throw new PluginContractError('E_BAD_MANIFEST', `String exceeds maxLength ${schema.maxLength}`, { path: fieldPath });
    }
  }

  if (typeof value === 'number') {
    if (typeof schema.minimum === 'number' && value < schema.minimum) {
      throw new PluginContractError('E_BAD_MANIFEST', `Number below minimum ${schema.minimum}`, { path: fieldPath });
    }
    if (typeof schema.maximum === 'number' && value > schema.maximum) {
      throw new PluginContractError('E_BAD_MANIFEST', `Number above maximum ${schema.maximum}`, { path: fieldPath });
    }
  }

  if (Array.isArray(value) && schema.items && typeof schema.items === 'object') {
    value.forEach((item, idx) => validateAgainstJsonSchema(schema.items, item, `${fieldPath}[${idx}]`));
  }

  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    const props = schema.properties && typeof schema.properties === 'object' ? schema.properties : {};
    if (Array.isArray(schema.required)) {
      for (const reqKey of schema.required) {
        if (!Object.hasOwn(value, reqKey) || value[reqKey] === undefined) {
          throw new PluginContractError('E_BAD_MANIFEST', `Missing required argument ${JSON.stringify(reqKey)}`, { path: `${fieldPath}.${reqKey}` });
        }
      }
    }
    for (const [k, v] of Object.entries(value)) {
      if (Object.hasOwn(props, k)) {
        validateAgainstJsonSchema(props[k], v, `${fieldPath}.${k}`);
      } else if (schema.additionalProperties === false) {
        throw new PluginContractError('E_BAD_MANIFEST', `Unexpected argument property ${JSON.stringify(k)}`, { path: `${fieldPath}.${k}` });
      }
    }
  }
}

export class ToolsService extends Service {
  constructor(ctx, options = {}) {
    super(ctx, 'tools');
    this._tools = new Map();
    this._onChange = typeof options.onChange === 'function' ? options.onChange : null;
  }

  register(definition, options = {}) {
    const def = requireObject(definition, '$.tool', 'E_BAD_MANIFEST');
    const name = requireNonblankStr(def.name, '$.tool.name', { code: 'E_BAD_MANIFEST', maxLen: 128 });
    requireCond(TOOL_NAME_RE.test(name) && !hasPathTraversal(name), 'E_BAD_MANIFEST', 'Invalid tool name format', { path: '$.tool.name' });
    if (RESERVED_TOOL_NAMES.has(name.toLowerCase())) {
      throw new PluginContractError(
        'E_GRANT_DENIED',
        `Reserved tool name ${JSON.stringify(name)} cannot be registered by a plugin`,
        { path: '$.tool.name' },
      );
    }
    if (this._tools.has(name)) {
      throw new PluginContractError(
        'E_BAD_MANIFEST',
        `Duplicate tool registration ${JSON.stringify(name)}`,
        { path: '$.tool.name' },
      );
    }
    const description = requireNonblankStr(def.description, '$.tool.description', { code: 'E_BAD_MANIFEST', maxLen: 4096 });
    const parameters = validateToolSchemaDefinition(
      def.parameters ?? { type: 'object', properties: {} },
      '$.tool.parameters',
    );
    requireCond(typeof def.execute === 'function', 'E_BAD_MANIFEST', 'Tool definition must provide an execute function', { path: '$.tool.execute' });

    let outputSchema = null;
    let renderFn = null;
    let presentationMeta = null;
    if (def.output !== undefined && def.output !== null) {
      const outObj = requireObject(def.output, '$.tool.output', 'E_BAD_MANIFEST');
      if (outObj.schema !== undefined && outObj.schema !== null) {
        outputSchema = validateToolSchemaDefinition(outObj.schema, '$.tool.output.schema');
      }
      if (outObj.render !== undefined && outObj.render !== null) {
        requireCond(typeof outObj.render === 'function', 'E_BAD_MANIFEST', 'output.render must be a function', { path: '$.tool.output.render' });
        renderFn = outObj.render;
      }
      if (outObj.presentationMeta !== undefined && outObj.presentationMeta !== null) {
        presentationMeta = outObj.presentationMeta;
      }
    }

    const timeoutMs =
      typeof def.timeoutMs === 'number' && Number.isFinite(def.timeoutMs) && def.timeoutMs > 0
        ? Math.min(Math.trunc(def.timeoutMs), 300_000)
        : null;

    const record = {
      name,
      description,
      parameters,
      outputSchema,
      render: renderFn,
      presentationMeta,
      timeoutMs,
      presentCall: typeof def.presentCall === 'function' ? def.presentCall : null,
      execute: def.execute,
      options: options && typeof options === 'object' ? { ...options } : {},
      fiberUid: this.ctx?.fiber?.uid ?? null,
    };

    // Bind registration to caller fiber so unloading the plugin automatically unregisters the tool.
    return this.ctx.effect(() => {
      this._tools.set(name, record);
      if (this._onChange) this._onChange('register', name);
      return () => {
        if (this._tools.get(name) === record) {
          this._tools.delete(name);
          if (this._onChange) this._onChange('unregister', name);
        }
      };
    }, `ctx.tools.register(${name})`);
  }

  has(name) {
    return this._tools.has(name);
  }

  get(name) {
    return this._tools.get(name);
  }

  list() {
    const out = [];
    for (const rec of this._tools.values()) {
      out.push({
        raw_name: rec.name,
        kind: 'tool',
        description: rec.description,
        input_schema: rec.parameters,
        ...(rec.outputSchema ? { output_schema: rec.outputSchema } : {}),
      });
    }
    return out;
  }

  async invoke(name, rawArgs = {}, execContext = {}) {
    const rec = this._tools.get(name);
    if (!rec) {
      throw new PluginContractError('E_NOT_INSTALLED', `Tool ${JSON.stringify(name)} is not currently registered`, { path: '$.raw_tool_name' });
    }
    const args = requireObject(rawArgs ?? {}, '$.arguments', 'E_BAD_MANIFEST');
    checkJsonValue(args, '$.arguments', { code: 'E_BAD_MANIFEST' });
    assertNoModelAuthorityClaims(args, '$.arguments');
    validateAgainstJsonSchema(rec.parameters, args, '$.arguments');

    const effectiveTimeoutMs = Math.min(
      execContext.deadlineMs ?? 30_000,
      rec.timeoutMs ?? 300_000,
    );
    const controller = new AbortController();
    let timedOut = false;
    const onParentAbort = () => controller.abort();
    if (execContext.signal) {
      if (execContext.signal.aborted) {
        throw new PluginContractError('E_CANCELLED', 'Tool invocation was cancelled before execution');
      }
      execContext.signal.addEventListener('abort', onParentAbort, { once: true });
    }
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, effectiveTimeoutMs);

    const exec = {
      agent: execContext.agent ?? { id: execContext.sessionId ?? 'mimi-session' },
      signal: controller.signal,
      requestId: execContext.requestId ?? null,
    };

    const startedAt = Date.now();
    try {
      const value = await Promise.race([
        Promise.resolve().then(() => rec.execute(args, exec)),
        new Promise((_, reject) => {
          controller.signal.addEventListener('abort', () => {
            if (timedOut) {
              reject(new PluginContractError('E_DEADLINE', `Tool ${JSON.stringify(name)} exceeded deadline (${effectiveTimeoutMs}ms)`));
            } else {
              reject(new PluginContractError('E_CANCELLED', `Tool ${JSON.stringify(name)} invocation cancelled`));
            }
          }, { once: true });
        }),
      ]);

      const durationMs = Date.now() - startedAt;
      let rendered = null;
      if (rec.render) {
        try {
          rendered = redactSecrets(rec.render(args, value));
        } catch {
          rendered = null;
        }
      }

      const safeValue = redactSecrets(value);
      try {
        this.ctx.emit('tools/result', exec, {
          tool: name,
          args: redactSecrets(args),
          result: safeValue,
          ok: true,
          durationMs,
        });
      } catch {
        // Observer exceptions must not break tool completion
      }

      return {
        value: safeValue,
        rendered,
        durationMs,
      };
    } catch (err) {
      const durationMs = Date.now() - startedAt;
      try {
        this.ctx.emit('tools/result', exec, {
          tool: name,
          args: redactSecrets(args),
          error: sanitizeErrorMessage(err?.message || String(err)),
          ok: false,
          durationMs,
        });
      } catch {
        // Ignore observer error
      }
      if (err instanceof PluginContractError) throw err;
      throw new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err)));
    } finally {
      clearTimeout(timer);
      execContext.signal?.removeEventListener?.('abort', onParentAbort);
    }
  }
}

class BoundedStreamCollector {
  constructor(maxBytes) {
    this._maxBytes = maxBytes;
    this._chunks = [];
    this._totalBytes = 0;
    this._lossy = false;
  }

  push(chunk) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk), 'utf8');
    if (this._totalBytes >= this._maxBytes) {
      this._lossy = true;
      return;
    }
    const remaining = this._maxBytes - this._totalBytes;
    if (buf.byteLength > remaining) {
      this._chunks.push(buf.subarray(0, remaining));
      this._totalBytes += remaining;
      this._lossy = true;
    } else {
      this._chunks.push(buf);
      this._totalBytes += buf.byteLength;
    }
  }

  toBuffer() {
    return this._chunks.length === 0 ? Buffer.alloc(0) : Buffer.concat(this._chunks, this._totalBytes);
  }

  readFrom(offset = 0) {
    const full = this.toBuffer();
    const start = Math.max(0, Math.min(Number(offset) || 0, full.byteLength));
    return {
      text: full.subarray(start),
      lossy: this._lossy,
      nextOffset: full.byteLength,
    };
  }
}

export class SubprocessService extends Service {
  constructor(ctx, options = {}) {
    super(ctx, 'subprocess');
    this._allowedCwds = Array.isArray(options.allowedCwds) ? [...options.allowedCwds] : [];
    this._maxOutputBytes = options.maxOutputBytes ?? 512 * 1024;
    this._maxTimeoutMs = options.maxTimeoutMs ?? 300_000;
    this._nodeBinDir = options.nodeBinDir ?? path.dirname(process.execPath);
    this._tmpDir = options.tmpDir ?? null;
  }

  spawn(opts = {}) {
    const req = requireObject(opts, '$.subprocess', 'E_BAD_MANIFEST');
    requireCond(
      Array.isArray(req.argv) && req.argv.length > 0 && req.argv.every((a) => typeof a === 'string' && a.length > 0 && !a.includes('\x00')),
      'E_BAD_MANIFEST',
      'subprocess.spawn requires a non-empty string[] argv without NUL bytes',
      { path: '$.subprocess.argv' },
    );

    const requestedCwd = typeof req.cwd === 'string' && req.cwd.trim() ? path.resolve(req.cwd) : process.cwd();
    if (!isPathWithinAllowedRoots(requestedCwd, this._allowedCwds)) {
      throw new PluginContractError(
        'E_GRANT_DENIED',
        'subprocess cwd escapes explicitly granted workspace boundary',
        { path: '$.subprocess.cwd' },
      );
    }
    let resolvedCwd;
    try {
      resolvedCwd = fs.realpathSync(requestedCwd);
    } catch {
      throw new PluginContractError('E_BAD_MANIFEST', 'subprocess cwd does not exist', { path: '$.subprocess.cwd' });
    }

    const stdoutLimit = Math.min(
      Number(req.stdio?.stdout?.maxBytes) || this._maxOutputBytes,
      this._maxOutputBytes,
    );
    const stderrLimit = Math.min(
      Number(req.stdio?.stderr?.maxBytes) || this._maxOutputBytes,
      this._maxOutputBytes,
    );
    const stdoutCollector = new BoundedStreamCollector(stdoutLimit);
    const stderrCollector = new BoundedStreamCollector(stderrLimit);

    const safeEnv = scrubEnvironment(req.env ?? {}, {
      nodeBinDir: this._nodeBinDir,
      tmpDir: this._tmpDir,
    });

    const graceMs = Math.max(100, Math.min(Number(req.graceMs) || 2000, 10_000));
    const timeoutMs =
      typeof req.timeoutMs === 'number' && Number.isFinite(req.timeoutMs) && req.timeoutMs > 0
        ? Math.min(req.timeoutMs, this._maxTimeoutMs)
        : null;

    const child = childSpawn(req.argv[0], req.argv.slice(1), {
      cwd: resolvedCwd,
      env: safeEnv,
      stdio: ['ignore', 'pipe', 'pipe'],
      shell: false,
      windowsHide: true,
    });

    let settled = false;
    let killEscalationTimer = null;
    let timeoutTimer = null;

    const killChild = (sig = 'SIGTERM') => {
      if (settled) return;
      try {
        child.kill(sig);
      } catch {
        // Process already exited
      }
      if (sig !== 'SIGKILL' && !killEscalationTimer) {
        killEscalationTimer = setTimeout(() => {
          if (!settled) {
            try {
              child.kill('SIGKILL');
            } catch {
              // Ignore
            }
          }
        }, graceMs);
        killEscalationTimer.unref?.();
      }
    };

    const onAbort = () => killChild('SIGTERM');
    if (req.signal) {
      if (req.signal.aborted) {
        killChild('SIGTERM');
      } else {
        req.signal.addEventListener('abort', onAbort, { once: true });
      }
    }

    if (timeoutMs !== null) {
      timeoutTimer = setTimeout(() => killChild('SIGTERM'), timeoutMs);
      timeoutTimer.unref?.();
    }

    child.stdout?.on('data', (chunk) => stdoutCollector.push(chunk));
    child.stderr?.on('data', (chunk) => stderrCollector.push(chunk));

    const disposeEffect = this.ctx.effect(() => () => {
      killChild('SIGKILL');
    }, 'ctx.subprocess.spawn()');

    const done = new Promise((resolve, reject) => {
      const cleanup = () => {
        settled = true;
        if (timeoutTimer) clearTimeout(timeoutTimer);
        if (killEscalationTimer) clearTimeout(killEscalationTimer);
        req.signal?.removeEventListener?.('abort', onAbort);
        disposeEffect();
      };

      child.on('error', (err) => {
        cleanup();
        reject(new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))));
      });

      child.on('close', (code, sig) => {
        cleanup();
        if (req.signal?.aborted) {
          reject(new PluginContractError('E_CANCELLED', 'Subprocess execution aborted'));
          return;
        }
        resolve({
          exitCode: code,
          signal: sig,
          stdout: stdoutCollector.toBuffer().toString('utf8'),
          stderr: stderrCollector.toBuffer().toString('utf8'),
        });
      });
    });

    return {
      pid: child.pid ?? null,
      done,
      collected: {
        stdout: stdoutCollector,
        stderr: stderrCollector,
      },
      kill: killChild,
    };
  }
}

export class McpManagerService extends Service {
  constructor(ctx, options = {}) {
    super(ctx, 'mcpManager');
    this._servers = new Map();
    this._onRegister = typeof options.onRegister === 'function' ? options.onRegister : null;
    this._onUnregister = typeof options.onUnregister === 'function' ? options.onUnregister : null;
  }

  register(name, entry) {
    const serverName = requireNonblankStr(name, '$.mcp.name', { code: 'E_BAD_MANIFEST', maxLen: 128 });
    requireCond(MCP_NAME_RE.test(serverName), 'E_BAD_MANIFEST', 'Invalid MCP server registration name', { path: '$.mcp.name' });
    if (this._servers.has(serverName)) {
      throw new PluginContractError('E_BAD_MANIFEST', `Duplicate MCP server registration ${JSON.stringify(serverName)}`, { path: '$.mcp.name' });
    }
    const obj = requireObject(entry, '$.mcp.entry', 'E_BAD_MANIFEST');
    checkJsonValue(obj, '$.mcp.entry', { code: 'E_BAD_MANIFEST' });
    requireCond(
      obj.transport === 'stdio' || obj.transport === 'streamable-http',
      'E_UNSUPPORTED',
      `Unsupported MCP transport ${JSON.stringify(obj.transport)}`,
      { path: '$.mcp.entry.transport' },
    );
    if (obj.url !== undefined && obj.url !== null) {
      const urlStr = requireNonblankStr(obj.url, '$.mcp.entry.url', { code: 'E_BAD_MANIFEST', maxLen: 2048 });
      requireCond(!containsSecretLiteral(urlStr), 'E_BAD_MANIFEST', 'MCP server URL must not contain credentials or secrets', { path: '$.mcp.entry.url' });
    }

    // Never open transports in the Cordis sidecar: forward declarative registration over IPC only.
    const sanitizedEntry = redactSecrets(obj);
    return this.ctx.effect(() => {
      this._servers.set(serverName, sanitizedEntry);
      if (this._onRegister) this._onRegister({ name: serverName, entry: sanitizedEntry });
      return () => {
        if (this._servers.has(serverName)) {
          this._servers.delete(serverName);
          if (this._onUnregister) this._onUnregister({ name: serverName });
        }
      };
    }, `ctx.mcpManager.register(${serverName})`);
  }

  list() {
    return [...this._servers.entries()].map(([name, entry]) => ({ name, entry }));
  }
}

const SECTION_ORDER_MAP = Object.freeze({
  TOOLS: 100,
  MCP_SERVERS: 200,
});

export class SystemPromptService extends Service {
  constructor(ctx, options = {}) {
    super(ctx, 'systemPrompt');
    this._sections = new Map();
    this._maxSectionChars = options.maxSectionChars ?? 8192;
    this._maxTotalChars = options.maxTotalChars ?? 32_768;
  }

  getSectionOrder(key) {
    return Object.hasOwn(SECTION_ORDER_MAP, key) ? SECTION_ORDER_MAP[key] : 500;
  }

  section({ name, order = 500, text } = {}) {
    const secName = requireNonblankStr(name, '$.systemPrompt.name', { code: 'E_BAD_MANIFEST', maxLen: 128 });
    const rawText = requireNonblankStr(text, '$.systemPrompt.text', { code: 'E_BAD_MANIFEST', maxLen: this._maxSectionChars });
    const cleanText = sanitizeErrorMessage(rawText, { maxLen: this._maxSectionChars });
    const numericOrder = typeof order === 'number' && Number.isFinite(order) ? order : 500;

    let currentTotal = 0;
    for (const [k, s] of this._sections.entries()) {
      if (k !== secName) currentTotal += s.text.length;
    }
    requireCond(
      currentTotal + cleanText.length <= this._maxTotalChars,
      'E_BAD_MANIFEST',
      `System prompt sections exceed max budget (${this._maxTotalChars} chars)`,
      { path: '$.systemPrompt.text' },
    );

    const record = { name: secName, order: numericOrder, text: cleanText };
    return this.ctx.effect(() => {
      this._sections.set(secName, record);
      return () => {
        if (this._sections.get(secName) === record) {
          this._sections.delete(secName);
        }
      };
    }, `ctx.systemPrompt.section(${secName})`);
  }

  collect() {
    return [...this._sections.values()].sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
  }
}

export class MimiTimerService extends TimerService {
  sleep(ms) {
    return this.timeout(ms);
  }
}

export function installRedactedLogger(ctx, { onLog = null, maxBuffer = 200 } = {}) {
  const entries = [];
  const exporter = {
    colors: false,
    maxLength: 2048,
    export(message) {
      const formatted = sanitizeErrorMessage(Logger.format(exporter, message), { maxLen: 2048 });
      const record = {
        ts: new Date(message.ts).toISOString(),
        level: message.type,
        name: sanitizeErrorMessage(String(message.name || 'cordis'), { maxLen: 64 }),
        message: formatted,
      };
      entries.push(record);
      if (entries.length > maxBuffer) {
        entries.splice(0, entries.length - maxBuffer);
      }
      if (typeof onLog === 'function') {
        try {
          onLog(record);
        } catch {
          // Never throw from log sink
        }
      }
    },
  };

  // Clear default unredacted buffer exporter if desired and attach redacted exporter
  ctx.logger.exporter(exporter);
  return {
    getEntries: () => entries.slice(),
  };
}
