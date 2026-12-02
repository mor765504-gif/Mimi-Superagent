(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.MimiWebsiteApp = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  const cfg = (root && root.MimiSiteConfig) || (typeof require === 'function' ? require('./config.js') : null);
  const i18n = (root && root.MimiSiteI18n) || (typeof require === 'function' ? require('./i18n.js') : null);

  function escapeHtml(value) {
    return String(value === undefined || value === null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function normalizeRoutePath(rawPath) {
    let clean = String(rawPath || '/').trim();
    if (clean.startsWith('#')) {
      clean = clean.slice(1);
    }
    const sitePrefix = '/api/features/early_access/site';
    if (clean === sitePrefix || clean === sitePrefix + '/') {
      clean = '/';
    } else if (clean.startsWith(sitePrefix + '/')) {
      clean = clean.slice(sitePrefix.length);
    }
    clean = clean.split('?')[0].split('#')[0];
    if (!clean || clean === '/index.html') {
      return '/';
    }
    if (!clean.startsWith('/')) {
      clean = '/' + clean;
    }
    if (clean.length > 1) {
      clean = clean.replace(/\/+$/, '');
    }
    const valid = cfg.ROUTES.some(function (r) { return r.path === clean; });
    return valid ? clean : '/';
  }

  function getRouteDefinition(rawPath) {
    const path = normalizeRoutePath(rawPath);
    return cfg.ROUTES.find(function (r) { return r.path === path; }) || cfg.ROUTES[0];
  }

  const state = {
    lang: (i18n && i18n.DEFAULT_LANG) || 'zh-CN',
    theme: 'light',
    route: '/',
    config: {
      site_base_url: cfg ? cfg.MIMI_SITE_BASE_URL : '',
      apple_developer_program_active: false,
      blocked_reason: 'WAIT_APPLE_DEVELOPER_PROGRAM',
      github_oauth_configured: false,
      github_oauth_blocked_reason: 'WAIT_OAUTH_CONFIG',
      public_testflight_url: null,
      account_age_auto_approve_days: 90,
      star_required: false,
      metrics: {
        total: 0,
        auto_approved_queued: 0,
        manual_review: 0,
        invited: 0,
        rejected: 0,
      },
      self_hosted: {
        available: true,
        requires_waitlist: false,
        requires_github_star: false,
      },
    },
    applications: [],
    applyResult: null,
    lookupResult: null,
    adminMessage: null,
  };

  function tr(key) {
    return i18n.t(state.lang, key);
  }

  function apiUrl(endpoint) {
    const base = state.config && state.config.site_base_url !== undefined
      ? state.config.site_base_url
      : cfg.MIMI_SITE_BASE_URL;
    return cfg.resolveApiUrl(endpoint, base || '');
  }

  async function apiJson(endpoint, options) {
    const opts = Object.assign({ headers: { Accept: 'application/json' } }, options || {});
    if (opts.body && typeof opts.body !== 'string') {
      opts.headers = Object.assign({}, opts.headers, { 'Content-Type': 'application/json' });
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(apiUrl(endpoint), opts);
    const data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      const errObj = data && data.error ? data.error : {};
      const err = new Error(errObj.message || ('HTTP ' + res.status));
      err.code = errObj.code || 'HTTP_ERROR';
      err.status = res.status;
      err.details = errObj.details || null;
      throw err;
    }
    return data;
  }

  function applyTheme(theme) {
    state.theme = theme === 'dark' ? 'dark' : 'light';
    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.dataset.theme = state.theme;
    }
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem('mimi_site_theme', state.theme);
      }
    } catch (_e) {}
  }

  function applyLang(lang) {
    state.lang = i18n.normalizeLang(lang);
    if (typeof document !== 'undefined' && document.documentElement) {
      document.documentElement.lang = state.lang;
    }
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem('mimi_site_lang', state.lang);
      }
    } catch (_e) {}
  }

  function navigate(routePath) {
    const clean = normalizeRoutePath(routePath);
    state.route = clean;
    if (typeof window !== 'undefined' && window.location) {
      const targetHash = '#' + clean;
      if (window.location.hash !== targetHash) {
        window.location.hash = targetHash;
      }
    }
    render();
    if (clean === '/status' || clean === '/admin') {
      refreshStatus(clean === '/admin');
    }
  }

  function renderWaitBanner() {
    const el = typeof document !== 'undefined' ? document.getElementById('apple-wait-banner') : null;
    if (!el) return;
    const ready = Boolean(state.config && state.config.apple_developer_program_active);
    el.className = ready ? 'wait-banner ready' : 'wait-banner';
    const badge = ready ? 'APPLE_DEVELOPER_ACTIVE' : 'WAIT_APPLE_DEVELOPER_PROGRAM';
    el.innerHTML =
      '<div class="wait-banner-head">' +
        '<span class="badge ' + (ready ? 'ok' : 'warn') + '">' + escapeHtml(badge) + '</span>' +
        '<span>' + escapeHtml(tr(ready ? 'banner.appleReadyTitle' : 'banner.appleWaitTitle')) + '</span>' +
      '</div>' +
      '<p>' + escapeHtml(tr(ready ? 'banner.appleReadyDesc' : 'banner.appleWaitDesc')) + '</p>';
  }

  function renderHeader() {
    const brandName = document.getElementById('brand-name');
    const brandTag = document.getElementById('brand-tagline');
    const navEl = document.getElementById('site-nav');
    const langSelect = document.getElementById('lang-select');
    const themeBtn = document.getElementById('theme-toggle');
    const footerEl = document.getElementById('footer-notice');

    if (brandName) brandName.textContent = tr('brand.name');
    if (brandTag) brandTag.textContent = tr('brand.tagline');
    if (footerEl) footerEl.textContent = tr('footer.notice');
    if (langSelect) langSelect.value = state.lang;
    if (themeBtn) {
      themeBtn.textContent = state.theme === 'dark' ? tr('controls.themeLight') : tr('controls.themeDark');
      themeBtn.setAttribute('aria-label', tr('controls.themeToggle'));
    }
    if (navEl) {
      navEl.innerHTML = cfg.ROUTES.map(function (r) {
        const current = r.path === state.route ? ' aria-current="page"' : '';
        return '<a class="nav-link" href="#' + escapeHtml(r.path) + '" data-route="' + escapeHtml(r.path) + '"' + current + '>' + escapeHtml(tr(r.navKey)) + '</a>';
      }).join('');
    }
  }

  function renderHome() {
    return (
      '<div class="eyebrow">' + escapeHtml(tr('home.heroEyebrow')) + '</div>' +
      '<h1>' + escapeHtml(tr('home.heroTitle')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('home.heroSub')) + '</p>' +
      '<div class="cta-row">' +
        '<a class="btn primary" href="#/docs" data-route="/docs">' + escapeHtml(tr('home.ctaDocs')) + '</a>' +
        '<a class="btn" href="#/early-access" data-route="/early-access">' + escapeHtml(tr('home.ctaEarlyAccess')) + '</a>' +
      '</div>' +
      '<div class="grid-3">' +
        '<div class="panel"><h3>' + escapeHtml(tr('home.card1Title')) + '</h3><p>' + escapeHtml(tr('home.card1Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('home.card2Title')) + '</h3><p>' + escapeHtml(tr('home.card2Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('home.card3Title')) + '</h3><p>' + escapeHtml(tr('home.card3Body')) + '</p></div>' +
      '</div>'
    );
  }

  function renderMimi() {
    return (
      '<h1>' + escapeHtml(tr('mimi.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('mimi.lead')) + '</p>' +
      '<div class="grid-3">' +
        '<div class="panel"><h3>' + escapeHtml(tr('mimi.f1Title')) + '</h3><p>' + escapeHtml(tr('mimi.f1Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('mimi.f2Title')) + '</h3><p>' + escapeHtml(tr('mimi.f2Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('mimi.f3Title')) + '</h3><p>' + escapeHtml(tr('mimi.f3Body')) + '</p></div>' +
      '</div>'
    );
  }

  function renderDownload() {
    const ready = Boolean(state.config && state.config.apple_developer_program_active);
    return (
      '<h1>' + escapeHtml(tr('download.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('download.lead')) + '</p>' +
      '<div class="grid-2">' +
        '<div class="panel">' +
          '<h3>' + escapeHtml(tr('download.appleCardTitle')) + '</h3>' +
          '<p><span class="badge ' + (ready ? 'ok' : 'warn') + '">' + escapeHtml(ready ? 'CONTROLLED_QUEUE_ONLY' : tr('download.appleStatusBadge')) + '</span></p>' +
          '<p>' + escapeHtml(tr('download.appleCardBody')) + '</p>' +
          '<div class="cta-row" style="margin-top:14px;margin-bottom:0">' +
            '<a class="btn primary" href="#/early-access" data-route="/early-access">' + escapeHtml(tr('download.appleAction')) + '</a>' +
          '</div>' +
        '</div>' +
        '<div class="panel">' +
          '<h3>' + escapeHtml(tr('download.localCardTitle')) + '</h3>' +
          '<p><span class="badge ok">' + escapeHtml(tr('download.localStatusBadge')) + '</span></p>' +
          '<p>' + escapeHtml(tr('download.localCardBody')) + '</p>' +
          '<pre class="code-block">python3 -m deploy.mimi_cli.install --mode self-hosted\npython3 frontend/server/app.py --port 18260</pre>' +
          '<div class="cta-row" style="margin-top:14px;margin-bottom:0">' +
            '<a class="btn" href="#/docs" data-route="/docs">' + escapeHtml(tr('download.goDocs')) + '</a>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
  }

  function renderEarlyAccess() {
    const oauthReady = Boolean(state.config && state.config.github_oauth_configured);
    const oauthBadge = oauthReady ? 'OAUTH_READY' : (state.config.github_oauth_blocked_reason || 'WAIT_OAUTH_CONFIG');
    let resultHtml = '';
    if (state.applyResult) {
      if (state.applyResult.error) {
        resultHtml = '<div class="alert error"><strong>' + escapeHtml(state.applyResult.code || 'ERROR') + '</strong>: ' + escapeHtml(state.applyResult.message) + '</div>';
      } else {
        const appObj = state.applyResult.application || {};
        resultHtml = '<div class="alert ok"><strong>' + escapeHtml(tr('earlyAccess.resultSuccess')) + '</strong> ' +
          '<span class="badge ok">' + escapeHtml(appObj.status || '') + '</span> ' +
          'ID: <code>' + escapeHtml(appObj.application_id || '') + '</code> · ' +
          'GitHub: <code>@' + escapeHtml(appObj.github_login || '') + '</code> (' + escapeHtml(String(appObj.account_age_days || 0)) + 'd)' +
          '</div>';
      }
    }
    let lookupHtml = '';
    if (state.lookupResult) {
      if (state.lookupResult.found && state.lookupResult.application) {
        const a = state.lookupResult.application;
        lookupHtml = '<div class="alert ok"><code>' + escapeHtml(a.application_id) + '</code> · @' + escapeHtml(a.github_login) + ' · <span class="badge warn">' + escapeHtml(a.status) + '</span></div>';
      } else {
        lookupHtml = '<div class="alert">No application found for that GitHub ID.</div>';
      }
    }
    return (
      '<h1>' + escapeHtml(tr('earlyAccess.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('earlyAccess.lead')) + '</p>' +
      '<p style="margin-bottom:16px">' + escapeHtml(tr('earlyAccess.oauthNotice')) +
        '<span class="badge ' + (oauthReady ? 'ok' : 'warn') + '">' + escapeHtml(oauthBadge) + '</span></p>' +
      '<form id="early-access-form" class="form-grid">' +
        '<div class="field"><label for="ea-github-id">' + escapeHtml(tr('earlyAccess.githubId')) + '</label><input id="ea-github-id" name="github_id" required placeholder="12345678"></div>' +
        '<div class="field"><label for="ea-github-login">' + escapeHtml(tr('earlyAccess.githubLogin')) + '</label><input id="ea-github-login" name="github_login" required placeholder="octocat"></div>' +
        '<div class="field"><label for="ea-github-created">' + escapeHtml(tr('earlyAccess.githubCreatedAt')) + '</label><input id="ea-github-created" name="github_created_at" required placeholder="2020-01-15T00:00:00Z"></div>' +
        '<div class="field"><label for="ea-email">' + escapeHtml(tr('earlyAccess.email')) + '</label><input id="ea-email" name="testflight_email" type="email" required placeholder="tester@example.com"></div>' +
        '<div class="field"><label for="ea-device">' + escapeHtml(tr('earlyAccess.deviceModel')) + '</label><input id="ea-device" name="device_model" required placeholder="iPhone 16 Pro"></div>' +
        '<div class="field"><label for="ea-os">' + escapeHtml(tr('earlyAccess.osVersion')) + '</label><input id="ea-os" name="os_version" required placeholder="iOS 18.2"></div>' +
        '<div class="field"><label for="ea-platform">' + escapeHtml(tr('earlyAccess.platform')) + '</label>' +
          '<select id="ea-platform" name="platform"><option value="ios">iOS</option><option value="ipados">iPadOS</option><option value="macos">macOS</option><option value="self_hosted">Self-Hosted</option></select></div>' +
        '<div class="field full"><label class="checkbox-row"><input id="ea-email-verified" type="checkbox" name="email_verified" required><span>' + escapeHtml(tr('earlyAccess.emailVerified')) + '</span></label></div>' +
        '<div class="field full"><label class="checkbox-row"><input id="ea-starred" type="checkbox" name="starred_repo"><span>' + escapeHtml(tr('earlyAccess.starredRepo')) + '</span></label></div>' +
        '<div class="field full"><button class="btn primary" type="submit">' + escapeHtml(tr('earlyAccess.submit')) + '</button></div>' +
      '</form>' +
      resultHtml +
      '<hr style="margin:24px 0;border:none;border-top:1px solid var(--line)">' +
      '<h3>' + escapeHtml(tr('earlyAccess.lookupTitle')) + '</h3>' +
      '<form id="early-access-lookup" class="cta-row" style="margin-bottom:0">' +
        '<input id="lookup-github-id" placeholder="github_id" style="height:40px;padding:0 12px;border-radius:10px;border:1px solid var(--line);background:var(--mist);color:var(--ink)">' +
        '<button class="btn" type="submit">' + escapeHtml(tr('earlyAccess.lookupBtn')) + '</button>' +
      '</form>' +
      lookupHtml
    );
  }

  function renderDocs() {
    const baseDisplay = (state.config && state.config.site_base_url) ? state.config.site_base_url : '(relative / local host)';
    return (
      '<h1>' + escapeHtml(tr('docs.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('docs.lead')) + '</p>' +
      '<div class="panel" style="margin-bottom:14px"><h3>' + escapeHtml(tr('docs.step1')) + '</h3>' +
        '<pre class="code-block">python3 -m deploy.mimi_cli.install --mode self-hosted</pre></div>' +
      '<div class="panel" style="margin-bottom:14px"><h3>' + escapeHtml(tr('docs.step2')) + '</h3>' +
        '<p>MIMI_SITE_BASE_URL: <code>' + escapeHtml(baseDisplay) + '</code></p>' +
        '<pre class="code-block">MIMI_SITE_BASE_URL="" python3 frontend/server/app.py --port 18260</pre></div>' +
      '<div class="panel"><h3>' + escapeHtml(tr('docs.step3')) + '</h3>' +
        '<pre class="code-block">python3 -m deploy.mimi_cli.doctor</pre></div>'
    );
  }

  function renderPrivacy() {
    return (
      '<h1>' + escapeHtml(tr('privacy.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('privacy.lead')) + '</p>' +
      '<div class="grid-3">' +
        '<div class="panel"><h3>' + escapeHtml(tr('privacy.p1Title')) + '</h3><p>' + escapeHtml(tr('privacy.p1Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('privacy.p2Title')) + '</h3><p>' + escapeHtml(tr('privacy.p2Body')) + '</p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('privacy.p3Title')) + '</h3><p>' + escapeHtml(tr('privacy.p3Body')) + '</p></div>' +
      '</div>'
    );
  }

  function renderStatus() {
    const c = state.config || {};
    const m = c.metrics || {};
    const appleReady = Boolean(c.apple_developer_program_active);
    const oauthReady = Boolean(c.github_oauth_configured);
    return (
      '<h1>' + escapeHtml(tr('status.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('status.lead')) + '</p>' +
      '<div class="cta-row"><button id="status-refresh-btn" class="btn" type="button">' + escapeHtml(tr('status.refresh')) + '</button></div>' +
      '<div class="grid-3">' +
        '<div class="panel"><h3>' + escapeHtml(tr('status.appleLabel')) + '</h3><p><span class="badge ' + (appleReady ? 'ok' : 'warn') + '">' + escapeHtml(appleReady ? 'ACTIVE' : (c.blocked_reason || 'WAIT_APPLE_DEVELOPER_PROGRAM')) + '</span></p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('status.oauthLabel')) + '</h3><p><span class="badge ' + (oauthReady ? 'ok' : 'warn') + '">' + escapeHtml(oauthReady ? 'CONFIGURED' : (c.github_oauth_blocked_reason || 'WAIT_OAUTH_CONFIG')) + '</span></p></div>' +
        '<div class="panel"><h3>' + escapeHtml(tr('status.selfHostedLabel')) + '</h3><p><span class="badge ok">AVAILABLE (NO WAITLIST / NO STAR GATE)</span></p></div>' +
      '</div>' +
      '<div class="panel" style="margin-top:16px"><h3>' + escapeHtml(tr('status.queueMetrics')) + '</h3>' +
        '<p>Total: <strong>' + escapeHtml(String(m.total || 0)) + '</strong> · ' +
        'Approved Pending Apple: <strong>' + escapeHtml(String(m.auto_approved_queued || 0)) + '</strong> · ' +
        'Manual Review: <strong>' + escapeHtml(String(m.manual_review || 0)) + '</strong> · ' +
        'Invited: <strong>' + escapeHtml(String(m.invited || 0)) + '</strong> · ' +
        'Rejected: <strong>' + escapeHtml(String(m.rejected || 0)) + '</strong></p>' +
      '</div>'
    );
  }

  function renderAdmin() {
    const apps = state.applications || [];
    const m = (state.config && state.config.metrics) || {};
    let msgHtml = '';
    if (state.adminMessage) {
      msgHtml = '<div class="alert ' + (state.adminMessage.isError ? 'error' : 'ok') + '">' + escapeHtml(state.adminMessage.text) + '</div>';
    }
    const rowsHtml = apps.length === 0
      ? '<p style="margin-top:12px;color:var(--ink-2)">' + escapeHtml(tr('admin.emptyQueue')) + '</p>'
      : '<div class="table-wrap"><table><thead><tr><th>GitHub</th><th>Age (d)</th><th>Email</th><th>Device / OS</th><th>Status</th><th>Star (Voluntary)</th><th>Actions</th></tr></thead><tbody>' +
        apps.map(function (a) {
          return '<tr>' +
            '<td>@' + escapeHtml(a.github_login) + ' <small>(' + escapeHtml(a.github_id) + ')</small></td>' +
            '<td>' + escapeHtml(String(a.account_age_days)) + '</td>' +
            '<td>' + escapeHtml(a.testflight_email) + '</td>' +
            '<td>' + escapeHtml(a.device_model) + ' / ' + escapeHtml(a.os_version) + '</td>' +
            '<td><span class="badge warn">' + escapeHtml(a.status) + '</span></td>' +
            '<td>' + (a.starred_repo ? 'yes' : 'no') + '</td>' +
            '<td>' +
              '<button class="btn small" data-review="approve" data-app-id="' + escapeHtml(a.application_id) + '">' + escapeHtml(tr('admin.approve')) + '</button> ' +
              '<button class="btn small" data-review="reject" data-app-id="' + escapeHtml(a.application_id) + '">' + escapeHtml(tr('admin.reject')) + '</button>' +
            '</td>' +
          '</tr>';
        }).join('') +
        '</tbody></table></div>';

    return (
      '<h1>' + escapeHtml(tr('admin.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('admin.lead')) + '</p>' +
      '<div class="cta-row">' +
        '<button id="admin-refresh-btn" class="btn" type="button">' + escapeHtml(tr('admin.loadQueue')) + '</button>' +
        '<button id="admin-invite-btn" class="btn primary" type="button">' + escapeHtml(tr('admin.inviteBatch')) + '</button>' +
      '</div>' +
      '<p>Total: <strong>' + escapeHtml(String(m.total || 0)) + '</strong> · ' +
        'Queued: <strong>' + escapeHtml(String(m.auto_approved_queued || 0)) + '</strong> · ' +
        'Manual Review: <strong>' + escapeHtml(String(m.manual_review || 0)) + '</strong> · ' +
        'Invited: <strong>' + escapeHtml(String(m.invited || 0)) + '</strong></p>' +
      msgHtml +
      rowsHtml
    );
  }

  function renderPageContent() {
    switch (state.route) {
      case '/mimi': return renderMimi();
      case '/download': return renderDownload();
      case '/early-access': return renderEarlyAccess();
      case '/docs': return renderDocs();
      case '/privacy': return renderPrivacy();
      case '/status': return renderStatus();
      case '/admin': return renderAdmin();
      case '/':
      default:
        return renderHome();
    }
  }

  function bindPageEvents() {
    const main = document.getElementById('app-main');
    if (!main) return;

    const form = document.getElementById('early-access-form');
    if (form) {
      form.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          const data = await apiJson('/apply', {
            method: 'POST',
            body: {
              github_id: fd.get('github_id'),
              github_login: fd.get('github_login'),
              github_created_at: fd.get('github_created_at'),
              testflight_email: fd.get('testflight_email'),
              email_verified: Boolean(form.querySelector('#ea-email-verified').checked),
              device_model: fd.get('device_model'),
              os_version: fd.get('os_version'),
              platform: fd.get('platform'),
              starred_repo: Boolean(form.querySelector('#ea-starred').checked),
            },
          });
          state.applyResult = data;
          if (data.metrics) state.config.metrics = data.metrics;
        } catch (err) {
          state.applyResult = { error: true, code: err.code, message: err.message };
        }
        render();
      });
    }

    const lookupForm = document.getElementById('early-access-lookup');
    if (lookupForm) {
      lookupForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        const gid = (document.getElementById('lookup-github-id').value || '').trim();
        if (!gid) return;
        try {
          state.lookupResult = await apiJson('/status?github_id=' + encodeURIComponent(gid));
        } catch (err) {
          state.lookupResult = { found: false, error: err.message };
        }
        render();
      });
    }

    const statusBtn = document.getElementById('status-refresh-btn');
    if (statusBtn) {
      statusBtn.addEventListener('click', function () { refreshStatus(false); });
    }

    const adminRefresh = document.getElementById('admin-refresh-btn');
    if (adminRefresh) {
      adminRefresh.addEventListener('click', function () { refreshStatus(true); });
    }

    const inviteBtn = document.getElementById('admin-invite-btn');
    if (inviteBtn) {
      inviteBtn.addEventListener('click', async function () {
        try {
          const res = await apiJson('/invite_batch', { method: 'POST', body: { limit: 50 } });
          state.adminMessage = { isError: false, text: 'Batch invited: ' + (res.invited || 0) };
          await refreshStatus(true);
        } catch (err) {
          state.adminMessage = { isError: true, text: (err.code || 'BLOCKED') + ': ' + err.message };
          render();
        }
      });
    }

    main.querySelectorAll('[data-review]').forEach(function (btn) {
      btn.addEventListener('click', async function () {
        const decision = btn.getAttribute('data-review');
        const appId = btn.getAttribute('data-app-id');
        try {
          await apiJson('/review', {
            method: 'POST',
            body: { application_id: appId, decision: decision },
          });
          state.adminMessage = { isError: false, text: 'Updated ' + appId + ' -> ' + decision };
          await refreshStatus(true);
        } catch (err) {
          state.adminMessage = { isError: true, text: (err.code || 'ERROR') + ': ' + err.message };
          render();
        }
      });
    });
  }

  function render() {
    if (typeof document === 'undefined') return;
    renderHeader();
    renderWaitBanner();
    const main = document.getElementById('app-main');
    if (main) {
      main.innerHTML = renderPageContent();
      bindPageEvents();
    }
  }

  async function refreshStatus(includeApplications) {
    try {
      const qs = includeApplications ? '?include_applications=1' : '';
      const data = await apiJson('/status' + qs);
      state.config = Object.assign({}, state.config, data);
      if (Array.isArray(data.applications)) {
        state.applications = data.applications;
      }
      render();
    } catch (_err) {
      render();
    }
  }

  function initBrowser() {
    if (typeof document === 'undefined' || typeof window === 'undefined') return;
    let savedLang = i18n.DEFAULT_LANG;
    let savedTheme = 'light';
    try {
      savedLang = localStorage.getItem('mimi_site_lang') || navigator.language || i18n.DEFAULT_LANG;
      savedTheme = localStorage.getItem('mimi_site_theme') || 'light';
    } catch (_e) {}

    applyLang(savedLang);
    applyTheme(savedTheme);
    state.route = normalizeRoutePath(window.location.hash || window.location.pathname);

    const langSelect = document.getElementById('lang-select');
    if (langSelect) {
      langSelect.addEventListener('change', function () {
        applyLang(langSelect.value);
        render();
      });
    }
    const themeBtn = document.getElementById('theme-toggle');
    if (themeBtn) {
      themeBtn.addEventListener('click', function () {
        applyTheme(state.theme === 'dark' ? 'light' : 'dark');
        render();
      });
    }
    window.addEventListener('hashchange', function () {
      state.route = normalizeRoutePath(window.location.hash || '/');
      render();
    });
    document.addEventListener('click', function (ev) {
      const link = ev.target && ev.target.closest ? ev.target.closest('[data-route]') : null;
      if (link) {
        ev.preventDefault();
        navigate(link.getAttribute('data-route'));
      }
    });

    render();
    refreshStatus(state.route === '/admin');
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', initBrowser);
    } else {
      initBrowser();
    }
  }

  return {
    state,
    escapeHtml,
    normalizeRoutePath,
    getRouteDefinition,
    navigate,
    applyLang,
    applyTheme,
    render,
  };
});
