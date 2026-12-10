// Standard Official MCP Apps (`@modelcontextprotocol/ext-apps@2.0.4/app-bridge`) Adapter for Mimi GenUI & MGRS.
// Connects the 15 official ext-apps MCP servers to Mimi's existing GenUI card container
// and MGRS-governed Plugin Gateway (`/api/features/plugins/invoke`, `/api/features/plugins/apps/resource`).

import {
  AppBridge,
  PostMessageTransport,
  RESOURCE_MIME_TYPE,
  LATEST_PROTOCOL_VERSION,
} from '../../../vendor/ext-apps/app-bridge.mjs';
import { isSafeApiUrl, isSafeHttpUrl } from '../../workshop/artifacts.js';

export const EXT_APPS_SDK_VERSION = '2.0.4';
export const STANDARD_MCP_APP_INVOKE_ENDPOINT = '/api/features/plugins/invoke';
export const STANDARD_MCP_APP_RESOURCE_ENDPOINT = '/api/features/plugins/apps/resource';

function stableJson(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(v => (v === undefined ? 'null' : stableJson(v))).join(',')}]`;
  const keys = Object.keys(value).sort();
  const parts = [];
  for (const k of keys) {
    if (value[k] === undefined) continue;
    parts.push(`${JSON.stringify(k)}:${stableJson(value[k])}`);
  }
  return `{${parts.join(',')}}`;
}

function hashHex64(input) {
  let h1 = 0x811c9dc5;
  let h2 = 0x811c9dc5 ^ 0x9e3779b9;
  for (let i = 0; i < input.length; i++) {
    const ch = input.charCodeAt(i);
    h1 ^= ch;
    h1 = Math.imul(h1, 0x01000193) >>> 0;
    h2 ^= (ch + i) & 0xff;
    h2 = Math.imul(h2, 0x01000193) >>> 0;
  }
  return h1.toString(16).padStart(8, '0') + h2.toString(16).padStart(8, '0');
}

export function buildStandardAppRequestId({
  pluginId = '',
  toolName = '',
  sessionId = 'session-default',
  runId = 'run-default',
  generation = 1,
  seq = 1,
  args = {},
} = {}) {
  const canonical = stableJson([
    String(pluginId || ''),
    String(toolName || ''),
    String(sessionId || 'session-default'),
    String(runId || 'run-default'),
    Number(generation || 1),
    Number(seq || 1),
    args && typeof args === 'object' ? args : {},
  ]);
  return `mcp-req-${hashHex64(canonical)}`;
}

export {
  AppBridge,
  PostMessageTransport,
  RESOURCE_MIME_TYPE,
  LATEST_PROTOCOL_VERSION,
};

function readCssVar(style, name, fallback) {
  const v = style?.getPropertyValue?.(name)?.trim?.();
  return v || fallback;
}

/**
 * Derive standard MCP Apps `McpUiHostContext` theme & CSS style variables from Mimi's live DOM theme.
 */
export function createMimiHostStyles(doc = globalThis.document) {
  const rootEl = doc?.documentElement || null;
  const win = doc?.defaultView || globalThis.window;
  const isDark = rootEl?.getAttribute?.('data-theme') === 'dark';
  let style = null;
  try {
    if (typeof win?.getComputedStyle === 'function' && rootEl) {
      style = win.getComputedStyle(rootEl);
    }
  } catch {
    style = null;
  }

  return {
    theme: isDark ? 'dark' : 'light',
    styles: {
      variables: {
        '--color-background-primary': readCssVar(style, '--page', '') || readCssVar(style, '--sheet', '') || (isDark ? '#0D1016' : '#FFFFFF'),
        '--color-background-secondary': readCssVar(style, '--mist', isDark ? '#14171F' : '#F4F6F9'),
        '--color-background-tertiary': readCssVar(style, '--mist-2', isDark ? '#1E222B' : '#E8EDF1'),
        '--color-text-primary': readCssVar(style, '--ink', isDark ? '#F5F5F7' : '#121213'),
        '--color-text-secondary': readCssVar(style, '--ink-2', '') || readCssVar(style, '--ink-3', isDark ? '#A1A1AA' : '#5B6472'),
        '--color-text-tertiary': readCssVar(style, '--ink-3', isDark ? '#8E95A0' : '#5B6472'),
        '--color-border-primary': readCssVar(style, '--line', isDark ? 'rgba(255,255,255,0.12)' : 'rgba(15,23,42,0.10)'),
        '--color-ring-primary': readCssVar(style, '--accent', isDark ? '#8FA6FF' : '#5C7CF6'),
      },
    },
  };
}

function sanitizeCssVarName(name) {
  return typeof name === 'string' && /^--[a-z0-9-]+$/i.test(name) ? name : '';
}

function sanitizeCssVarValue(value) {
  return String(value ?? '').replace(/[;<>{}]/g, '').trim();
}

function buildHostThemeHeadMarkup(hostStyles) {
  if (!hostStyles || typeof hostStyles !== 'object') return '';
  const theme = hostStyles.theme === 'dark' ? 'dark' : 'light';
  const rawVars = hostStyles?.styles?.variables && typeof hostStyles.styles.variables === 'object'
    ? hostStyles.styles.variables
    : {};
  const varDecls = [`--mimi-theme: ${theme};`];
  for (const [k, v] of Object.entries(rawVars)) {
    const safeName = sanitizeCssVarName(k);
    const safeVal = sanitizeCssVarValue(v);
    if (safeName && safeVal) {
      varDecls.push(`${safeName}: ${safeVal};`);
    }
  }
  const colorSchemeMeta = `<meta name="color-scheme" content="${theme}">`;
  const styleBlock = [
    '<style data-mimi-host-theme="true">',
    `:root { ${varDecls.join(' ')} }`,
    `html, body { color-scheme: ${theme}; background: var(--color-background-primary); color: var(--color-text-primary); }`,
    '@media all {',
    '  html[data-theme="dark"] { color-scheme: dark; background: var(--color-background-primary); color: var(--color-text-primary); }',
    '  html[data-theme="dark"] :where(body, main, .container) { background: var(--color-background-primary); color: var(--color-text-primary); }',
    '  html[data-theme="dark"] :where(section, aside, header, footer) { background-color: transparent; color: var(--color-text-primary); border-color: var(--color-border-primary); }',
    '  html[data-theme="dark"] :where(.card, .panel, .surface, .box, article) { background-color: var(--color-background-secondary); color: var(--color-text-primary); border-color: var(--color-border-primary); }',
    '  html[data-theme="dark"] :where(input, select, textarea) { background-color: var(--color-background-secondary); color: var(--color-text-primary); border-color: var(--color-border-primary); }',
    '  html[data-theme="dark"] :where(table, th, td) { border-color: var(--color-border-primary); }',
    '  html[data-theme="dark"] :where(th, pre, code) { background-color: var(--color-background-secondary); color: var(--color-text-primary); }',
    '}',
    '</style>',
  ].join('\n');
  return `${colorSchemeMeta}\n  ${styleBlock}`;
}

function applyHtmlThemeAttr(html, theme) {
  if (!/<html\b([^>]*)>/i.test(html)) return html;
  return html.replace(/<html\b([^>]*)>/i, (_, attrs) => {
    const cleaned = /\bdata-theme\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/i.test(attrs)
      ? attrs.replace(/\bdata-theme\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/i, `data-theme="${theme}"`)
      : `${attrs} data-theme="${theme}"`;
    return `<html${cleaned}>`;
  });
}

function filterCspSources(values) {
  return Array.isArray(values)
    ? values.filter(value => typeof value === 'string' && /^https?:\/\/[^\s;&"'<>]+$/i.test(value))
    : [];
}

function exactHttpsOrigins(values) {
  const origins = new Set();
  for (const value of filterCspSources(values)) {
    try {
      const url = new URL(value);
      if (url.protocol === 'https:' && !url.hostname.includes('*') && value === url.origin) {
        origins.add(url.origin);
      }
    } catch {}
  }
  return origins;
}

/**
 * Prepare official `text/html;profile=mcp-app` HTML for sandboxed iframe `srcdoc` rendering
 * without altering the official UI layout or allowing `allow-same-origin`.
 */
export function prepareStandardMcpAppHtml({
  html = '',
  csp = null,
  approvedFrameOrigins = [],
  doc = globalThis.document,
  hostStyles = null,
} = {}) {
  let out = String(html || '');
  const origin = doc?.defaultView?.location?.origin;
  if (origin && /^https?:\/\//i.test(origin)) {
    // Keep official script semantics while letting air-gapped hosts resolve @modelcontextprotocol/ext-apps locally.
    out = out.replace(
      /https:\/\/unpkg\.com\/@modelcontextprotocol\/ext-apps@[^/"']+\/app-with-deps/g,
      `${origin}/web/vendor/ext-apps/app-with-deps.mjs`,
    );
  }

  // Honor declared external resource/connect domains inside CSP while keeping strict self/script containment.
  const resDomains = filterCspSources(csp?.resourceDomains);
  const connDomains = filterCspSources(csp?.connectDomains);
  // Guest metadata is a request, not host approval. Deny nested frames by default.
  const approved = exactHttpsOrigins(approvedFrameOrigins);
  const frameDomains = [...exactHttpsOrigins(csp?.frameDomains)].filter(origin => approved.has(origin));
  const frameSources = frameDomains.length ? frameDomains.join(' ') : "'none'";
  const localOriginSrc = origin && /^https?:\/\//i.test(origin) ? ` ${origin}` : '';
  const cspMeta = `<meta http-equiv="Content-Security-Policy" content="frame-src ${frameSources}; default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:${localOriginSrc} ${resDomains.join(' ')}; connect-src 'self' data: blob:${localOriginSrc} ${connDomains.join(' ')} ${resDomains.join(' ')}; img-src * data: blob:; media-src * data: blob:; font-src * data: blob:; style-src * 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'">`;

  const theme = hostStyles ? (hostStyles.theme === 'dark' ? 'dark' : 'light') : null;
  const themeHeadMarkup = hostStyles ? buildHostThemeHeadMarkup(hostStyles) : '';
  if (theme) {
    out = applyHtmlThemeAttr(out, theme);
  }
  const headInjection = themeHeadMarkup ? `${cspMeta}\n  ${themeHeadMarkup}` : cspMeta;

  if (/<head\b([^>]*)>/i.test(out)) {
    return out.replace(/<head\b([^>]*)>/i, `<head$1>\n  ${headInjection}`);
  }
  const htmlOpen = theme ? `<html data-theme="${theme}">` : '<html>';
  return `<!DOCTYPE html>${htmlOpen}<head><meta charset="utf-8">${headInjection}</head><body>${out}</body></html>`;
}

/**
 * Mount an official `@modelcontextprotocol/ext-apps/app-bridge` `AppBridge` onto a confined iframe
 * inside Mimi's existing GenUI card container, routing every tool call and resource read through MGRS.
 */
export function mountStandardMcpAppBridge({
  iframe,
  win = globalThis.window,
  doc = globalThis.document,
  ctx = {},
  scope = {},
  toolInput = {},
  toolResult = null,
  initialToolInput,
  initialToolResult,
  interactionReceipts,
  resource = {},
  callbacks = {},
} = {}) {
  if (!iframe) throw new Error('mountStandardMcpAppBridge requires an iframe element');

  let disposed = false;
  let revoked = false;
  let initialized = false;
  let displayMode = 'inline';
  let actionSeq = 0;
  let lastCallSig = null;
  let lastRequestId = null;

  const resolvedInitialToolInput = initialToolInput !== undefined
    ? initialToolInput
    : (ctx?.initialToolInput !== undefined ? ctx.initialToolInput : toolInput);
  const resolvedInitialToolResult = initialToolResult !== undefined
    ? initialToolResult
    : (ctx?.initialToolResult !== undefined ? ctx.initialToolResult : toolResult);
  const resolvedInteractionReceipts = Array.isArray(interactionReceipts)
    ? interactionReceipts
    : (Array.isArray(ctx?.interactionReceipts) ? ctx.interactionReceipts : []);
  const effectiveMessageId = scope?.message_id ?? ctx?.mcpAppScope?.message_id ?? null;
  const effectiveChatAppReceipt = scope?.chat_app_receipt ?? ctx?.mcpAppScope?.chat_app_receipt ?? null;

  const invokeEndpoint = ctx?.invokeEndpoint || STANDARD_MCP_APP_INVOKE_ENDPOINT;
  const resourceEndpoint = ctx?.resourceEndpoint || STANDARD_MCP_APP_RESOURCE_ENDPOINT;

  const initialHostContext = {
    ...createMimiHostStyles(doc),
    platform: 'desktop',
    containerDimensions: { maxHeight: 680 },
    displayMode,
    availableDisplayModes: ['inline', 'fullscreen'],
  };

  const bridge = new AppBridge(
    null,
    { name: 'Mimi Desktop', version: EXT_APPS_SDK_VERSION },
    {
      openLinks: {},
      serverTools: { listChanged: false },
      serverResources: { listChanged: false },
      updateModelContext: { text: {} },
    },
    { hostContext: initialHostContext },
  );

  function assertActive() {
    if (revoked) throw new Error('E_GRANT_REVOKED: MGRS grant revoked for this MCP App');
    if (disposed) throw new Error('E_GRANT_REVOKED: MCP App view has been closed');
  }

  bridge.oncalltool = async params => {
    assertActive();
    const rawTool = String(params?.name || '').trim();
    if (!rawTool) throw new Error('E_BAD_MANIFEST: Missing tool name');
    if (typeof callbacks.onCallTool === 'function') {
      return callbacks.onCallTool(params);
    }
    if (typeof ctx?.http !== 'function' || !isSafeApiUrl(invokeEndpoint)) {
      throw new Error('E_TRANSPORT_FAILURE: MGRS gateway HTTP client unavailable');
    }
    const normalizedArgs = params?.arguments && typeof params.arguments === 'object' ? params.arguments : {};
    const argsHash = hashHex64(stableJson(normalizedArgs));
    const callSig = `${rawTool}:${argsHash}`;
    let requestId = typeof params?.request_id === 'string' && params.request_id.trim()
      ? params.request_id.trim()
      : (typeof params?._meta?.request_id === 'string' && params._meta.request_id.trim()
        ? params._meta.request_id.trim()
        : null);
    if (!requestId) {
      if (params?.action_seq != null && Number.isFinite(Number(params.action_seq))) {
        requestId = buildStandardAppRequestId({
          pluginId: scope.plugin_id,
          toolName: rawTool,
          sessionId: scope.session_id || 'session-default',
          runId: scope.run_id || 'run-default',
          generation: scope.generation,
          seq: Number(params.action_seq),
          args: normalizedArgs,
        });
      } else if (lastCallSig === callSig && lastRequestId) {
        requestId = lastRequestId;
      } else {
        actionSeq += 1;
        requestId = buildStandardAppRequestId({
          pluginId: scope.plugin_id,
          toolName: rawTool,
          sessionId: scope.session_id || 'session-default',
          runId: scope.run_id || 'run-default',
          generation: scope.generation,
          seq: actionSeq,
          args: normalizedArgs,
        });
        lastCallSig = callSig;
        lastRequestId = requestId;
      }
    }
    callbacks.onStateChange?.({ state: 'busy' });
    try {
      const resp = await ctx.http(invokeEndpoint, {
        method: 'POST',
        body: {
          plugin_id: scope.plugin_id,
          raw_provider_id: 'mcp',
          raw_server_id: scope.server_id,
          raw_tool_name: rawTool,
          arguments: normalizedArgs,
          session_id: scope.session_id || 'session-default',
          run_id: scope.run_id || 'run-default',
          expected_generation: scope.generation,
          request_id: requestId,
          required_scope: 'tool.invoke',
          ...(effectiveMessageId != null ? { message_id: String(effectiveMessageId) } : {}),
          ...(effectiveChatAppReceipt ? { chat_app_receipt: String(effectiveChatAppReceipt) } : {}),
        },
      });
      callbacks.onStateChange?.({ state: 'ready' });
      const data = resp?.capability_result?.data;
      if (data && typeof data === 'object' && (Array.isArray(data.content) || 'structuredContent' in data)) {
        return data;
      }
      return {
        content: [{ type: 'text', text: JSON.stringify(data ?? {}) }],
        structuredContent: data && typeof data === 'object' ? data : undefined,
      };
    } catch (err) {
      callbacks.onStateChange?.({ state: 'error', error: err });
      throw err;
    }
  };

  bridge.onreadresource = async params => {
    assertActive();
    const uri = String(params?.uri || '').trim();
    if (!uri) throw new Error('E_BAD_MANIFEST: Missing resource URI');
    if (typeof callbacks.onReadResource === 'function') {
      return callbacks.onReadResource(params);
    }
    if (typeof ctx?.http !== 'function' || !isSafeApiUrl(resourceEndpoint)) {
      throw new Error('E_TRANSPORT_FAILURE: MGRS gateway resource endpoint unavailable');
    }
    const resp = await ctx.http(resourceEndpoint, {
      method: 'POST',
      body: {
        plugin_id: scope.plugin_id,
        uri,
        generation: scope.generation,
      },
    });
    return { contents: Array.isArray(resp?.contents) ? resp.contents : [] };
  };

  bridge.onopenlink = async params => {
    assertActive();
    const url = String(params?.url || '').trim();
    if (!isSafeHttpUrl(url)) {
      return { isError: true };
    }
    if (typeof callbacks.onOpenLink === 'function') {
      await callbacks.onOpenLink(url);
    } else if (typeof ctx?.openExternalUrl === 'function') {
      await ctx.openExternalUrl(url);
    } else {
      win?.open?.(url, '_blank', 'noopener,noreferrer');
    }
    return {};
  };

  bridge.onsizechange = async ({ height }) => {
    if (disposed || revoked || displayMode === 'fullscreen') return;
    if (typeof height === 'number' && Number.isFinite(height)) {
      const clamped = Math.max(140, Math.min(680, Math.round(height)));
      iframe.style.height = `${clamped}px`;
    }
  };

  bridge.onrequestdisplaymode = async params => {
    assertActive();
    displayMode = params?.mode === 'fullscreen' ? 'fullscreen' : 'inline';
    await bridge.sendHostContextChange({ displayMode }).catch(() => {});
    callbacks.onDisplayModeChange?.(displayMode);
    return { mode: displayMode };
  };

  bridge.onmessage = async params => {
    assertActive();
    callbacks.onMessage?.(params);
    ctx?.emit?.('plugin:ext-app-message', { scope, message: params });
    return {};
  };

  bridge.onupdatemodelcontext = async params => {
    assertActive();
    callbacks.onContextUpdate?.(params);
    ctx?.emit?.('plugin:ext-app-context', { scope, context: params });
    return {};
  };

  bridge.oninitialized = () => {
    if (disposed || revoked) return;
    initialized = true;
    callbacks.onStateChange?.({ state: 'ready', initialized: true });
    void bridge.sendToolInput({ arguments: resolvedInitialToolInput || {} }).catch(() => {});
    if (resolvedInitialToolResult) {
      void bridge.sendToolResult(resolvedInitialToolResult).catch(() => {});
    }
    for (const receipt of resolvedInteractionReceipts) {
      if (!receipt || typeof receipt !== 'object') continue;
      const recResult = receipt.tool_result ?? receipt.result;
      if (recResult && typeof recResult === 'object') {
        void bridge.sendToolResult(recResult).catch(() => {});
      }
    }
  };

  let resizeObserver = null;
  if (typeof win?.ResizeObserver === 'function') {
    resizeObserver = new win.ResizeObserver(entries => {
      if (disposed || revoked || !initialized) return;
      const w = Math.round(entries?.[0]?.contentRect?.width || 0);
      if (w > 0) {
        void bridge.sendHostContextChange({
          containerDimensions: { width: w, maxHeight: displayMode === 'fullscreen' ? 1200 : 680 },
        }).catch(() => {});
      }
    });
    try { resizeObserver.observe(iframe); } catch {}
  }

  let themeObserver = null;
  if (typeof win?.MutationObserver === 'function' && doc?.documentElement) {
    themeObserver = new win.MutationObserver(() => {
      if (disposed || revoked || !initialized) return;
      void bridge.sendHostContextChange(createMimiHostStyles(doc)).catch(() => {});
    });
    try {
      themeObserver.observe(doc.documentElement, {
        attributes: true,
        attributeFilter: ['data-theme', 'data-brand', 'data-color-theme'],
      });
    } catch {}
  }

  const contentWin = iframe.contentWindow;
  const connectPromise = contentWin
    ? bridge.connect(new PostMessageTransport(contentWin, contentWin))
    : Promise.resolve();

  const csp = resource?._meta?.ui?.csp || null;
  const htmlContent = typeof resource?.text === 'string' ? resource.text : '';
  const preparedHtml = prepareStandardMcpAppHtml({
    html: htmlContent,
    csp,
    doc,
    hostStyles: initialHostContext,
  });

  void connectPromise.then(() => {
    if (!disposed && !revoked) {
      iframe.setAttribute('srcdoc', preparedHtml);
    }
  }).catch(err => {
    callbacks.onStateChange?.({ state: 'error', error: err });
  });

  function terminate({ isRevoke = false, reason = 'closed' } = {}) {
    if (disposed) return;
    disposed = true;
    if (isRevoke) revoked = true;
    try { resizeObserver?.disconnect?.(); } catch {}
    try { themeObserver?.disconnect?.(); } catch {}
    try { void bridge.close?.(); } catch {}
    callbacks.onStateChange?.({
      state: revoked ? 'revoked' : 'disposed',
      initialized: false,
      reason,
    });
  }

  return {
    get bridge() { return bridge; },
    get scope() { return scope; },
    get initialized() { return initialized; },
    get disposed() { return disposed; },
    get revoked() { return revoked; },
    get preparedHtml() { return preparedHtml; },
    get displayMode() { return displayMode; },
    setDisplayMode(nextMode) {
      if (disposed || revoked) return Promise.resolve();
      displayMode = nextMode === 'fullscreen' ? 'fullscreen' : 'inline';
      callbacks.onDisplayModeChange?.(displayMode);
      return bridge.sendHostContextChange({ displayMode }).catch(() => {});
    },
    sendToolInput(args) {
      assertActive();
      return bridge.sendToolInput({ arguments: args || {} });
    },
    sendToolResult(result) {
      assertActive();
      return bridge.sendToolResult(result);
    },
    revoke(reason = 'grant_revoked') {
      terminate({ isRevoke: true, reason });
    },
    dispose(reason = 'disposed') {
      terminate({ isRevoke: false, reason });
    },
  };
}
