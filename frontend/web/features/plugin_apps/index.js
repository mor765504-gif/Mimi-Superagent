// V17P-W10 · Plugin Apps & Native GenUI Activity Feature Entry
// Wires `PluginActivityBridge` and confined `mountPluginAppContainer` onto Mimi's `mimi-ui/1` runtime.

import {
  AUTHORITATIVE_UI_PROTOCOL,
  BRIDGE_ERROR_TABLE,
  CAPABILITY_PROTOCOL_VERSION,
  CAPABILITY_STATUSES,
  EXT_APPS_SDK_VERSION,
  INBOUND_GUEST_METHODS,
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  MCP_APP_BRIDGE_METHODS,
  MCP_APP_BROKER_ENDPOINT,
  MCP_APP_PROTOCOL_VERSION,
  McpAppBridgeError,
  adaptMcpAppToNativeGenui,
  assessConfinedMcpApp,
  assessMcpAppResource,
  buildConfinedMcpAppSrcdoc,
  containsSecretLiteral,
  createMcpAppBridge,
  generateBridgeToken,
  mountStandardMcpAppBridge,
  normalizeBrokerToolResult,
  prepareStandardMcpAppHtml,
  redactBridgeValue,
  renderMcpAppFallbackCard,
  sanitizeBridgeMessage,
  validateMcpAppBridgeMessage,
  validateMcpAppScope,
} from '../../shared/genui/artifacts/mcp-apps-bridge.js';

import {
  PLUGIN_ACTIVITY_STATUSES,
  PLUGIN_EVENTS_ENDPOINT,
  PLUGIN_UI_EVENT_TYPES,
  countRenderedSpinners,
  createPluginActivityBridge,
  isTerminalPluginUiStatus,
  mapPluginStatusToUiStatus,
  validatePluginUiEvent,
} from './activity-bridge.js';

import {
  MCP_APP_REVOKE_ENDPOINT,
  mountPluginAppContainer,
} from './app-container.js';

export const PLUGIN_APPS_STYLESHEET_PATH = '/web/features/plugin_apps/plugin-apps.css';

export {
  AUTHORITATIVE_UI_PROTOCOL,
  BRIDGE_ERROR_TABLE,
  CAPABILITY_PROTOCOL_VERSION,
  CAPABILITY_STATUSES,
  EXT_APPS_SDK_VERSION,
  INBOUND_GUEST_METHODS,
  MCP_APPS_COMPATIBILITY_BOUNDARY,
  MCP_APP_BRIDGE_METHODS,
  MCP_APP_BROKER_ENDPOINT,
  MCP_APP_PROTOCOL_VERSION,
  MCP_APP_REVOKE_ENDPOINT,
  McpAppBridgeError,
  PLUGIN_ACTIVITY_STATUSES,
  PLUGIN_EVENTS_ENDPOINT,
  PLUGIN_UI_EVENT_TYPES,
  adaptMcpAppToNativeGenui,
  assessConfinedMcpApp,
  assessMcpAppResource,
  buildConfinedMcpAppSrcdoc,
  containsSecretLiteral,
  countRenderedSpinners,
  createMcpAppBridge,
  createPluginActivityBridge,
  ensureStylesheet as ensurePluginAppsStylesheet,
  generateBridgeToken,
  isTerminalPluginUiStatus,
  mapPluginStatusToUiStatus,
  mountPluginAppContainer,
  mountStandardMcpAppBridge,
  normalizeBrokerToolResult,
  prepareStandardMcpAppHtml,
  redactBridgeValue,
  renderMcpAppFallbackCard,
  sanitizeBridgeMessage,
  validateMcpAppBridgeMessage,
  validateMcpAppScope,
  validatePluginUiEvent,
};

function ensureStylesheet(doc) {
  if (!doc?.head || !doc?.createElement || typeof doc.querySelector !== 'function') return;
  if (doc.querySelector(`link[href="${PLUGIN_APPS_STYLESHEET_PATH}"], link[data-plugin-apps-css]`)) return;
  const link = doc.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', PLUGIN_APPS_STYLESHEET_PATH);
  link.setAttribute('data-plugin-apps-css', 'true');
  doc.head.append?.(link);
}

