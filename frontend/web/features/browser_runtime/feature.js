import {enterpriseFeature} from '../../shell/enterprise.js';
import {sanitizeHandoffPayload} from '../../shared/browser_runtime/handoff.js';
import {language} from '../../shared/i18n.js';

const base = enterpriseFeature('browser_runtime');

function handoffLabel(record, doc) {
  const en = language(doc) === 'en';
  const statusMap = {
    waiting_user: en ? 'Waiting for you in the browser' : '等待你在浏览器中完成操作',
    resumed: en ? 'Resumed' : '已恢复执行',
    cancelled: en ? 'Cancelled' : '已取消接管',
  };
  const parts = [
    (record.browser_app === 'mimi_browser' || record.browser_app === 'ego_lite')
      ? 'Mimi Browser'
      : record.browser_app,
    record.reason?.toUpperCase?.() || 'LOGIN',
    record.target_url_origin || 'unknown-origin',
    statusMap[record.status] || record.status || 'UNKNOWN',
  ];
  if (record.environment_id) {
    parts.push(record.environment_id);
  }
  return parts.join(' · ');
}

function controlLabel(controlState, doc) {
  const en = language(doc) === 'en';
  const human = Boolean(controlState?.human_takeover_active || controlState?.control_owner === 'human');
  const text = human
    ? (en ? 'Browser control: Human takeover active (agent paused)' : '浏览器控制权：人工接管中（助手已暂停）')
    : (en ? 'Browser control: Agent active' : '浏览器控制权：助手控制中');
  return controlState?.environment_id ? `${text} · ${controlState.environment_id}` : text;
}

