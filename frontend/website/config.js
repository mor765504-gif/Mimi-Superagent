(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.MimiSiteConfig = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function (root) {
  'use strict';

  function readMetaBaseUrl() {
    if (typeof document === 'undefined' || !document.querySelector) {
      return '';
    }
    const meta = document.querySelector('meta[name="mimi-site-base-url"]');
    return meta && typeof meta.getAttribute === 'function'
      ? String(meta.getAttribute('content') || '').trim()
      : '';
  }

  function normalizeBaseUrl(raw) {
    const clean = String(raw || '').trim().replace(/\/+$/, '');
    if (!clean) {
      return '';
    }
    try {
      const parsed = new URL(clean);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
        return '';
      }
      return parsed.origin + parsed.pathname.replace(/\/+$/, '');
    } catch (_err) {
      return '';
    }
  }

  function resolveSiteBaseUrl(explicit) {
    if (explicit !== undefined && explicit !== null && String(explicit).trim() !== '') {
      return normalizeBaseUrl(explicit);
    }
    const injected = root && root.__MIMI_CONFIG__ && root.__MIMI_CONFIG__.MIMI_SITE_BASE_URL;
    if (injected) {
      return normalizeBaseUrl(injected);
    }
    if (root && typeof root.MIMI_SITE_BASE_URL === 'string' && root.MIMI_SITE_BASE_URL.trim()) {
      return normalizeBaseUrl(root.MIMI_SITE_BASE_URL);
    }
    if (typeof process !== 'undefined' && process && process.env && process.env.MIMI_SITE_BASE_URL) {
      return normalizeBaseUrl(process.env.MIMI_SITE_BASE_URL);
    }
    const metaVal = readMetaBaseUrl();
    if (metaVal) {
      return normalizeBaseUrl(metaVal);
    }
    return '';
  }

  const MIMI_SITE_BASE_URL = resolveSiteBaseUrl();

  const ROUTES = [
    { path: '/', id: 'home', navKey: 'nav.home' },
    { path: '/mimi', id: 'mimi', navKey: 'nav.mimi' },
    { path: '/download', id: 'download', navKey: 'nav.download' },
    { path: '/early-access', id: 'early-access', navKey: 'nav.earlyAccess' },
    { path: '/docs', id: 'docs', navKey: 'nav.docs' },
    { path: '/privacy', id: 'privacy', navKey: 'nav.privacy' },
    { path: '/status', id: 'status', navKey: 'nav.status' },
    { path: '/admin', id: 'admin', navKey: 'nav.admin' },
  ];

  function resolveApiBase(explicitBase) {
    const base = explicitBase !== undefined ? normalizeBaseUrl(explicitBase) : MIMI_SITE_BASE_URL;
    return (base || '') + '/api/features/early_access';
  }

  function resolveApiUrl(endpoint, explicitBase) {
    const cleanEndpoint = String(endpoint || '').startsWith('/') ? endpoint : '/' + String(endpoint || '');
    return resolveApiBase(explicitBase) + cleanEndpoint;
  }

  return {
    MIMI_SITE_BASE_URL,
    ROUTES,
    normalizeBaseUrl,
    resolveSiteBaseUrl,
    resolveApiBase,
    resolveApiUrl,
  };
});