export default {
  id: 'plugin_apps',
  mount(ctx = {}) {
    const doc = ctx?.doc || ctx?.root?.ownerDocument || globalThis.document;
    ensureStylesheet(doc);

    const activityBridge = createPluginActivityBridge({
      sessionId: ctx?.sessionId || ctx?.identity?.session_id || '',
      projector: ctx?.activityProjector || undefined,
      container: ctx?.slots?.pluginActivities || null,
    });
    const activeContainers = new Set();
    let disposed = false;

    const mountApp = (options = {}) => {
      if (disposed) return null;
      const targetHost = options.host || ctx?.slots?.pluginApps || ctx?.root;
      const baseCtx = options.ctx || ctx;
      const initialToolInput = options.initialToolInput !== undefined ? options.initialToolInput : options.toolInput;
      const initialToolResult = options.initialToolResult !== undefined ? options.initialToolResult : options.toolResult;
      const interactionReceipts = Array.isArray(options.interactionReceipts) ? options.interactionReceipts : undefined;
      const chatAppReceipt = options.chatAppReceipt ?? options.scope?.chat_app_receipt ?? null;
      const messageId = options.messageId ?? options.scope?.message_id ?? null;
      const scopedCtx = (initialToolInput !== undefined || initialToolResult !== undefined || interactionReceipts || chatAppReceipt || messageId != null)
        ? {
            ...baseCtx,
            ...(initialToolInput !== undefined ? { initialToolInput } : {}),
            ...(initialToolResult !== undefined ? { initialToolResult } : {}),
            ...(interactionReceipts ? { interactionReceipts } : {}),
            mcpAppScope: {
              ...(baseCtx?.mcpAppScope || {}),
              ...(messageId != null ? { message_id: String(messageId) } : {}),
              ...(chatAppReceipt ? { chat_app_receipt: String(chatAppReceipt) } : {}),
            },
          }
        : baseCtx;
      const instance = mountPluginAppContainer(targetHost, {
        ...options,
        ...(initialToolInput !== undefined ? { toolInput: initialToolInput } : {}),
        ...(initialToolResult !== undefined ? { toolResult: initialToolResult } : {}),
        ctx: scopedCtx,
        activityBridge,
      });
      activeContainers.add(instance);
      return instance;
    };

    const offs = [
      ctx?.on?.('plugin:ui-event', ev => {
        try { activityBridge.consume(ev); } catch {}
      }),
      ctx?.on?.('mimi-ui:event', ev => {
        if (ev && typeof ev === 'object' && ev.plugin_id && ev.tool_name && ev.generation !== undefined) {
          try { activityBridge.consume(ev); } catch {}
        } else if (ev && typeof ev === 'object' && ['turn.completed', 'turn.failed', 'turn.cancelled'].includes(ev.type)) {
          try { activityBridge.consume(ev); } catch {}
        }
      }),
      ctx?.on?.('plugin:revoked', payload => {
        const pid = payload?.plugin_id;
        if (pid) activityBridge.revokePlugin(pid, { reason: payload?.reason });
        for (const inst of activeContainers) {
          if (!pid || inst?.bridge?.scope?.plugin_id === pid) {
            void inst.revoke?.(payload?.reason || 'plugin_revoked');
          }
        }
      }),
      ctx?.on?.('stream:disconnected', payload => {
        activityBridge.handleDisconnect({
          sessionId: payload?.session_id,
          runId: payload?.run_id,
          reason: payload?.reason,
        });
      }),
      ctx?.on?.('auth:stale', () => {
        activityBridge.handleDisconnect({ reason: 'auth_stale' });
        for (const inst of activeContainers) {
          void inst.revoke?.('auth_stale');
        }
      }),
      ctx?.on?.('auth:retired', () => {
        activityBridge.handleDisconnect({ reason: 'auth_retired' });
        for (const inst of activeContainers) {
          void inst.revoke?.('auth_retired');
        }
      }),
      ctx?.on?.('plugin:app-open', payload => {
        if (payload && typeof payload === 'object') mountApp(payload);
      }),
    ].filter(Boolean);

    const cleanup = () => {
      if (disposed) return;
      disposed = true;
      for (const off of offs) {
        try { off?.(); } catch {}
      }
      for (const inst of activeContainers) {
        try { inst.dispose?.('feature_unmounted'); } catch {}
      }
      activeContainers.clear();
      activityBridge.dispose();
    };

    cleanup.activityBridge = activityBridge;
    cleanup.mountApp = mountApp;
    return cleanup;
  },
};
