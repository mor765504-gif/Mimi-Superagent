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

  const installCommand = 'python3 -m deploy.mimi_cli install --root "$MIMI_ROOT" --config "$PWD/deploy/mimi.example.json"';
  const doctorCommand = 'python3 -m deploy.mimi_cli doctor --root "$MIMI_ROOT"';
  const foundationCommands = ['MIMI_ROOT="$HOME/.local/share/mimi-foundation"', installCommand, doctorCommand].join('\n');
  const runtimeArgs = ' --state-root "$MIMI_STATE" --frontend-root "$PWD/frontend" --config "$MIMI_PRODUCT_CONFIG"';

  const state = {
    lang: (i18n && i18n.DEFAULT_LANG) || 'zh-CN',
    theme: 'light',
    route: '/',
    config: {
      site_base_url: cfg ? cfg.MIMI_SITE_BASE_URL : '',
      apple_developer_program_active: false,
      github_oauth_configured: null,
    },
    applications: [],
    oauthPending: false,
    oauthError: '',
    lookupResult: null,
    adminAuthorized: null,
    adminMessage: null,
    statusError: false,
  };
  let statusRequest = 0;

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
    if (clean === '/admin' && state.route !== clean) state.adminAuthorized = null;
    state.route = clean;
    if (typeof window !== 'undefined' && window.location) {
      const targetHash = '#' + clean;
      if (window.location.hash !== targetHash) {
        window.location.hash = targetHash;
      }
    }
    render();
    if (clean === '/status' || clean === '/admin') refreshStatus(clean === '/admin');
  }

  function renderWaitBanner() {
    const el = document.getElementById('apple-wait-banner');
    if (!el) return;
    const ready = state.config.apple_developer_program_active;
    el.hidden = typeof ready !== 'boolean';
    el.className = ready ? 'wait-banner ready' : 'wait-banner';
    el.innerHTML =
      '<div class="wait-banner-head">' +
        escapeHtml(tr(ready ? 'banner.appleReadyTitle' : 'banner.appleWaitTitle')) +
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
    if (langSelect) {
      langSelect.value = state.lang;
      langSelect.setAttribute('aria-label', tr('controls.langLabel'));
    }
    if (themeBtn) {
      themeBtn.textContent = state.theme === 'dark' ? tr('controls.themeLight') : tr('controls.themeDark');
      themeBtn.setAttribute('aria-label', tr('controls.themeToggle'));
    }
    if (navEl) {
      navEl.innerHTML = cfg.ROUTES.filter(function (r) { return r.navKey; }).map(function (r) {
        const current = r.path === state.route ? ' aria-current="page"' : '';
        return '<a class="nav-link" href="#' + escapeHtml(r.path) + '" data-route="' + escapeHtml(r.path) + '"' + current + '>' + escapeHtml(tr(r.navKey)) + '</a>';
      }).join('');
    }
  }

  function renderHome() {
    return (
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
          '<p><span class="badge ' + (ready ? 'ok' : 'warn') + '">' + escapeHtml(tr(ready ? 'download.appleQueueBadge' : 'download.appleStatusBadge')) + '</span></p>' +
          '<p>' + escapeHtml(tr(ready ? 'download.appleQueueBody' : 'download.appleCardBody')) + '</p>' +
          '<div class="cta-row" style="margin-top:14px;margin-bottom:0">' +
            '<a class="btn primary" href="#/early-access" data-route="/early-access">' + escapeHtml(tr('download.appleAction')) + '</a>' +
          '</div>' +
        '</div>' +
        '<div class="panel">' +
          '<h3>' + escapeHtml(tr('download.localCardTitle')) + '</h3>' +
          '<p><span class="badge ok">' + escapeHtml(tr('download.localStatusBadge')) + '</span></p>' +
          '<p>' + escapeHtml(tr('download.localCardBody')) + '</p>' +
          '<pre class="code-block">' + escapeHtml(foundationCommands) + '</pre>' +
          '<div class="cta-row" style="margin-top:14px;margin-bottom:0">' +
            '<a class="btn" href="#/docs" data-route="/docs">' + escapeHtml(tr('download.goDocs')) + '</a>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
  }

  function applicationStatus(status) {
    const key = {
      WAITLIST_APPROVED_PENDING_APPLE: 'status.queued',
      MANUAL_REVIEW_QUEUE: 'status.review',
      INVITED: 'status.invited',
      REJECTED: 'status.rejected',
    }[status];
    return tr(key || 'status.unavailable');
  }

  function renderEarlyAccess() {
    const oauthUnavailable = state.config.github_oauth_configured === false;
    const result = state.lookupResult;
    let lookupHtml = '';
    if (result) {
      const message = result.error ? tr('earlyAccess.lookupError')
        : result.application ? applicationStatus(result.application.status)
          : tr('earlyAccess.lookupMissing');
      lookupHtml = '<p class="alert" role="status">' + escapeHtml(message) + '</p>';
    }
    return (
      '<h1>' + escapeHtml(tr('earlyAccess.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('earlyAccess.lead')) + '</p>' +
      (oauthUnavailable ? '<p class="alert">' + escapeHtml(tr('earlyAccess.oauthUnavailable')) + '</p>' : '') +
      '<form id="early-access-form" class="cta-row">' +
        '<button class="btn primary" type="submit"' + (state.oauthPending ? ' disabled' : '') + '>' +
          escapeHtml(tr(state.oauthPending ? 'earlyAccess.connecting' : 'earlyAccess.submit')) + '</button>' +
        '<a href="#/privacy" data-route="/privacy">' + escapeHtml(tr('nav.privacy')) + '</a>' +
      '</form>' +
      (state.oauthError ? '<p class="alert error" role="alert">' + escapeHtml(tr(state.oauthError)) + '</p>' : '') +
      '<section class="panel lookup-panel"><h3>' + escapeHtml(tr('earlyAccess.lookupTitle')) + '</h3>' +
        '<form id="early-access-lookup" class="lookup-form">' +
          '<div class="field"><label for="lookup-application-id">' + escapeHtml(tr('earlyAccess.lookupId')) + '</label>' +
          '<input id="lookup-application-id" name="application_id" required autocomplete="off"></div>' +
          '<button class="btn" type="submit">' + escapeHtml(tr('earlyAccess.lookupBtn')) + '</button>' +
        '</form>' + lookupHtml +
      '</section>'
    );
  }

  function renderDocs() {
    return (
      '<h1>' + escapeHtml(tr('docs.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('docs.lead')) + '</p>' +
      '<div class="panel doc-panel"><h3>' + escapeHtml(tr('docs.step1')) + '</h3>' +
        '<p>' + escapeHtml(tr('docs.installBody')) + '</p>' +
        '<pre class="code-block">' + escapeHtml(foundationCommands) + '</pre></div>' +
      '<div class="panel doc-panel"><h3>' + escapeHtml(tr('docs.step2')) + '</h3>' +
        '<p>' + escapeHtml(tr('docs.runtimeBody')) + '</p>' +
        '<pre class="code-block">' + escapeHtml([
          'export PYTHONPATH="$PWD:$PWD/core:$PWD/frontend"',
          'MIMI_STATE="$HOME/.local/share/mimi"',
          'MIMI_PRODUCT_CONFIG="$MIMI_STATE/product.json"',
          'python3 -m deploy.mimi_cli.mimi_harness setup' + runtimeArgs,
          'python3 -m deploy.mimi_cli.mimi_harness start' + runtimeArgs + ' --port 18260',
        ].join('\n')) + '</pre><p>' + escapeHtml(tr('docs.runtimeNext')) + '</p></div>'
    );
  }

  function renderPrivacy() {
    const topics = ['p1', 'p2', 'p3', 'retention', 'deletion', 'ai'];
    return (
      '<h1>' + escapeHtml(tr('privacy.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('privacy.lead')) + '</p>' +
      '<div class="grid-2">' + topics.map(function (topic) {
        const key = 'privacy.' + topic;
        return '<section class="panel"><h3>' + escapeHtml(tr(key + 'Title')) + '</h3><p>' +
          escapeHtml(tr(key + 'Body')) + '</p></section>';
      }).join('') + '</div>'
    );
  }

  function renderStatus() {
    const c = state.config;
    const rows = [
      ['status.appleLabel', c.apple_developer_program_active, 'download.appleQueueBadge', 'download.appleStatusBadge'],
      ['status.oauthLabel', c.github_oauth_configured, 'status.available', 'earlyAccess.oauthUnavailable'],
      ['status.selfHostedLabel', true, 'status.available'],
    ];
    return (
      '<h1>' + escapeHtml(tr('status.title')) + '</h1>' +
      '<p class="lead">' + escapeHtml(tr('status.lead')) + '</p>' +
      '<div class="cta-row"><button id="status-refresh-btn" class="btn" type="button">' + escapeHtml(tr('status.refresh')) + '</button></div>' +
      '<div class="grid-3">' + rows.map(function ([label, ready, available, unavailable]) {
        const text = ready === true ? available : ready === false ? unavailable : 'status.unavailable';
        return '<div class="panel"><h3>' + escapeHtml(tr(label)) + '</h3><p><span class="badge ' + (ready ? 'ok' : 'warn') + '">' +
          escapeHtml(tr(text)) + '</span></p></div>';
      }).join('') + '</div>' +
      '<div class="panel doc-panel"><h3>' + escapeHtml(tr('status.queueMetrics')) + '</h3>' +
        (c.metrics && !state.statusError ? renderMetrics(c.metrics) : '<p>' + escapeHtml(tr('status.unavailable')) + '</p>') +
      '</div>'
    );
  }

  function renderMetrics(metrics) {
    const fields = [
      ['status.total', 'total'], ['status.queued', 'auto_approved_queued'],
      ['status.review', 'manual_review'], ['status.invited', 'invited'], ['status.rejected', 'rejected'],
    ];
    return '<p>' + fields.map(function ([label, field]) {
      return escapeHtml(tr(label)) + ' <strong>' + escapeHtml(String(metrics[field] ?? '—')) + '</strong>';
    }).join(' · ') + '</p>';
  }

  function renderAdmin() {
    if (!state.adminAuthorized) {
      const message = state.adminAuthorized === null ? 'admin.checking' : 'admin.unavailable';
      return '<h1>' + escapeHtml(tr('admin.title')) + '</h1><p class="alert" role="status">' +
        escapeHtml(tr(message)) + '</p>';
    }
    const apps = state.applications;
    const m = state.config.metrics || {};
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
            '<td><span class="badge warn">' + escapeHtml(applicationStatus(a.status)) + '</span></td>' +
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
      renderMetrics(m) +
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
        if (state.oauthPending) return;
        state.oauthPending = true;
        state.oauthError = '';
        render();
        try {
          // Let the server and OAuth app supply the registered callback.
          const data = await apiJson('/oauth/start', { cache: 'no-store' });
          const destination = new URL(data.authorize_url);
          if (destination.protocol !== 'https:' || destination.username || destination.password) {
            throw new Error('Invalid authorization URL');
          }
          if (state.route === '/early-access') window.location.assign(destination.href);
        } catch (err) {
          state.oauthError = err.code === 'WAIT_OAUTH_CONFIG' ? 'earlyAccess.oauthUnavailable' : 'earlyAccess.oauthError';
        } finally {
          state.oauthPending = false;
          if (state.route === '/early-access') render();
        }
      });
    }

    const lookupForm = document.getElementById('early-access-lookup');
    if (lookupForm) {
      lookupForm.addEventListener('submit', async function (ev) {
        ev.preventDefault();
        const id = document.getElementById('lookup-application-id').value.trim();
        if (!id) return;
        try {
          const data = await apiJson('/status?application_id=' + encodeURIComponent(id), { cache: 'no-store' });
          state.lookupResult = { application: data.found ? data.application : null };
        } catch (_err) {
          state.lookupResult = { error: true };
        }
        if (state.route === '/early-access') render();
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
          state.adminMessage = { isError: false, text: tr('status.invited') + ' · ' + (res.invited ?? '—') };
          await refreshStatus(true);
        } catch (err) {
          state.adminMessage = { isError: true, text: tr(err.code === 'WAIT_APPLE_DEVELOPER_PROGRAM' ? 'download.appleStatusBadge' : 'admin.actionError') };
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
          state.adminMessage = { isError: false, text: tr('admin.updated') };
          await refreshStatus(true);
        } catch (err) {
          state.adminMessage = { isError: true, text: tr('admin.actionError') };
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
    const request = ++statusRequest;
    try {
      const qs = includeApplications ? '?include_applications=1' : '';
      const data = await apiJson('/status' + qs, { cache: 'no-store' });
      if (request !== statusRequest) return;
      const { applications, ...config } = data;
      state.config = Object.assign({}, state.config, config);
      state.statusError = false;
      if (includeApplications) {
        state.adminAuthorized = Array.isArray(applications);
        state.applications = state.adminAuthorized ? applications : [];
      }
    } catch (_err) {
      if (request !== statusRequest) return;
      if (includeApplications) {
        state.adminAuthorized = false;
        state.applications = [];
        state.adminMessage = null;
      } else {
        state.statusError = true;
      }
    }
    render();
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
      const next = normalizeRoutePath(window.location.hash || window.location.pathname);
      if (next === state.route) return;
      if (next === '/admin') state.adminAuthorized = null;
      state.route = next;
      render();
      if (next === '/status' || next === '/admin') refreshStatus(next === '/admin');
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
