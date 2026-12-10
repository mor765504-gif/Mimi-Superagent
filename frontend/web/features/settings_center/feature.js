// VNext18 Settings Center Controller (Spec 01-08).
import { language, mapUserError } from '../../shared/i18n.js';
import { createBrowserPort, drainPointerEvents } from '../../shared/browser_runtime/port.js';
import { mountBrowser } from '../../shared/browser_runtime/preview.js';
import { renderSettingsCenterHTML } from './render.js';
import {
  PERSONALIZATION_SLOT_ID,
  createSettingsCenterState,
} from './state.js';

let personalizationMountHook = null;

const cloudPath = envId => `/api/features/desktop_target/cloud/${encodeURIComponent(envId)}`;

async function loadRuntimeMetrics(ctx, state, envId) {
  const env = state.environments?.environments?.find(item => item.env_id === envId);
  if (!env?.install_job_id) return;
  state.environments.runtimeMetrics ??= {};
  try {
    const res = await ctx.http(cloudPath(envId) + '/status');
    state.environments.runtimeMetrics[envId] = res.metrics;
  } catch {
    delete state.environments.runtimeMetrics[envId];
  }
}

export function registerPersonalizationMountHook(hookFn) {
  personalizationMountHook = typeof hookFn === 'function' ? hookFn : null;
  return () => {
    if (personalizationMountHook === hookFn) personalizationMountHook = null;
  };
}

export function mountPersonalizationSlot(ctx, rootEl) {
  if (!rootEl || typeof rootEl.querySelector !== 'function') return null;
  const slot = rootEl.querySelector(`[data-settings-slot="${PERSONALIZATION_SLOT_ID}"]`);
  if (!slot || typeof personalizationMountHook !== 'function') return null;
  return personalizationMountHook(ctx, slot);
}

export function ensureSettingsStylesheet(doc) {
  if (!doc || !doc.head || typeof doc.createElement !== 'function') return;
  if (doc.querySelector?.('link[data-settings-center-css]')) return;
  const link = doc.createElement('link');
  link.rel = 'stylesheet';
  link.href = '/web/features/settings_center/settings.css';
  if (link.dataset) link.dataset.settingsCenterCss = 'true';
  link.setAttribute?.('data-settings-center-css', 'true');
  doc.head.appendChild?.(link);
}

function isRouteUnavailable(err) {
  const status = Number(err?.status || 0);
  const code = String(err?.code || '').toUpperCase();
  return status === 404 || status === 501 || status === 503 || code === 'INVALID_API_RESPONSE' || code === 'NETWORK_ERROR';
}

function detectClientSurface(doc) {
  const plat = String(doc?.defaultView?.__mimiHost?.platform || doc?.documentElement?.dataset?.mimiPlatform || '').toLowerCase();
  if (plat.includes('ios')) return 'ios_native';
  if (plat.includes('macos')) return 'macos_native';
  return 'desktop_web';
}

function applySnapshot(state, data) {
  if (!data || typeof data !== 'object') return;
  if (data.identities && typeof data.identities === 'object') state.identities = data.identities;
  if (data.providers && typeof data.providers === 'object') {
    state.providers = {
      ...state.providers,
      ...data.providers,
    };
  }
  if (data.model_roles && typeof data.model_roles === 'object') {
    state.modelRoles = {
      ...state.modelRoles,
      ...data.model_roles,
    };
  }
  if (data.environments && typeof data.environments === 'object') {
    state.environments = {
      ...state.environments,
      ...data.environments,
    };
  }
  if (data.sync && typeof data.sync === 'object') state.sync = data.sync;
  if (data.usage_stats && typeof data.usage_stats === 'object') state.usageStats = data.usage_stats;
  state.loaded = true;
}

export async function refreshUsageStats(ctx, state, rerender) {
  try {
    const inc = state.usageIncludeExternal === false ? 'false' : 'true';
    const stats = await ctx.http(`/api/features/usage/stats?include_external=${inc}`);
    if (stats && typeof stats === 'object') {
      state.usageStats = stats;
      rerender?.();
    }
  } catch {
    // Usage stats endpoint optional when running purely standalone fixture mode.
  }
}

