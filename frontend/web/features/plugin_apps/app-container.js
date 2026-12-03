// V17P-W10 · Native GenUI Confined MCP App Container
// Hosts sandboxed `ui://` (`text/html;profile=mcp-app`) resources inside Mimi's native GenUI frame
// with unforgeable tool/origin attribution, explicit revoke & close controls, honest fallback cards
// for unsupported/ungranted payloads, and zero-spinner terminal state cleanup.

import { language } from '../../shared/i18n.js';
import { escapeHTML, isSafeApiUrl } from '../../shared/workshop/artifacts.js';
import {
  EXT_APPS_SDK_VERSION,
  MCP_APP_BROKER_ENDPOINT,
  MCP_APP_PROTOCOL_VERSION,
  adaptMcpAppToNativeGenui,
  assessConfinedMcpApp,
  createMcpAppBridge,
  mountStandardMcpAppBridge,
  renderMcpAppFallbackCard,
  sanitizeBridgeMessage,
} from '../../shared/genui/artifacts/mcp-apps-bridge.js';

export const MCP_APP_REVOKE_ENDPOINT = '/api/features/plugins/apps/revoke';

const e = escapeHTML;
const tr = (doc, zh, en) => (language(doc) === 'en' ? en : zh);

function getDoc(container, ctx) {
  return ctx?.doc || container?.ownerDocument || ctx?.root?.ownerDocument || globalThis.document;
}

function createEl(doc, tag, className = '', attrs = {}) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (v === true) node.setAttribute(k, '');
    else node.setAttribute(k, String(v));
  }
  return node;
}

function statusMetaForState(state, doc) {
  switch (state) {
    case 'initializing':
      return { tone: 'neutral', label: tr(doc, '正在连接…', 'Connecting…'), spinning: false };
    case 'busy':
      return { tone: 'busy', label: tr(doc, '正在处理…', 'Working…'), spinning: true };
    case 'ready':
      return { tone: 'ok', label: tr(doc, '已就绪', 'Ready'), spinning: false };
    case 'error':
      return { tone: 'bad', label: tr(doc, '调用被拒或失败', 'Action failed'), spinning: false };
    case 'unknown':
      return { tone: 'unverified', label: tr(doc, '结果待核实', 'Outcome unknown'), spinning: false };
    case 'revoked':
      return { tone: 'bad', label: tr(doc, '授权已撤销', 'Grant revoked'), spinning: false };
    case 'disposed':
      return { tone: 'neutral', label: tr(doc, '视图已关闭', 'Closed'), spinning: false };
    case 'fallback':
    default:
      return { tone: 'unverified', label: tr(doc, '仅显示摘要', 'Summary only'), spinning: false };
  }
}

/**
 * Mount a native GenUI MCP App Container into `hostEl`.
 * - Ungranted (`bridgeGranted: false`): preserves V17 W06 `adaptMcpAppToNativeGenui` static/summary behavior.
 * - Granted + unsupported/unsafe: renders honest fallback card (0 iframes).
 * - Granted + valid `ui://` `text/html;profile=mcp-app`: mounts `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">`
 *   with confined `v17p-mcp-app/1` broker bridge, attribution header, and explicit Revoke / Close buttons.
 */
