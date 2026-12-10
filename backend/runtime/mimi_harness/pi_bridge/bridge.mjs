#!/usr/bin/env node
/**
 * Thin Mimi Native Harness -> @earendil-works/pi-ai bridge.
 *
 * Uses @earendil-works/pi-ai directly as an upstream dependency (zero forked Pi SDK source).
 * Preserves Mimi client identity ("Mimi/1.0"), Mimi-owned CredentialStore persistence,
 * and reserves `google-ai-ultra` via `@earendil-works/pi-ai/providers/google-ai-ultra`
 * ready for activation once MIMI_GOOGLE_CLIENT_ID + MIMI_GOOGLE_CLIENT_SECRET are supplied.
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import readline from 'node:readline';

import {
  PI_AI_VERSION,
  createModels,
  InMemoryCredentialStore,
  fauxProvider,
  fauxAssistantMessage,
  fauxText,
  fauxToolCall,
} from '@earendil-works/pi-ai';
import { builtinProviders } from '@earendil-works/pi-ai/providers/all';
import { googleAiUltraProvider } from '@earendil-works/pi-ai/providers/google-ai-ultra';

const GOOGLE_ULTRA_CATALOG_IDS = [
  'gemini-3.5-flash-lite',
  'gemini-4-carbon',
  'gemini-4-hydrogen',
  'gemini-4-neon',
];

export class MimiFileCredentialStore {
  constructor(filePath) {
    this.filePath = path.resolve(filePath);
    this._chains = new Map();
  }

  async _readMap() {
    try {
      const raw = await fs.readFile(this.filePath, 'utf8');
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (err) {
      if (err && err.code === 'ENOENT') return {};
      throw err;
    }
  }

  async _writeMap(data) {
    await fs.mkdir(path.dirname(this.filePath), { recursive: true, mode: 0o700 });
    const tmp = `${this.filePath}.${process.pid}.${Date.now()}.tmp`;
    await fs.writeFile(tmp, `${JSON.stringify(data, null, 2)}\n`, { encoding: 'utf8', mode: 0o600 });
    await fs.rename(tmp, this.filePath);
  }

  _enqueue(providerId, task) {
    const prev = this._chains.get(providerId) || Promise.resolve();
    const next = prev.then(task, task);
    this._chains.set(providerId, next.catch(() => undefined));
    return next;
  }

  async read(providerId) {
    const data = await this._readMap();
    return data[providerId];
  }

  async list() {
    const data = await this._readMap();
    return Object.entries(data).map(([providerId, cred]) => ({
      providerId,
      type: cred?.type || 'api_key',
    }));
  }

  async modify(providerId, fn) {
    return this._enqueue(providerId, async () => {
      const data = await this._readMap();
      const updated = await fn(data[providerId]);
      if (updated === undefined) {
        return data[providerId];
      }
      data[providerId] = updated;
      await this._writeMap(data);
      return updated;
    });
  }

  async delete(providerId) {
    return this._enqueue(providerId, async () => {
      const data = await this._readMap();
      delete data[providerId];
      await this._writeMap(data);
    });
  }
}

function buildMimiModels(req = {}) {
  const storePath = req.credential_store_path || process.env.MIMI_PI_CREDENTIAL_STORE;
  const credentials = storePath ? new MimiFileCredentialStore(storePath) : new InMemoryCredentialStore();
  const models = createModels({
    credentials,
    identity: { userAgent: { custom: req.user_agent || 'Mimi/1.0' } },
  });
  for (const prov of builtinProviders()) {
    models.setProvider(prov);
  }

  const ultraCreds = req.google_ultra_client || (
    process.env.MIMI_GOOGLE_CLIENT_ID && process.env.MIMI_GOOGLE_CLIENT_SECRET
      ? {
          clientId: process.env.MIMI_GOOGLE_CLIENT_ID,
          clientSecret: process.env.MIMI_GOOGLE_CLIENT_SECRET,
        }
      : null
  );

  let ultraEnabled = false;
  if (ultraCreds && ultraCreds.clientId && ultraCreds.clientSecret) {
    models.setProvider(googleAiUltraProvider({
      clientId: ultraCreds.clientId,
      clientSecret: ultraCreds.clientSecret,
    }));
    ultraEnabled = true;
  }

  return { models, credentials, ultraEnabled };
}

function normalizeThinkingLevel(effort) {
  if (!effort) return undefined;
  const clean = String(effort).toLowerCase();
  if (clean === 'minimal' || clean === 'low' || clean === 'medium' || clean === 'high' || clean === 'xhigh') {
    return clean;
  }
  return undefined;
}

function toPiMessages(messages, model) {
  const out = [];
  const now = Date.now();
  for (const m of messages || []) {
    const role = m?.role;
    if (role === 'user') {
      out.push({ role: 'user', content: String(m.content ?? ''), timestamp: now });
    } else if (role === 'assistant') {
      const blocks = [];
      const text = String(m.content ?? '');
      if (text && text !== '[tool_call]') {
        blocks.push({ type: 'text', text });
      }
      for (let i = 0; i < (m.tool_calls || []).length; i++) {
        const tc = m.tool_calls[i];
        blocks.push({
          type: 'toolCall',
          id: String(tc.call_id || `call_${i}`),
          name: String(tc.name || tc.tool_name || ''),
          arguments: typeof tc.arguments === 'object' && tc.arguments !== null ? tc.arguments : {},
        });
      }
      out.push({
        role: 'assistant',
        content: blocks,
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: {
          input: 0,
          output: 0,
          cacheRead: 0,
          cacheWrite: 0,
          totalTokens: 0,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
        },
        stopReason: (m.tool_calls && m.tool_calls.length > 0) ? 'toolUse' : 'stop',
        timestamp: now,
      });
    } else if (role === 'tool') {
      out.push({
        role: 'toolResult',
        toolCallId: String(m.tool_call_id || m.call_id || ''),
        toolName: String(m.name || m.tool_name || ''),
        content: [{ type: 'text', text: String(m.content ?? '') }],
        isError: Boolean(m.is_error),
        timestamp: now,
      });
    }
  }
  return out;
}

function emit(obj) {
  process.stdout.write(`${JSON.stringify(obj)}\n`);
}

async function handleInspect(req) {
  const { models, ultraEnabled } = buildMimiModels(req);
  const providers = models.getProviders().map((p) => p.id).sort();
  const ultraModels = ultraEnabled ? models.getModels('google-ai-ultra').map((m) => m.id) : [];
  emit({
    kind: 'inspect_result',
    pi_ai_version: PI_AI_VERSION,
    identity: { userAgent: { custom: req.user_agent || 'Mimi/1.0' } },
    registered_provider_count: providers.length,
    registered_providers: providers,
    google_ai_ultra: {
      reserved: true,
      enabled: ultraEnabled,
      provider_id: 'google-ai-ultra',
      supported_api: 'google-interactions',
      status: ultraEnabled ? 'configured_awaiting_oauth_login' : 'awaiting_google_oauth_client_approval',
      catalog_models: ultraEnabled ? ultraModels : GOOGLE_ULTRA_CATALOG_IDS,
    },
  });
}

async function handleStreamTurn(req) {
  const { models, credentials, ultraEnabled } = buildMimiModels(req);
  const providerId = String(req.provider_id || 'openai-codex');
  const modelId = String(req.model_id || 'gpt-6.2-sol');

  let model;
  if (req.oauth_credential) {
    await credentials.modify(providerId, async () => ({
      type: 'oauth',
      ...req.oauth_credential,
    }));
  } else if (req.api_key) {
    await credentials.modify(providerId, async () => ({
      type: 'api_key',
      key: String(req.api_key),
    }));
  }

  if (providerId === 'faux') {
    const faux = fauxProvider({
      provider: 'faux',
      models: [{ id: modelId, name: modelId, reasoning: true }],
    });
    const scriptedBlocks = [];
    if (req.faux_tool_call) {
      scriptedBlocks.push(fauxToolCall(
        req.faux_tool_call.name,
        req.faux_tool_call.arguments || {},
        { id: req.faux_tool_call.call_id || 'call_faux_1' },
      ));
    }
    if (req.faux_reply !== undefined) {
      scriptedBlocks.push(fauxText(String(req.faux_reply)));
    }
    faux.setResponses([
      fauxAssistantMessage(
        scriptedBlocks.length ? scriptedBlocks : [fauxText('faux-ok')],
        { stopReason: req.faux_tool_call ? 'toolUse' : 'stop' },
      ),
    ]);
    models.setProvider(faux.provider);
    model = faux.getModel(modelId);
  } else {
    if (providerId === 'google-ai-ultra' && !ultraEnabled) {
      emit({
        kind: 'error',
        error: 'google_ai_ultra_awaiting_client_credentials: set MIMI_GOOGLE_CLIENT_ID and MIMI_GOOGLE_CLIENT_SECRET',
      });
      return;
    }
    model = models.getModel(providerId, modelId);
    if (!model) {
      emit({ kind: 'error', error: `pi_model_not_found:${providerId}/${modelId}` });
      return;
    }
  }

  const context = {
    systemPrompt: req.instructions ? String(req.instructions) : undefined,
    messages: toPiMessages(req.messages, model),
    tools: Array.isArray(req.tools) && req.tools.length > 0
      ? req.tools.map((t) => ({
          name: String(t.name),
          description: String(t.description || ''),
          parameters: t.parameters || { type: 'object', properties: {} },
        }))
      : undefined,
  };

  const options = {
    reasoning: normalizeThinkingLevel(req.reasoning_effort),
    onPayload(payload) {
      emit({ kind: 'wire_payload', payload });
    },
  };
  if (req.max_output_tokens) {
    options.maxTokens = Number(req.max_output_tokens);
  }
  if (req.extra_headers && typeof req.extra_headers === 'object') {
    options.headers = { ...req.extra_headers };
  }

  const eventStream = models.streamSimple(model, context, options);
  for await (const ev of eventStream) {
    if (ev.type === 'text_delta') {
      emit({ kind: 'text_delta', text: ev.delta });
    } else if (ev.type === 'toolcall_end') {
      emit({
        kind: 'tool_call',
        tool_call: {
          call_id: ev.toolCall.id,
          tool_name: ev.toolCall.name,
          arguments: ev.toolCall.arguments || {},
        },
      });
    } else if (ev.type === 'done') {
      if (ev.message?.usage) {
        emit({ kind: 'usage', usage: ev.message.usage });
      }
      emit({ kind: 'completed', finish_reason: ev.reason || 'stop' });
      return;
    } else if (ev.type === 'error') {
      if (ev.error?.usage) {
        emit({ kind: 'usage', usage: ev.error.usage });
      }
      const msg = ev.error?.errorMessage || `pi_stream_error:${ev.reason}`;
      emit({ kind: ev.reason === 'aborted' ? 'interrupted' : 'error', error: msg });
      return;
    }
  }
}

async function readStdinAll() {
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  const lines = [];
  for await (const line of rl) {
    lines.push(line);
  }
  return lines.join('\n').trim();
}

async function main() {
  const raw = await readStdinAll();
  if (!raw) {
    emit({ kind: 'error', error: 'empty_bridge_request' });
    process.exitCode = 1;
    return;
  }
  const req = JSON.parse(raw);
  if (req.op === 'inspect') {
    await handleInspect(req);
  } else if (req.op === 'stream_turn') {
    await handleStreamTurn(req);
  } else {
    emit({ kind: 'error', error: `unknown_bridge_op:${req.op}` });
    process.exitCode = 1;
  }
}

main().catch((err) => {
  emit({ kind: 'error', error: err?.message || String(err) });
  process.exitCode = 1;
});