export async function refreshSettingsCenterState(ctx, state, rerender) {
  if (state.loading) return;
  state.loading = true;
  try {
    const data = await ctx.http('/api/features/settings_ia');
    applySnapshot(state, data);
    if (!data?.usage_stats || state.usageIncludeExternal === false) {
      await refreshUsageStats(ctx, state);
    }
    await loadRuntimeMetrics(ctx, state, state.environments.active_environment_id);
    state.error = null;
  } catch (err) {
    if (!isRouteUnavailable(err)) {
      state.error = err?.message || err?.code || 'SETTINGS_LOAD_FAILED';
    }
  } finally {
    state.loading = false;
    rerender?.();
  }
}

function readFormFields(form) {
  const values = {};
  if (!form || typeof form.querySelectorAll !== 'function') return values;
  for (const el of form.querySelectorAll('input, select, textarea')) {
    const name = el.name || el.getAttribute?.('name');
    if (!name) continue;
    values[name] = el.value ?? '';
  }
  return values;
}

function findProviderMeta(state, pid) {
  if (!pid) return null;
  const byGroup = state?.providers?.catalog_by_group || {};
  for (const grp of ['connected', 'subscriptions', 'api_providers', 'custom_local']) {
    const found = (byGroup[grp] || []).find(p => p.provider_id === pid);
    if (found) return found;
  }
  return (state?.providers?.connected_providers || []).find(p => p.provider_id === pid) || null;
}

function localizeRouteError(err, state, en) {
  const raw = String(err?.message || err?.code || 'PROVIDER_NOT_READY');
  const details = err?.details || {};
  const roleNames = {
    coordinator: en ? 'Coordinator' : '主对话模型',
    auxiliary: en ? 'Auxiliary' : '辅助模型',
    worker: en ? 'Worker' : 'Worker 模型',
  };
  if (err?.code === 'PROVIDER_NOT_READY' || /not connected or ready/i.test(raw)) {
    const rid = details.role_id || '';
    const pid = details.provider_id || '';
    const prov = findProviderMeta(state, pid);
    const pName = prov ? (en ? (prov.en_name || prov.display_name || pid) : (prov.zh_name || prov.display_name || pid)) : pid;
    const rName = roleNames[rid] || rid;
    if (pName && rName) {
      return en
        ? `Provider "${pName}" assigned to ${rName} is not connected yet. Connect it in Model Providers first.`
        : `「${rName}」所选供应商「${pName}」尚未连接或未就绪，请先在「模型供应商」中完成接入。`;
    }
    return en
      ? 'Assigned model provider is not connected yet. Connect it in Model Providers first.'
      : '所选模型供应商尚未连接或未就绪，请先在「模型供应商」中完成接入。';
  }
  return mapUserError(err, { lang: en ? 'en' : 'zh' });
}