export function mountPluginAppContainer(
  hostEl,
  {
    descriptor = {},
    scope = null,
    bridgeGranted = false,
    ctx = {},
    activityBridge = null,
    brokerEndpoint = MCP_APP_BROKER_ENDPOINT,
    revokeEndpoint = MCP_APP_REVOKE_ENDPOINT,
    onRevoke = null,
    onClose = null,
    createContentWindow = null,
    toolInput = {},
    toolResult = null,
    extAppMeta = null,
  } = {},
) {
  const doc = getDoc(hostEl, ctx);
  const win = doc?.defaultView || globalThis.window || null;
  const isStandardExtApp = descriptor?.protocol === 'ext-apps/2.0';

  // Path 1: Ungranted view -> preserve exact V17 W06 static adapter behavior
  if (!bridgeGranted) {
    const adapted = adaptMcpAppToNativeGenui(descriptor, { ...ctx, doc });
    const wrapper = createEl(doc, 'div', 'plugin-app-ungranted-wrap', {
      'data-plugin-app-container': 'true',
      'data-plugin-app-mode': 'ungranted_static',
      'data-plugin-app-kind': adapted.kind,
    });
    wrapper.innerHTML = adapted.html;
    hostEl?.append?.(wrapper);
    return {
      mode: 'ungranted_static',
      assessment: adapted.assessment,
      element: wrapper,
      iframe: null,
      bridge: null,
      close() { wrapper.remove?.(); },
      revoke() { wrapper.remove?.(); },
      dispose() { wrapper.remove?.(); },
    };
  }

  const assessment = isStandardExtApp
    ? {
        compatible: Boolean(scope?.plugin_id && (descriptor?.resource?.text || descriptor?.html)),
        status: 'STANDARD_EXT_APP_BRIDGE',
        reason_code: 'OK',
        reasons: [],
        resource_uri: String(descriptor?.resource?.uri || scope?.resource_uri || 'ui://ext-app/mcp-app.html'),
        scope: {
          session_id: String(scope?.session_id || 'session-default'),
          run_id: String(scope?.run_id || 'run-default'),
          plugin_id: String(scope?.plugin_id || ''),
          server_id: String(scope?.server_id || ''),
          tool_name: String(scope?.tool_name || ''),
          generation: Number(scope?.generation || 1),
          version: String(scope?.version || EXT_APPS_SDK_VERSION),
          resource_uri: String(descriptor?.resource?.uri || scope?.resource_uri || 'ui://ext-app/mcp-app.html'),
        },
      }
    : assessConfinedMcpApp(descriptor, { bridgeGranted: true, scope });
  const title = String(
    descriptor?.title || descriptor?.name || extAppMeta?.name_zh || scope?.tool_name || tr(doc, 'MCP 交互组件', 'MCP App'),
  ).trim();

  // Path 2: Granted, but unsupported or policy-blocked -> honest fallback card (zero iframe!)
  if (!assessment.compatible) {
    const fallbackWrap = createEl(doc, 'div', 'plugin-app-container is-fallback', {
      'data-plugin-app-container': 'true',
      'data-plugin-app-mode': 'fallback',
      'data-plugin-app-state': 'fallback',
      'data-plugin-app-runnable': 'false',
      'data-fallback-reason': assessment.reason_code,
    });
    fallbackWrap.innerHTML = renderMcpAppFallbackCard(descriptor, assessment, { ...ctx, doc });
    hostEl?.append?.(fallbackWrap);
    return {
      mode: 'fallback',
      assessment,
      element: fallbackWrap,
      iframe: null,
      bridge: null,
      close() { fallbackWrap.remove?.(); },
      revoke() { fallbackWrap.remove?.(); },
      dispose() { fallbackWrap.remove?.(); },
    };
  }

  // Path 3: Valid confined `v17p-mcp-app/1` interactive view
  const boundScope = {
    ...assessment.scope,
    resource_uri: assessment.resource_uri,
  };
  const resource = descriptor?.resource && typeof descriptor.resource === 'object' ? descriptor.resource : descriptor;
  const htmlContent = typeof resource?.text === 'string' ? resource.text : (descriptor?.html || '');
  const cssContent = typeof resource?.css === 'string' ? resource.css : (descriptor?.css || '');
  const jsContent = typeof resource?.js === 'string' ? resource.js : (descriptor?.js || '');

  const rawHeight = Number(descriptor?.height);
  const initialHeight = Number.isFinite(rawHeight) ? Math.max(120, Math.min(640, Math.round(rawHeight))) : 280;

  let collapsed = false;
  let currentState = 'initializing';

  const card = createEl(doc, 'section', 'gu-app-card plugin-app-container', {
    'data-gu-app': 'true',
    'data-plugin-app-container': 'true',
    'data-plugin-app-mode': 'confined',
    'data-plugin-app-state': currentState,
    'data-plugin-app-runnable': 'true',
    'data-session-id': boundScope.session_id,
    'data-run-id': boundScope.run_id,
    'data-plugin-id': boundScope.plugin_id,
    'data-server-id': boundScope.server_id,
    'data-tool-name': boundScope.tool_name,
    'data-generation': String(boundScope.generation),
    'data-origin-uri': assessment.resource_uri,
  });

  // Attribution Header
  const header = createEl(doc, 'header', 'gu-art-head plugin-app-header', {
    'data-plugin-app-header': 'true',
  });
  const kindPill = createEl(doc, 'span', 'gu-art-kind plugin-app-kind', {
    'data-category': 'app',
    'aria-hidden': 'true',
  });
  kindPill.textContent = 'MCP APP';

  const titleWrap = createEl(doc, 'div', 'gu-art-title-wrap plugin-app-title-wrap');
  const titleStrong = createEl(doc, 'strong', 'gu-art-name plugin-app-title', { title });
  titleStrong.textContent = title;

  const metaRow = createEl(doc, 'div', 'gu-art-meta plugin-app-attribution', {
    'data-plugin-app-attribution': 'true',
  });
  const pluginLabel = boundScope.version
    ? `${boundScope.plugin_id}@${boundScope.version}`
    : boundScope.plugin_id;
  const pluginChip = createEl(doc, 'span', 'gu-art-chip gu-art-chip-mono plugin-app-chip', {
    'data-plugin-attribution': pluginLabel,
  });
  pluginChip.textContent = pluginLabel;

  const toolChip = createEl(doc, 'span', 'gu-art-chip gu-art-chip-mono plugin-app-chip', {
    'data-tool-attribution': `${boundScope.server_id}:${boundScope.tool_name}`,
  });
  toolChip.textContent = `${boundScope.server_id} · ${boundScope.tool_name}`;

  const originChip = createEl(doc, 'span', 'gu-art-chip gu-art-chip-mono plugin-app-chip', {
    'data-origin-attribution': assessment.resource_uri,
  });
  originChip.textContent = assessment.resource_uri;

  const sandboxChip = createEl(doc, 'span', 'gu-art-chip plugin-app-chip', {
    'data-sandbox-attribution': 'allow-scripts',
  });
  sandboxChip.textContent = isStandardExtApp
    ? tr(doc, `ext-apps/${EXT_APPS_SDK_VERSION} · MGRS 受控沙箱`, `ext-apps/${EXT_APPS_SDK_VERSION} · MGRS confined`)
    : tr(doc, '受限沙箱 · 无宿主凭据', 'sandbox=allow-scripts · isolated');

  const technicalDetails = createEl(doc, 'details', 'plugin-app-technical-details', {
    'data-plugin-technical-details': 'true',
  });
  const technicalSummary = createEl(doc, 'summary', 'plugin-app-technical-summary');
  technicalSummary.textContent = tr(doc, '技术详情', 'Technical details');
  const technicalMeta = createEl(doc, 'div', 'gu-art-meta plugin-app-technical-meta');
  technicalMeta.append(pluginChip, toolChip, originChip, sandboxChip);
  technicalDetails.append(technicalSummary, technicalMeta);
  if (extAppMeta?.is_demo_dataset || extAppMeta?.data_nature === 'demo_dataset') {
    const demoChip = createEl(doc, 'span', 'gu-art-chip plugin-app-chip plugin-app-chip-demo', {
      'data-demo-dataset-disclosure': 'true',
      title: String(extAppMeta.data_disclaimer_zh || ''),
    });
    demoChip.textContent = tr(doc, '演示数据 · 非真实业务数据', 'Demo data · Non-production');
    metaRow.append(demoChip);
  } else if (extAppMeta?.data_disclaimer_zh) {
    const dataChip = createEl(doc, 'span', 'gu-art-chip plugin-app-chip', {
      'data-data-nature': String(extAppMeta.data_nature || 'live_local'),
    });
    dataChip.textContent = tr(doc, extAppMeta.data_disclaimer_zh, extAppMeta.data_disclaimer_en || extAppMeta.data_disclaimer_zh);
    metaRow.append(dataChip);
  }
  titleWrap.append(titleStrong, metaRow, technicalDetails);

  // Badges & Explicit Controls
  const controlsWrap = createEl(doc, 'div', 'gu-gh-badges plugin-app-controls', {
    'data-plugin-app-controls': 'true',
  });
  const statusBadge = createEl(doc, 'span', 'gu-art-badge plugin-app-badge', {
    'data-plugin-app-badge': 'true',
    'data-tone': 'neutral',
    role: 'status',
    'aria-live': 'polite',
  });

  const fullscreenBtn = isStandardExtApp
    ? createEl(doc, 'button', 'gu-art-btn gu-art-btn-sm plugin-app-btn', {
        type: 'button',
        'data-plugin-app-act': 'fullscreen',
        'aria-pressed': 'false',
      })
    : null;
  if (fullscreenBtn) fullscreenBtn.textContent = tr(doc, '全屏', 'Fullscreen');

  const toggleBtn = createEl(doc, 'button', 'gu-art-btn gu-art-btn-sm plugin-app-btn', {
    type: 'button',
    'data-plugin-app-act': 'toggle',
    'aria-expanded': 'true',
  });
  toggleBtn.textContent = tr(doc, '收起', 'Collapse');

  const revokeBtn = createEl(doc, 'button', 'gu-art-btn gu-art-btn-sm plugin-app-btn plugin-app-btn-danger', {
    type: 'button',
    'data-plugin-app-act': 'revoke',
  });
  revokeBtn.textContent = tr(doc, '撤销授权', 'Revoke');

  const closeBtn = createEl(doc, 'button', 'gu-art-btn gu-art-btn-sm plugin-app-btn', {
    type: 'button',
    'data-plugin-app-act': 'close',
  });
  closeBtn.textContent = tr(doc, '关闭', 'Close');

  if (fullscreenBtn) controlsWrap.append(statusBadge, fullscreenBtn, toggleBtn, revokeBtn, closeBtn);
  else controlsWrap.append(statusBadge, toggleBtn, revokeBtn, closeBtn);
  header.append(kindPill, titleWrap, controlsWrap);

  // Notice slot (hidden while active; displays clean closed/revoked/error notice)
  const noticeEl = createEl(doc, 'p', 'gu-art-note plugin-app-notice', {
    'data-plugin-app-notice': 'true',
    role: 'status',
    hidden: true,
  });

  // Confined Iframe Stage
  const stageEl = createEl(doc, 'div', 'gu-app-stage plugin-app-stage', {
    'data-app-stage': 'true',
    'data-plugin-app-stage': 'true',
  });
  const iframe = createEl(doc, 'iframe', 'gu-app gu-art-app-frame plugin-app-iframe', {
    title,
    sandbox: 'allow-scripts',
    referrerpolicy: 'no-referrer',
    style: `height:${initialHeight}px`,
  });

  function syncStatusUi(nextState, detail = {}) {
    currentState = nextState;
    card.setAttribute('data-plugin-app-state', nextState);
    const meta = statusMetaForState(nextState, doc);
    statusBadge.setAttribute('data-tone', meta.tone);
    if (typeof statusBadge.replaceChildren === 'function') statusBadge.replaceChildren();
    else statusBadge.innerHTML = '';

    if (meta.spinning) {
      const sp = createEl(doc, 'span', 'plugin-app-spinner', { 'aria-hidden': 'true' });
      statusBadge.append(sp);
    }
    const labelSpan = createEl(doc, 'span', 'plugin-app-badge-label');
    labelSpan.textContent = meta.label;
    statusBadge.append(labelSpan);

    if (nextState === 'revoked' || nextState === 'disposed') {
      card.setAttribute('data-plugin-app-runnable', 'false');
      // Immediately detach confined iframe from DOM to halt guest script execution
      iframe.remove?.();
      stageEl.hidden = true;
      toggleBtn.disabled = true;
      toggleBtn.setAttribute('disabled', '');
      if (fullscreenBtn) {
        fullscreenBtn.disabled = true;
        fullscreenBtn.setAttribute('disabled', '');
        card.classList?.remove?.('is-fullscreen');
      }
      revokeBtn.disabled = true;
      revokeBtn.setAttribute('disabled', '');
      closeBtn.disabled = true;
      closeBtn.setAttribute('disabled', '');

      const isRevoked = nextState === 'revoked';
      noticeEl.className = isRevoked
        ? 'gu-art-note gu-art-error plugin-app-notice'
        : 'gu-art-note plugin-app-notice';
      noticeEl.setAttribute('data-notice-kind', isRevoked ? 'revoked' : 'closed');
      noticeEl.textContent = isRevoked
        ? tr(
            doc,
            `已撤销该插件交互授权${detail.reason ? `（${sanitizeBridgeMessage(detail.reason)}）` : ''}。该应用已停止运行。`,
            `Capability grant revoked${detail.reason ? ` (${sanitizeBridgeMessage(detail.reason)})` : ''}. This app has stopped.`,
          )
        : tr(
            doc,
            '此应用已关闭。',
            'This app is closed.',
          );
      noticeEl.hidden = false;
      noticeEl.removeAttribute?.('hidden');
    } else if (nextState === 'error' && detail?.error?.message) {
      noticeEl.className = 'gu-art-note gu-art-error plugin-app-notice';
      noticeEl.setAttribute('data-notice-kind', 'error');
      noticeEl.textContent = sanitizeBridgeMessage(detail.error.message);
      noticeEl.hidden = false;
      noticeEl.removeAttribute?.('hidden');
    } else if (nextState === 'ready') {
      noticeEl.hidden = true;
      noticeEl.setAttribute?.('hidden', '');
    }
  }

  if (isStandardExtApp) {
    card.setAttribute('data-plugin-app-mode', 'ext_app_bridge');
    card.setAttribute('data-ext-app-protocol', 'ext-apps/2.0');
  }

  let isFullscreen = false;
  function applyDisplayMode(nextMode) {
    isFullscreen = nextMode === 'fullscreen';
    card.classList?.toggle?.('is-fullscreen', isFullscreen);
    if (fullscreenBtn) {
      fullscreenBtn.setAttribute('aria-pressed', isFullscreen ? 'true' : 'false');
      fullscreenBtn.textContent = isFullscreen ? tr(doc, '退出全屏', 'Exit Fullscreen') : tr(doc, '全屏', 'Fullscreen');
    }
  }

  stageEl.append(iframe);
  card.append(header, noticeEl, stageEl);
  hostEl?.append?.(card);

  // Publish the initial state before either bridge can report a newer state.
  syncStatusUi('initializing');

  // The standard SDK needs a window as its transport target. The confined
  // bridge can bind first and must boot a synthetic guest with its actual srcdoc.
  if (isStandardExtApp && !iframe.contentWindow && typeof createContentWindow === 'function') {
    iframe.contentWindow = createContentWindow(iframe, '');
  }

  const bridge = isStandardExtApp
    ? mountStandardMcpAppBridge({
        iframe,
        win,
        doc,
        ctx,
        scope: boundScope,
        toolInput,
        toolResult,
        resource,
        callbacks: {
          onStateChange: info => {
            if (info?.state) syncStatusUi(info.state, info);
          },
          onDisplayModeChange: applyDisplayMode,
        },
      })
    : createMcpAppBridge({
        scope: boundScope,
        iframe,
        win,
        ctx,
        brokerEndpoint,
        onActivityEvent: ev => {
          activityBridge?.consume?.(ev);
        },
        onStateChange: info => {
          if (info?.state) syncStatusUi(info.state, info);
        },
      });

  if (!isStandardExtApp) {
    const srcdoc = bridge.buildSrcdoc({
      html: htmlContent,
      css: cssContent,
      js: jsContent,
      resourceUri: assessment.resource_uri,
      doc,
    });
    iframe.setAttribute('srcdoc', srcdoc);
    if (!iframe.contentWindow && typeof createContentWindow === 'function') {
      iframe.contentWindow = createContentWindow(iframe, srcdoc);
    }
  }

  const onFullscreenClick = ev => {
    ev?.preventDefault?.();
    if (bridge.disposed || bridge.revoked || !isStandardExtApp) return;
    void bridge.setDisplayMode?.(isFullscreen ? 'inline' : 'fullscreen');
  };

  const onToggleClick = ev => {
    ev?.preventDefault?.();
    if (bridge.disposed || bridge.revoked) return;
    collapsed = !collapsed;
    stageEl.hidden = collapsed;
    if (collapsed) stageEl.setAttribute?.('hidden', '');
    else stageEl.removeAttribute?.('hidden');
    toggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    toggleBtn.textContent = collapsed ? tr(doc, '展开', 'Expand') : tr(doc, '收起', 'Collapse');
  };

  const performClose = (reason = 'user_closed') => {
    if (bridge.disposed) return;
    bridge.dispose(reason);
    onClose?.({ scope: boundScope, reason });
  };

  const performRevoke = async (reason = 'user_revoked') => {
    if (!bridge.revoked) {
      bridge.revoke(reason);
      activityBridge?.revokePlugin?.(boundScope.plugin_id, {
        sessionId: boundScope.session_id,
        reason,
      });
    }
    if (typeof onRevoke === 'function') {
      await onRevoke({ scope: boundScope, reason });
    } else if (typeof ctx?.http === 'function' && isSafeApiUrl(revokeEndpoint)) {
      try {
        await ctx.http(revokeEndpoint, {
          method: 'POST',
          body: {
            plugin_id: boundScope.plugin_id,
            server_id: boundScope.server_id,
            tool_name: boundScope.tool_name,
            session_id: boundScope.session_id,
            run_id: boundScope.run_id,
            generation: boundScope.generation,
            reason,
          },
        });
        revokeBtn.disabled = true;
        revokeBtn.setAttribute('disabled', '');
        revokeBtn.textContent = tr(doc, '撤销授权', 'Revoke');
        noticeEl.className = 'gu-art-note gu-art-error plugin-app-notice';
        noticeEl.setAttribute('role', 'status');
        noticeEl.setAttribute('data-notice-kind', 'revoked');
        noticeEl.removeAttribute?.('data-revoke-failed');
        noticeEl.textContent = tr(
          doc,
          `已撤销该插件交互授权${reason ? `（${sanitizeBridgeMessage(reason)}）` : ''}。该应用已停止运行。`,
          `Capability grant revoked${reason ? ` (${sanitizeBridgeMessage(reason)})` : ''}. This app has stopped.`,
        );
        noticeEl.hidden = false;
        noticeEl.removeAttribute?.('hidden');
      } catch {
        // Local bridge revocation remains fail-closed even if backend revoke endpoint fails.
        const warningText = tr(
          doc,
          '本地运行已停止，但服务端授权撤销失败，请重试撤销授权。',
          'Local app stopped, but server-side grant revocation failed. Please retry revoking.',
        );
        noticeEl.className = 'gu-art-note gu-art-error plugin-app-notice plugin-app-revoke-warning';
        noticeEl.setAttribute('role', 'alert');
        noticeEl.setAttribute('data-notice-kind', 'revoked');
        noticeEl.setAttribute('data-revoke-failed', 'true');
        noticeEl.textContent = warningText;
        noticeEl.hidden = false;
        noticeEl.removeAttribute?.('hidden');
        revokeBtn.disabled = false;
        revokeBtn.removeAttribute?.('disabled');
        revokeBtn.textContent = tr(doc, '重试撤销授权', 'Retry Revoke');
        ctx?.ui?.toast?.(warningText);
      }
    }
  };

  const onCloseClick = ev => {
    ev?.preventDefault?.();
    performClose('user_closed');
  };

  const onRevokeClick = ev => {
    ev?.preventDefault?.();
    void performRevoke('user_revoked');
  };

  if (fullscreenBtn) fullscreenBtn.addEventListener('click', onFullscreenClick);
  toggleBtn.addEventListener('click', onToggleClick);
  closeBtn.addEventListener('click', onCloseClick);
  revokeBtn.addEventListener('click', onRevokeClick);

  return {
    mode: isStandardExtApp ? 'ext_app_bridge' : 'confined',
    assessment,
    element: card,
    iframe,
    bridge,
    get state() { return currentState; },
    close: performClose,
    revoke: performRevoke,
    dispose(reason = 'container_disposed') {
      if (fullscreenBtn) fullscreenBtn.removeEventListener('click', onFullscreenClick);
      toggleBtn.removeEventListener('click', onToggleClick);
      closeBtn.removeEventListener('click', onCloseClick);
      revokeBtn.removeEventListener('click', onRevokeClick);
      if (!bridge.disposed) {
        bridge.dispose(reason);
      }
    },
  };
}
