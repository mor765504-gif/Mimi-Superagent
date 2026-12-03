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
  state.loaded = true;
}

export async function refreshSettingsCenterState(ctx, state, rerender) {
  if (state.loading) return;
  state.loading = true;
  try {
    const data = await ctx.http('/api/features/settings_ia');
    applySnapshot(state, data);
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

  const executeConfirmedAction = async dialog => {
    if (!dialog) return;
    const { action, targetId } = dialog;
    state.confirmDialog = null;
    rerender?.();
    if (action === 'remove_provider') {
      const res = await ctx.http(`/api/features/providers/${encodeURIComponent(targetId)}/disconnect`, { method: 'POST', body: {} });
      if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
      await refreshSettingsCenterState(ctx, state, rerender);
    } else if (action === 'rollback_cloud_install') {
      await ctx.http(`/api/features/environments/cloud/${encodeURIComponent(targetId)}/rollback`, { method: 'POST', body: {} });
      await refreshSettingsCenterState(ctx, state, rerender);
    } else if (action === 'remove_environment') {
      await ctx.http(`/api/features/environments/cloud/${encodeURIComponent(targetId)}/remove`, { method: 'POST', body: {} });
      await refreshSettingsCenterState(ctx, state, rerender);
    } else if (action === 'revoke_device') {
      await ctx.http(`/api/features/environments/devices/${encodeURIComponent(targetId)}/revoke`, { method: 'POST', body: { reason: 'user_revoked' } });
      await refreshSettingsCenterState(ctx, state, rerender);
    }
  };

  const handleClick = async event => {
    const btn = event?.target?.closest?.('[data-sc-act]');
    if (!btn) return false;
    const act = btn.dataset?.scAct || btn.getAttribute?.('data-sc-act');
    if (!act) return false;
    event?.preventDefault?.();

    try {
      if (act === 'nav-section') {
        state.activeSection = btn.dataset?.section || btn.getAttribute?.('data-section') || 'all';
        rerender?.();
        return true;
      }
      if (act === 'select-provider') {
        state.selectedProviderId = btn.dataset?.providerId || btn.getAttribute?.('data-provider-id') || null;
        rerender?.();
        return true;
      }
      if (act === 'reuse-codex') {
        const res = await ctx.http('/api/features/providers/codex/reuse', { method: 'POST', body: { probe_cli: true } });
        if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
        await refreshSettingsCenterState(ctx, state, rerender);
        return true;
      }
      if (act === 'probe-provider') {
        const pid = btn.dataset?.providerId || btn.getAttribute?.('data-provider-id');
        const res = await ctx.http(`/api/features/providers/${encodeURIComponent(pid)}/probe`, { method: 'POST', body: {} });
        state.providers.lastProbe = res?.probe || null;
        if (res?.catalog) state.providers = { ...state.providers, ...res.catalog };
        rerender?.();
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
      if (act === 'save-model-roles') {
        const container = scope();
        const rolesPayload = {};
        for (const rid of ['coordinator', 'auxiliary', 'worker']) {
          const provEl = container?.querySelector?.(`[data-sc-role-provider="${rid}"]`);
          const modEl = container?.querySelector?.(`[data-sc-role-model="${rid}"]`);
          const effortEl = container?.querySelector?.(`[data-sc-role-effort="${rid}"]`);
          const fbProvEl = container?.querySelector?.(`[data-sc-role-fallback-provider="${rid}"]`);
          const fbModEl = container?.querySelector?.(`[data-sc-role-fallback-model="${rid}"]`);
          const cur = state.modelRoles?.roles?.[rid] || {};
          const fbProv = fbProvEl ? (fbProvEl.value || null) : (cur.fallback_provider_id || null);
          const fbMod = fbModEl ? (fbModEl.value.trim() || null) : (cur.fallback_model_id || null);
          rolesPayload[rid] = {
            provider_id: provEl ? provEl.value : cur.provider_id,
            model_id: modEl ? modEl.value : cur.model_id,
            fallback_provider_id: fbProv,
            fallback_model_id: fbProv ? fbMod : null,
            reasoning_effort: effortEl ? (effortEl.value || 'medium') : (cur.reasoning_effort || 'medium'),
          };
        }
        const res = await ctx.http('/api/features/model_roles', {
          method: 'PATCH',
          body: { expected_version: state.modelRoles?.version, roles: rolesPayload },
        });
        state.modelRoles = { ...state.modelRoles, ...res, routeError: null };
        rerender?.();
        return true;
      }
      if (act === 'resolve-role') {
        const rid = btn.dataset?.roleId || btn.getAttribute?.('data-role-id') || 'coordinator';
        try {
          const route = await ctx.http('/api/features/model_roles/resolve', {
            method: 'POST',
            body: { role_id: rid, allow_fallback: true },
          });
          state.modelRoles.lastResolvedRoute = route;
          state.modelRoles.routeError = null;
        } catch (err) {
          state.modelRoles.lastResolvedRoute = null;
          state.modelRoles.routeError = err?.message || err?.code || 'PROVIDER_NOT_READY';
        }
        rerender?.();
        return true;
      }
      if (act === 'probe-local') {
        await ctx.http('/api/features/environments/local/probe', { method: 'POST', body: {} });
        await refreshSettingsCenterState(ctx, state, rerender);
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
        await refreshSettingsCenterState(ctx, state, rerender);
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
        await refreshSettingsCenterState(ctx, state, rerender);
        return true;
      }
    } catch (err) {
      notifyError(err);
      return true;
    }
    return false;
  };

  return {
    handleClick,
    handleSubmit,
    dispose() {
      viewportRequest += 1;
      observer?.disconnect();
      disposeViewport?.();
    },
  };
}

export { renderSettingsCenterHTML, createSettingsCenterState, PERSONALIZATION_SLOT_ID };