export default {
  id: 'browser_runtime',
  mount(ctx) {
    const baseCleanup = base.mount(ctx);
    const doc = ctx.root?.ownerDocument || globalThis.document;
    const handoffs = new Map();
    let controlState = null;
    let vncState = null;
    let vncDescriptor = null;
    let importState = null;
    let importPromptDismissed = false;
    let importFormOpen = false;
    let vncPending = false;
    let importFeedback = '';
    let vncFetchStarted = false;
    let disposed = false;

    const existing = doc?.defaultView?.ui26BrowserHandoff?.all?.();
    if (Array.isArray(existing)) {
      for (const item of existing) {
        try {
          const clean = sanitizeHandoffPayload(item);
          handoffs.set(clean.handoff_id, clean);
        } catch {}
      }
    }

    const paint = () => {
      if (disposed || !doc?.createElement) return;
      const host = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
      if (!host) return;
      let box = host.querySelector('[data-browser-handoff-status]');
      const records = [...handoffs.values()];
      if (!records.length && !controlState) {
        box?.remove?.();
        paintVncAndImport(host);
        return;
      }
      if (!box) {
        box = doc.createElement('div');
        box.dataset.browserHandoffStatus = '';
        box.setAttribute('role', 'status');
        host.prepend(box);
      }
      box.replaceChildren();
      if (controlState) {
        const badge = doc.createElement('p');
        badge.dataset.browserControlOwner = controlState.human_takeover_active ? 'human' : 'agent';
        if (controlState.environment_id) {
          badge.dataset.environmentId = controlState.environment_id;
        }
        badge.textContent = controlLabel(controlState, doc);
        box.append(badge);
      }
      for (const rec of records) {
        const p = doc.createElement('p');
        p.dataset.handoffId = rec.handoff_id;
        p.dataset.handoffStatus = rec.status;
        if (rec.environment_id) {
          p.dataset.environmentId = rec.environment_id;
        }
        p.textContent = handoffLabel(rec, doc);
        box.append(p);
      }
      paintVncAndImport(host);
    };

    const paintVncAndImport = host => {
      if (disposed || !doc?.createElement || !host) return;
      const en = language(doc) === 'en';
      const say = (zh, english) => (en ? english : zh);
      let vncPanel = host.querySelector('[data-browser-vnc-panel]');
      if (!vncState && !importState) {
        vncPanel?.remove?.();
        return;
      }
      if (!vncPanel) {
        vncPanel = doc.createElement('section');
        vncPanel.className = 'brw-vnc-panel';
        vncPanel.dataset.browserVncPanel = '';
        host.append(vncPanel);
      }
      vncPanel.replaceChildren();

      if (vncState) {
        const hdr = doc.createElement('div');
        hdr.className = 'brw-vnc-head';
        const label = doc.createElement('b');
        const takeover = Boolean(vncState.takeover_active);
        label.dataset.vncTakeoverActive = String(takeover);
        label.textContent = takeover
          ? say('人工接管中 · 助手输入已锁定', 'Human takeover active · Agent input locked')
          : say('助手控制中 · VM 只读观察', 'Agent active · VM read-only view');
        const toggleBtn = doc.createElement('button');
        toggleBtn.type = 'button';
        toggleBtn.className = takeover ? 'mini on' : 'mini';
        toggleBtn.dataset.act = 'vnc-toggle-takeover';
        toggleBtn.disabled = vncPending;
        toggleBtn.textContent = takeover ? say('交还秘秘', 'Release to Mimi') : say('人工接管', 'Take Over');
        toggleBtn.addEventListener('click', e => { e?.stopPropagation?.(); void toggleVncTakeover(!takeover); });
        hdr.append(label, toggleBtn);
        vncPanel.append(hdr);

        const viewNote = doc.createElement('p');
        viewNote.className = 'brw-vnc-note';
        viewNote.dataset.vncLiveState = vncDescriptor?.live ? 'live' : 'offline';
        viewNote.textContent = vncDescriptor?.live
          ? `${say('noVNC 桌面实时流已就绪', 'noVNC live desktop ready')} (${vncDescriptor.display || ':99'})`
          : say('Linux VM 桌面未运行（启动后可在此通过 noVNC 实时查看与接管）', 'Linux VM desktop offline (start VM for live noVNC viewing and takeover)');
        vncPanel.append(viewNote);
      }

      if (importState) {
        if (importState.needs_first_launch_prompt && !importPromptDismissed) {
          const banner = doc.createElement('div');
          banner.className = 'brw-import-banner';
          banner.dataset.profileImportBanner = '';
          const txt = doc.createElement('span');
          txt.textContent = say('首次启动 VM：可一次性迁入本机已授权站点的浏览器登录态（不做持续同步）。', 'First VM launch: migrate authorized browser site logins once (no continuous sync).');
          const acts = doc.createElement('div');
          acts.className = 'brw-import-acts';
          const openBtn = doc.createElement('button');
          openBtn.type = 'button';
          openBtn.className = 'mini on';
          openBtn.dataset.act = 'profile-import-open';
          openBtn.textContent = say('立即迁入', 'Import Now');
          openBtn.addEventListener('click', e => { e?.stopPropagation?.(); importFormOpen = true; paintVncAndImport(host); });
          const dimBtn = doc.createElement('button');
          dimBtn.type = 'button';
          dimBtn.className = 'mini';
          dimBtn.dataset.act = 'profile-import-dismiss';
          dimBtn.textContent = say('暂不', 'Later');
          dimBtn.addEventListener('click', e => { e?.stopPropagation?.(); importPromptDismissed = true; paintVncAndImport(host); });
          acts.append(openBtn, dimBtn);
          banner.append(txt, acts);
          vncPanel.append(banner);
        }

        const footer = doc.createElement('div');
        footer.className = 'brw-import-foot';
        const info = doc.createElement('span');
        info.textContent = importState.vm_profile_ready
          ? say(`已迁入站点：${(importState.last_import?.allowed_domains || []).join(', ') || '已就绪'}（仅手动触发）`, `Imported sites: ${(importState.last_import?.allowed_domains || []).join(', ') || 'Ready'} (manual only)`)
          : say('尚未迁入浏览器登录态', 'No browser logins imported yet');
        const reimportBtn = doc.createElement('button');
        reimportBtn.type = 'button';
        reimportBtn.className = 'mini';
        reimportBtn.dataset.act = 'profile-import-toggle';
        reimportBtn.textContent = importFormOpen ? say('收起迁入', 'Hide Import') : say('重新迁入浏览器登录态', 'Re-import Logins');
        reimportBtn.addEventListener('click', e => { e?.stopPropagation?.(); importFormOpen = !importFormOpen; paintVncAndImport(host); });
        footer.append(info, reimportBtn);
        vncPanel.append(footer);

        if (importFeedback) {
          const fb = doc.createElement('p');
          fb.className = 'brw-import-feedback';
          fb.textContent = importFeedback;
          vncPanel.append(fb);
        }

        if (importFormOpen) {
          const form = doc.createElement('form');
          form.className = 'brw-import-form';
          form.dataset.profileImportForm = '';
          const sel = doc.createElement('select');
          sel.name = 'source_browser';
          for (const bName of importState.supported_browsers || ['chrome', 'edge', 'brave']) {
            const opt = doc.createElement('option');
            opt.value = bName;
            opt.textContent = bName;
            sel.append(opt);
          }
          const domainsInput = doc.createElement('input');
          domainsInput.name = 'authorized_domains';
          domainsInput.required = true;
          domainsInput.placeholder = say('允许迁入的域名（逗号分隔，如 github.com, notion.so）', 'Authorized domains (comma-separated, e.g. github.com)');
          const submitBtn = doc.createElement('button');
          submitBtn.type = 'submit';
          submitBtn.className = 'mini on';
          submitBtn.textContent = say('确认按站点加密迁入 VM', 'Encrypt & Import Selected Sites');
          form.append(sel, domainsInput, submitBtn);
          form.addEventListener('submit', e => {
            e.preventDefault?.();
            const domains = String(domainsInput.value || '').split(',').map(s => s.trim()).filter(Boolean);
            if (!domains.length) return;
            void runProfileImport(sel.value, domains);
          });
          vncPanel.append(form);
        }
      }
    };

    const loadUnifiedBrowserStatus = () => {
      if (disposed || ctx.fixture || typeof ctx.http !== 'function' || vncFetchStarted) return;
      vncFetchStarted = true;
      void Promise.allSettled([
        ctx.http('/api/features/browser_runtime/vnc/status'),
        ctx.http('/api/features/browser_runtime/profile-import/status'),
      ]).then(([vncRes, impRes]) => {
        if (disposed) return;
        if (vncRes.status === 'fulfilled' && vncRes.value?.vnc) {
          vncState = vncRes.value.vnc;
          vncDescriptor = vncRes.value.descriptor || null;
        }
        if (impRes.status === 'fulfilled' && impRes.value?.ok) {
          importState = impRes.value;
        }
        const host = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
        if (host) paintVncAndImport(host);
      });
    };

    const toggleVncTakeover = async wantTakeover => {
      if (disposed || vncPending || typeof ctx.http !== 'function') return;
      vncPending = true;
      const host = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
      if (host) paintVncAndImport(host);
      try {
        const res = await ctx.http(`/api/features/browser_runtime/vnc/${wantTakeover ? 'takeover' : 'release'}`, { method: 'POST', body: {} });
        if (res?.vnc) {
          vncState = res.vnc;
          vncDescriptor = res.descriptor || vncDescriptor;
          recordControl({
            session_id: res.vnc.session_id || 'unified-desktop',
            control_owner: res.vnc.takeover_active ? 'human' : 'agent',
            human_takeover_active: Boolean(res.vnc.takeover_active),
          });
        }
      } catch {} finally {
        vncPending = false;
        const h2 = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
        if (h2) paintVncAndImport(h2);
      }
    };

    const runProfileImport = async (sourceBrowser, domains) => {
      if (disposed || typeof ctx.http !== 'function') return;
      try {
        const res = await ctx.http('/api/features/browser_runtime/profile-import/run', {
          method: 'POST',
          body: { source_browser: sourceBrowser, authorized_domains: domains },
        });
        importState = {
          ...(importState || {}),
          needs_first_launch_prompt: false,
          vm_profile_ready: true,
          last_import: { allowed_domains: res.imported_origins || domains, cookie_count: res.imported_cookie_count || 0 },
        };
        importFormOpen = false;
        importFeedback = res.notice || 'Imported authorized sites into VM Playwright profile.';
      } catch {
        importFeedback = language(doc) === 'en' ? 'Profile import failed.' : '登录态迁入失败，请检查域名格式后重试。';
      }
      const host = (ctx.slots?.enterprise || ctx.root)?.querySelector?.('[data-enterprise-feature="browser_runtime"]');
      if (host) paintVncAndImport(host);
    };

    const recordEvent = (raw, overrideStatus = null) => {
      if (disposed || !raw || typeof raw !== 'object') return;
      try {
        const clean = sanitizeHandoffPayload({
          ...raw,
          ...(overrideStatus ? { status: overrideStatus } : {}),
        });
        handoffs.set(clean.handoff_id, clean);
        controlState = {
          session_id: clean.session_id,
          control_owner: clean.status === 'waiting_user' ? 'human' : 'agent',
          human_takeover_active: clean.status === 'waiting_user',
          environment_id: clean.environment_id || controlState?.environment_id || null,
        };
        paint();
      } catch {}
    };

    const recordControl = raw => {
      if (disposed || !raw || typeof raw !== 'object') return;
      controlState = {
        session_id: raw.session_id || controlState?.session_id || '',
        control_owner: raw.control_owner === 'human' || raw.human_takeover_active ? 'human' : 'agent',
        human_takeover_active: Boolean(raw.human_takeover_active || raw.control_owner === 'human'),
        environment_id: raw.environment_id || controlState?.environment_id || null,
      };
      paint();
    };

    const clear = () => {
      handoffs.clear();
      controlState = null;
      paint();
    };

    const offs = [
      ctx.on?.('browser:handoff', p => recordEvent(p)),
      ctx.on?.('browser:handoff-state', p => recordEvent(p)),
      ctx.on?.('browser:handoff-resumed', p => recordEvent(p, 'resumed')),
      ctx.on?.('browser:handoff-cancelled', p => recordEvent(p, 'cancelled')),
      ctx.on?.('browser:control-state', p => recordControl(p)),
      ctx.on?.('enterprise:configure', d => { if (d?.id === 'browser_runtime') queueMicrotask(paint); }),
      ctx.on?.('auth:stale', clear),
      ctx.on?.('auth:retired', clear),
    ].filter(Boolean);

    const onLanguage = () => paint();
    doc?.addEventListener?.('mimi:language', onLanguage);
    loadUnifiedBrowserStatus();
    paint();

    const cleanup = () => {
      if (disposed) return;
      disposed = true;
      offs.forEach(fn => fn());
      doc?.removeEventListener?.('mimi:language', onLanguage);
      handoffs.clear();
      controlState = null;
      baseCleanup?.();
    };
    cleanup.ready = baseCleanup?.ready;
    return cleanup;
  },
};