export function bindSettingsCenterActions(rootEl, ctx, state, rerender) {
  const scope = () => rootEl || ctx.root?.ownerDocument || globalThis.document;
  let viewport = null;
  let disposeViewport = null;
  let viewportRequest = 0;
  const syncViewport = () => {
    const host = scope()?.querySelector?.('[data-sc-wpe-viewport]');
    if (viewport === host) return;
    disposeViewport?.();
    viewport = host;
    disposeViewport = null;
    const desktop = state.environments.activeDesktop;
    if (!host || !desktop?.supported) return;
    const { env_id, session_id, lease_id } = desktop;
    const port = createBrowserPort((path, options) => {
      const operation = path.replace('/api/features/browser_runtime/', '').replace('/', '-');
      return ctx.http(cloudPath(env_id) + '/browser/' + operation, {
        ...options,
        body: { session_id, lease_id, body: options.body },
      });
    }, session_id);
    // This port exposes the existing generation-fenced WPE capture and control
    // endpoints. Its signalling and input stay within the paired SSH boundary.
    port.subscribePointer = (handle, generation, options) => {
      void drainPointerEvents((seq, signal) => port.pointerEvents(handle, generation, seq, signal),
        { ...options, pollMs: 800 });
    };
    delete port.pointer;
    disposeViewport = mountBrowser(host, {
      port,
      pointerOptions: desktop.transport === 'selkies-webrtc' ? {} : { disableWebRTC: true },
    });
    void disposeViewport.open();
  };
  const Observer = rootEl?.ownerDocument?.defaultView?.MutationObserver;
  const observer = Observer && new Observer(syncViewport);
  observer?.observe(rootEl, { childList: true, subtree: true });
  const notifyError = err => {
    const doc = ctx.root?.ownerDocument || globalThis.document;
    const msg = mapUserError(err, { lang: language(doc) });
    ctx.ui?.toast?.(msg);
  };
  const notifyInfo = (zh, en) => {
    const doc = ctx.root?.ownerDocument || globalThis.document;
    ctx.ui?.toast?.(language(doc) === 'en' ? en : zh);
  };

  const executeConfirmedAction = async dialog => {
    if (!dialog) return;
    const { action, targetId } = dialog;
    state.confirmDialog = null;
    rerender?.();
    if (action === 'remove_provider') {
      const res = await ctx.http(`/api/features/providers/${encodeURIComponent(targetId)}/disconnect`, { method: 'POST', body: {} });
      if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
      if (state.providers?.probeResults) delete state.providers.probeResults[targetId];
      await refreshSettingsCenterState(ctx, state, rerender);
      notifyInfo('已断开模型供应商', 'Provider disconnected');
    } else if (action === 'rollback_cloud_install') {
      await ctx.http(`/api/features/environments/cloud/${encodeURIComponent(targetId)}/rollback`, { method: 'POST', body: {} });
      await refreshSettingsCenterState(ctx, state, rerender);
      notifyInfo('已回滚云电脑安装', 'Cloud PC install rolled back');
    } else if (action === 'remove_environment') {
      await ctx.http(`/api/features/environments/cloud/${encodeURIComponent(targetId)}/remove`, { method: 'POST', body: {} });
      await refreshSettingsCenterState(ctx, state, rerender);
      notifyInfo('已移除云电脑', 'Cloud PC removed');
    } else if (action === 'revoke_device') {
      await ctx.http(`/api/features/environments/devices/${encodeURIComponent(targetId)}/revoke`, { method: 'POST', body: { reason: 'user_revoked' } });
      await refreshSettingsCenterState(ctx, state, rerender);
      notifyInfo('已撤销设备授权', 'Device revoked');
    }
  };

  const persistModelRoles = async ({ showToast = true } = {}) => {
    const container = scope();
    const rolesPayload = {};
    for (const rid of ['coordinator', 'auxiliary', 'worker']) {
      const provEl = container?.querySelector?.(`[data-sc-role-provider="${rid}"]`);
      const modEl = container?.querySelector?.(`[data-sc-role-model="${rid}"]`);
      const effortEl = container?.querySelector?.(`[data-sc-role-effort="${rid}"]`);
      const fbProvEl = container?.querySelector?.(`[data-sc-role-fallback-provider="${rid}"]`);
      const fbModEl = container?.querySelector?.(`[data-sc-role-fallback-model="${rid}"]`);
      const draft = state.modelRoles?.drafts?.[rid] || {};
      const cur = { ...(state.modelRoles?.roles?.[rid] || {}), ...draft };
      const fbProv = fbProvEl ? (fbProvEl.value || null) : (cur.fallback_provider_id || null);
      const fbMod = fbModEl ? (fbModEl.value.trim() || null) : (cur.fallback_model_id || null);
      rolesPayload[rid] = {
        provider_id: provEl ? provEl.value : cur.provider_id,
        model_id: modEl ? modEl.value.trim() : cur.model_id,
        fallback_provider_id: fbProv,
        fallback_model_id: fbProv ? fbMod : null,
        reasoning_effort: effortEl ? (effortEl.value || 'medium') : (cur.reasoning_effort || 'medium'),
      };
    }
    let res;
    try {
      res = await ctx.http('/api/features/model_roles', {
        method: 'PATCH',
        body: { expected_version: state.modelRoles?.version, roles: rolesPayload },
      });
    } catch (err) {
      if (Number(err?.status) === 409 || String(err?.code) === 'VERSION_CONFLICT') {
        const latest = err?.details?.version != null
          ? err.details
          : await ctx.http('/api/features/model_roles').catch(() => null);
        if (latest?.version != null) state.modelRoles.version = latest.version;
        res = await ctx.http('/api/features/model_roles', {
          method: 'PATCH',
          body: { expected_version: state.modelRoles?.version, roles: rolesPayload },
        });
      } else {
        throw err;
      }
    }
    state.modelRoles = { ...state.modelRoles, ...res, drafts: {}, routeError: null };
    const coord = state.modelRoles?.roles?.coordinator;
    if (coord?.provider_id && coord?.model_id) {
      ctx.emit?.('model_roles:changed', {
        role: 'coordinator',
        provider_id: coord.provider_id,
        model: coord.model_id,
        model_id: coord.model_id,
        version: state.modelRoles.version,
        roles: state.modelRoles.roles,
      });
    }
    rerender?.();
    if (showToast) notifyInfo('已保存模型分工配置', 'Model roles saved');
    return res;
  };

  const handleClick = async event => {
    const btn = event?.target?.closest?.('[data-sc-act]');
    if (!btn) return false;
    const act = btn.dataset?.scAct || btn.getAttribute?.('data-sc-act');
    if (!act) return false;
    if (act === 'save-provider') {
      const form = btn.closest?.('[data-sc-form="connect-provider"]');
      if (form) {
        if (typeof form.reportValidity === 'function' && !form.reportValidity()) {
          event?.preventDefault?.();
          return true;
        }
        event?.preventDefault?.();
        return handleSubmit({ target: form, preventDefault() {} });
      }
      return false;
    }
    if (String(btn.type || '').toLowerCase() === 'submit') return false;
    event?.preventDefault?.();

    try {
      if (act === 'nav-section') {
        state.activeSection = btn.dataset?.section || btn.getAttribute?.('data-section') || 'all';
        rerender?.();
        return true;
      }
      if (act === 'select-provider') {
        state.selectedProviderId = btn.dataset?.providerId || btn.getAttribute?.('data-provider-id') || null;
        state.providerFormProtocolOverride = null;
        state.formGeneration = (state.formGeneration || 0) + 1;
        rerender?.();
        const formEl = scope()?.querySelector?.('[data-sc-form="connect-provider"]');
        formEl?.scrollIntoView?.({ behavior: 'auto', block: 'start' });
        const focusTarget = formEl?.querySelector?.('input[name="api_key"], input[name="model_id"]');
        focusTarget?.focus?.({ preventScroll: true });
        return true;
      }
      if (act === 'clear-selected-provider') {
        state.selectedProviderId = null;
        state.providerFormProtocolOverride = null;
        state.formGeneration = (state.formGeneration || 0) + 1;
        rerender?.();
        return true;
      }
      if (act === 'reuse-codex') {
        const res = await ctx.http('/api/features/providers/codex/reuse', { method: 'POST', body: { probe_cli: true } });
        if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
        if (state.modelRoles?.drafts) delete state.modelRoles.drafts.coordinator;
        await refreshSettingsCenterState(ctx, state, rerender);
        const coord = state.modelRoles?.roles?.coordinator;
        if (coord?.provider_id && coord?.model_id) {
          ctx.emit?.('model_roles:changed', {
            role: 'coordinator',
            provider_id: coord.provider_id,
            model: coord.model_id,
            model_id: coord.model_id,
            version: state.modelRoles.version,
            roles: state.modelRoles.roles,
          });
        }
        const ready = Boolean(state.providers?.codex_auth?.ready);
        notifyInfo(
          ready ? '已刷新并复用本机 Codex 登录' : '未检测到有效的本机 Codex 登录，请先运行 codex login',
          ready ? 'Refreshed local Codex login reuse' : 'No active local Codex login found; run codex login first',
        );
        return true;
      }
      if (act === 'probe-provider') {
        const pid = btn.dataset?.providerId || btn.getAttribute?.('data-provider-id');
        if (!pid || state.providers.probingId === pid) return true;
        state.providers.probingId = pid;
        rerender?.();
        try {
          const res = await ctx.http(`/api/features/providers/${encodeURIComponent(pid)}/probe`, { method: 'POST', body: {} });
          const probe = res?.probe || { ok: false, status: 'probe_failed' };
          state.providers.lastProbe = probe;
          state.providers.probeResults = {
            ...(state.providers.probeResults || {}),
            [pid]: { ...probe, provider_id: pid },
          };
          if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
          if (probe.ok) {
            const count = Array.isArray(probe.discovered_models) ? probe.discovered_models.length : 0;
            notifyInfo(
              count > 0 ? `探测通过：已发现 ${count} 个可用模型` : '探测通过：凭据与端点状态正常',
              count > 0 ? `Probe passed: ${count} models discovered` : 'Probe passed: provider ready',
            );
          } else {
            const codeHint = probe.http_status ? ` (HTTP ${probe.http_status})` : '';
            notifyInfo(
              `探测未通过${codeHint}：请检查凭据或端点地址`,
              `Probe failed${codeHint}: check credentials or endpoint`,
            );
          }
        } catch (probeErr) {
          const doc = ctx.root?.ownerDocument || globalThis.document;
          const errText = mapUserError(probeErr, { lang: language(doc) });
          state.providers.probeResults = {
            ...(state.providers.probeResults || {}),
            [pid]: { ok: false, status: 'probe_failed', error: errText, provider_id: pid, probed_at: new Date().toISOString() },
          };
          notifyError(probeErr);
        } finally {
          state.providers.probingId = null;
          rerender?.();
        }
        return true;
      }
      if (act === 'confirm-disconnect-provider') {
        const pid = btn.dataset?.providerId || btn.getAttribute?.('data-provider-id');
        const label = btn.dataset?.label || btn.getAttribute?.('data-label') || pid;
        state.confirmDialog = {
          action: 'remove_provider',
          targetId: pid,
          zhTitle: `断开模型供应商「${label}」`,
          enTitle: `Disconnect Provider "${label}"`,
          zhBody: '将移除本地保存的密钥文件并停止使用该供应商进行模型路由。',
          enBody: 'Removes the local 0600 key file and stops routing roles through this provider.',
          zhConfirm: '确认断开',
          enConfirm: 'Disconnect',
        };
        rerender?.();
        return true;
      }
      if (act === 'pick-role-model') {
        const rid = btn.dataset?.roleId || btn.getAttribute?.('data-role-id');
        const mid = btn.dataset?.modelId || btn.getAttribute?.('data-model-id');
        if (rid && mid) {
          state.modelRoles.drafts ??= {};
          const cur = { ...(state.modelRoles.roles?.[rid] || {}), ...(state.modelRoles.drafts[rid] || {}) };
          state.modelRoles.drafts[rid] = { ...cur, model_id: mid };
          rerender?.();
        }
        return true;
      }
      if (act === 'save-model-roles') {
        await persistModelRoles({ showToast: true });
        return true;
      }
      if (act === 'resolve-role') {
        const rid = btn.dataset?.roleId || btn.getAttribute?.('data-role-id') || 'coordinator';
        const doc = ctx.root?.ownerDocument || globalThis.document;
        const en = language(doc) === 'en';
        try {
          if (state.modelRoles?.drafts && Object.keys(state.modelRoles.drafts).length > 0) {
            await persistModelRoles({ showToast: false });
          }
          const route = await ctx.http('/api/features/model_roles/resolve', {
            method: 'POST',
            body: { role_id: rid, allow_fallback: true },
          });
          state.modelRoles.lastResolvedRoute = route;
          state.modelRoles.routeError = null;
          notifyInfo(`路由验证通过：${route.provider_id} / ${route.model_id}`, `Route verified: ${route.provider_id} / ${route.model_id}`);
        } catch (err) {
          state.modelRoles.lastResolvedRoute = null;
          state.modelRoles.routeError = localizeRouteError(err, state, en);
          ctx.ui?.toast?.(state.modelRoles.routeError);
        }
        rerender?.();
        return true;
      }
      if (act === 'test-role-completion') {
        const rid = btn.dataset?.roleId || btn.getAttribute?.('data-role-id') || 'coordinator';
        if (state.modelRoles.testingRoleId === rid) return true;
        const doc = ctx.root?.ownerDocument || globalThis.document;
        const en = language(doc) === 'en';
        state.modelRoles.testingRoleId = rid;
        rerender?.();
        try {
          if (state.modelRoles?.drafts && Object.keys(state.modelRoles.drafts).length > 0) {
            await persistModelRoles({ showToast: false });
          }
          const res = await ctx.http('/api/features/model_roles/test-route', {
            method: 'POST',
            body: { role_id: rid, prompt: 'Reply OK', allow_fallback: true },
          });
          const route = res?.route || {};
          const text = res?.response?.output_text
            || res?.response?.choices?.[0]?.message?.content
            || res?.response?.content?.[0]?.text
            || res?.response?.candidates?.[0]?.content?.parts?.[0]?.text
            || 'OK';
          const snippet = String(text).trim().slice(0, 80);
          state.modelRoles.lastTestCompletion = {
            ok: true,
            role_id: rid,
            summary: en
              ? `${route.provider_id || ''} / ${route.model_id || ''} responded (HTTP ${res?.http_status || 200}): ${snippet}`
              : `${route.provider_id || ''} / ${route.model_id || ''} 响应正常（HTTP ${res?.http_status || 200}）：${snippet}`,
          };
          notifyInfo(`实测对话通过：${route.model_id || rid}`, `Live chat test passed: ${route.model_id || rid}`);
        } catch (err) {
          const httpStatus = err?.details?.http_status;
          const detail = err?.details?.error_detail || '';
          const routeProv = err?.details?.route?.provider_id || '';
          let summary;
          if (httpStatus === 401 && routeProv === 'openai-codex') {
            summary = en
              ? `HTTP 401: Codex OAuth token invalidated (${detail || 'expired'}). Run "codex login" in terminal, then click "Refresh Reuse" in Model Providers.`
              : `HTTP 401：Codex 登录令牌已失效（${detail || '请重新登录'}）。请在终端运行 codex login，再回「模型供应商」点击「刷新复用状态」。`;
          } else if (httpStatus === 401 || httpStatus === 403) {
            summary = en
              ? `HTTP ${httpStatus}: API key invalid or insufficient permission${detail ? ` (${detail})` : ''}.`
              : `HTTP ${httpStatus}：API Key 无效或权限不足${detail ? `（${detail}）` : ''}。`;
          } else if (httpStatus) {
            summary = en
              ? `Upstream HTTP ${httpStatus}${detail ? `: ${detail}` : ''}`
              : `上游返回 HTTP ${httpStatus}${detail ? `：${detail}` : ''}`;
          } else {
            summary = localizeRouteError(err, state, en);
          }
          state.modelRoles.lastTestCompletion = { ok: false, role_id: rid, summary };
          ctx.ui?.toast?.(summary);
        } finally {
          state.modelRoles.testingRoleId = null;
          rerender?.();
        }
        return true;
      }
      if (act === 'probe-local') {
        await ctx.http('/api/features/environments/local/probe', { method: 'POST', body: {} });
        await refreshSettingsCenterState(ctx, state, rerender);
        notifyInfo('已完成本机安全环境探测', 'Local security probe completed');
        return true;
      }
      if (act === 'set-active-env') {
        const eid = btn.dataset?.envId || btn.getAttribute?.('data-env-id');
        const res = await ctx.http('/api/features/environments/active', { method: 'POST', body: { env_id: eid } });
        await refreshSettingsCenterState(ctx, state, rerender);
        const activeEnv = (state.environments?.environments || []).find(item => item.env_id === eid) || res?.environment || null;
        ctx.emit?.('environments:selected', {
          env_id: res?.active_environment_id || eid,
          environment_id: res?.active_environment_id || eid,
          label: activeEnv?.label || eid,
          environment: activeEnv,
        });
        notifyInfo('已切换当前执行环境', 'Active execution environment switched');
        return true;
      }
      if (act === 'probe-cloud' || act === 'install-cloud' || act === 'start-cloud' || act === 'stop-cloud' || act === 'pair-cloud') {
        const eid = btn.dataset?.envId || btn.getAttribute?.('data-env-id');
        const op = act.replace('-cloud', '');
        const path = op === 'probe'
          ? `/api/features/environments/cloud/${encodeURIComponent(eid)}/probe`
          : cloudPath(eid) + '/' + op;
        await ctx.http(path, { method: 'POST', body: {} });
        await refreshSettingsCenterState(ctx, state, rerender);
        if (eid !== state.environments.active_environment_id) {
          await loadRuntimeMetrics(ctx, state, eid);
          rerender?.();
        }
        return true;
      }
      if (act === 'close-desktop') {
        viewportRequest += 1;
        state.environments.activeDesktop = null;
        rerender?.();
        syncViewport();
        return true;
      }
      if (act === 'open-desktop') {
        const eid = btn.dataset?.envId || btn.getAttribute?.('data-env-id');
        const request = ++viewportRequest;
        const desktop = await ctx.http(cloudPath(eid) + '/viewport');
        if (request !== viewportRequest) return true;
        const fullDesktopAvailable = Boolean(desktop?.full_desktop_available === true);
        const viewportKind = desktop?.viewport_kind || (fullDesktopAvailable ? 'linux_desktop' : 'wpe_browser_viewport');
        state.environments.activeDesktop = {
          ...desktop,
          viewport_kind: viewportKind,
          full_desktop_available: fullDesktopAvailable,
        };
        state.environments.runtimeMetrics ??= {};
        state.environments.runtimeMetrics[eid] = desktop.metrics;
        rerender?.();
        syncViewport();
        return true;
      }
      if (act === 'confirm-rollback-cloud' || act === 'confirm-remove-cloud') {
        const eid = btn.dataset?.envId || btn.getAttribute?.('data-env-id');
        const label = btn.dataset?.label || btn.getAttribute?.('data-label') || eid;
        const isRollback = act === 'confirm-rollback-cloud';
        state.confirmDialog = {
          action: isRollback ? 'rollback_cloud_install' : 'remove_environment',
          targetId: eid,
          zhTitle: isRollback ? `回滚云电脑安装「${label}」` : `移除云电脑「${label}」`,
          enTitle: isRollback ? `Rollback Cloud PC Install "${label}"` : `Remove Cloud PC "${label}"`,
          zhBody: isRollback
            ? '仅删除本次安装记录的 owned_paths，不触碰你的其他系统目录。'
            : '将从本地列表移除该云电脑配置，如有活动环境将自动切回本机。',
          enBody: isRollback
            ? 'Rolls back only recorded owned_paths from this install job.'
            : 'Removes this Cloud PC entry and switches active environment back to local if needed.',
          zhConfirm: isRollback ? '确认回滚' : '确认移除',
          enConfirm: isRollback ? 'Rollback' : 'Remove',
        };
        rerender?.();
        return true;
      }
      if (act === 'confirm-revoke-device') {
        const did = btn.dataset?.deviceId || btn.getAttribute?.('data-device-id');
        const label = btn.dataset?.label || btn.getAttribute?.('data-label') || did;
        state.confirmDialog = {
          action: 'revoke_device',
          targetId: did,
          zhTitle: `撤销已配对设备「${label}」`,
          enTitle: `Revoke Paired Device "${label}"`,
          zhBody: '撤销后该设备将立即失去远程执行与访问授权。',
          enBody: 'Revoking immediately invalidates this device pairing and remote access.',
          zhConfirm: '确认撤销',
          enConfirm: 'Revoke Device',
        };
        rerender?.();
        return true;
      }
      if (act === 'confirm-cancel') {
        state.confirmDialog = null;
        rerender?.();
        return true;
      }
      if (act === 'confirm-execute') {
        await executeConfirmedAction(state.confirmDialog);
        return true;
      }
      if (act === 'refresh-usage') {
        await refreshUsageStats(ctx, state, rerender);
        return true;
      }
      if (act === 'toggle-usage-external') {
        state.usageIncludeExternal = !(state.usageIncludeExternal !== false);
        await refreshUsageStats(ctx, state, rerender);
        return true;
      }
      if (act === 'sync-config') {
        const doc = ctx.root?.ownerDocument || globalThis.document;
        const ds = doc?.documentElement?.dataset || {};
        const res = await ctx.http('/api/features/settings_ia/sync', {
          method: 'POST',
          body: {
            expected_version: state.sync?.version,
            client_surface: detectClientSurface(doc),
            active_environment_id: state.environments?.active_environment_id || 'local',
            appearance: {
              theme_mode: ds.themeMode || 'system',
              color_theme: ds.colorTheme || 'mist-blue',
              presentation_mode: ds.presentationMode || 'normal',
              font_id: ctx.prototype?.get?.('FONT') || 'sys',
            },
          },
        });
        if (res?.sync) state.sync = res.sync;
        rerender?.();
        notifyInfo('已同步外观与环境配置', 'Settings synced');
        return true;
      }
    } catch (err) {
      notifyError(err);
      return true;
    }
    return false;
  };

  const handleSubmit = async event => {
    const form = event?.target?.closest?.('[data-sc-form]') || event?.target;
    const formKind = form?.dataset?.scForm || form?.getAttribute?.('data-sc-form');
    if (!formKind) return false;
    event?.preventDefault?.();

    try {
      const fields = readFormFields(form);
      if (formKind === 'connect-provider') {
        if (state.savingProvider) return true;
        state.savingProvider = true;
        rerender?.();
        try {
          const res = await ctx.http('/api/features/providers/connect', {
            method: 'POST',
            body: {
              provider_id: fields.provider_id,
              protocol: fields.protocol,
              base_url: fields.base_url,
              model_id: fields.model_id,
              api_key: fields.api_key || undefined,
              display_name: fields.display_name || undefined,
            },
          });
          if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
          state.selectedProviderId = null;
          state.providerFormProtocolOverride = null;
          state.formGeneration = (state.formGeneration || 0) + 1;
          await refreshSettingsCenterState(ctx, state, rerender);
          notifyInfo('已保存并连接模型供应商', 'Provider connected');
        } finally {
          state.savingProvider = false;
          rerender?.();
        }
        return true;
      }
      if (formKind === 'import-cloud') {
        await ctx.http('/api/features/environments/cloud/import', {
          method: 'POST',
          body: {
            host: fields.host,
            username: fields.username,
            port: Number(fields.port || 22),
            known_hosts_path: fields.known_hosts_path,
            ssh_identity_path: fields.ssh_identity_path || undefined,
            label: fields.label || undefined,
          },
        });
        state.formGeneration = (state.formGeneration || 0) + 1;
        await refreshSettingsCenterState(ctx, state, rerender);
        notifyInfo('已导入云电脑环境', 'Cloud PC imported');
        return true;
      }
    } catch (err) {
      notifyError(err);
      return true;
    }
    return false;
  };

  const ensureRoleDraft = rid => {
    state.modelRoles.drafts ??= {};
    if (!state.modelRoles.drafts[rid]) {
      state.modelRoles.drafts[rid] = { ...(state.modelRoles.roles?.[rid] || { role_id: rid }) };
    }
    return state.modelRoles.drafts[rid];
  };

  const handleChange = event => {
    const el = event?.target;
    if (!el || typeof el.getAttribute !== 'function') return false;

    const formEl = el.closest?.('[data-sc-form="connect-provider"]');
    if (formEl && (el.name === 'protocol' || el.getAttribute('name') === 'protocol')) {
      state.providerFormProtocolOverride = String(el.value || 'openai_chat');
      rerender?.();
      return true;
    }

    const roleProv = el.getAttribute('data-sc-role-provider');
    if (roleProv) {
      const nextPid = String(el.value || '').trim();
      const draft = ensureRoleDraft(roleProv);
      draft.provider_id = nextPid;
      const meta = findProviderMeta(state, nextPid);
      if (meta) {
        const knownModels = [
          ...(Array.isArray(meta.last_probe?.discovered_models) ? meta.last_probe.discovered_models : []),
          ...(Array.isArray(meta.models) ? meta.models : []),
          meta.default_model,
        ].filter(Boolean);
        if (!draft.model_id || (knownModels.length && !knownModels.includes(draft.model_id))) {
          draft.model_id = meta.default_model || knownModels[0] || '';
        }
      }
      rerender?.();
      return true;
    }

    const roleEffort = el.getAttribute('data-sc-role-effort');
    if (roleEffort) {
      const draft = ensureRoleDraft(roleEffort);
      draft.reasoning_effort = String(el.value || 'medium');
      rerender?.();
      return true;
    }

    const roleFbProv = el.getAttribute('data-sc-role-fallback-provider');
    if (roleFbProv) {
      const nextFbPid = String(el.value || '').trim() || null;
      const draft = ensureRoleDraft(roleFbProv);
      draft.fallback_provider_id = nextFbPid;
      if (!nextFbPid) {
        draft.fallback_model_id = null;
      } else {
        const meta = findProviderMeta(state, nextFbPid);
        draft.fallback_model_id = meta?.default_model || (Array.isArray(meta?.models) ? meta.models[0] : '') || '';
      }
      rerender?.();
      return true;
    }

    const roleMod = el.getAttribute('data-sc-role-model');
    if (roleMod) {
      const draft = ensureRoleDraft(roleMod);
      draft.model_id = String(el.value || '').trim();
      rerender?.();
      return true;
    }

    const roleFbMod = el.getAttribute('data-sc-role-fallback-model');
    if (roleFbMod) {
      const draft = ensureRoleDraft(roleFbMod);
      draft.fallback_model_id = String(el.value || '').trim() || null;
      return true;
    }

    return false;
  };

  const handleInput = event => {
    const el = event?.target;
    if (!el || typeof el.getAttribute !== 'function') return false;
    const roleMod = el.getAttribute('data-sc-role-model');
    if (roleMod) {
      const draft = ensureRoleDraft(roleMod);
      draft.model_id = String(el.value || '');
      return true;
    }
    const roleFbMod = el.getAttribute('data-sc-role-fallback-model');
    if (roleFbMod) {
      const draft = ensureRoleDraft(roleFbMod);
      draft.fallback_model_id = String(el.value || '') || null;
      return true;
    }
    return false;
  };

  return {
    handleClick,
    handleSubmit,
    handleChange,
    handleInput,
    dispose() {
      viewportRequest += 1;
      observer?.disconnect();
      disposeViewport?.();
    },
  };
}

export { renderSettingsCenterHTML, createSettingsCenterState, PERSONALIZATION_SLOT_ID };
