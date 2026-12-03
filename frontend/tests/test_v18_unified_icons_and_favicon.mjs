import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';

import {
  BRAND_ALIASES,
  BRAND_REGISTRY,
  SYSTEM_REGISTRY,
  getIconResolutionStats,
  resetIconResolutionStats,
  resolveIcon,
  renderIconHTML,
} from '../web/shared/icons/resolve.js';
import {
  EXTENSION_TO_FILETYPE,
  FILETYPE_REGISTRY,
  MIME_TO_FILETYPE,
  renderFileTypeIconHTML,
  resolveFileTypeIcon,
} from '../web/shared/icons/filetype.js';
import {
  MCP_SERVICE_ICON_ALIASES,
  WEBSITE_BRAND_HOSTS,
  brandForWebsite,
  safeSiteFavicon,
} from '../web/shared/icons/site-identity.js';
import { UNSAFE_SVG_PATTERN } from '../web/shared/icons/sanitize.js';
import {
  enqueueSiteFaviconResolution,
  getCachedSiteFavicon,
  resetSiteFaviconClientCache,
} from '../web/shared/icons/site-favicon-client.js';
import { renderActivity } from '../web/shared/activity/index.js';
import { guHTML } from '../web/shared/genui/renderer.js';
import { createWorkspaceNavigator } from '../web/shared/dsh_resources/sidebar-files.js';
import { WorkspaceFilesClient } from '../web/shared/dsh_resources/workspace-files.js';
import { renderDocumentPreview } from '../web/shared/dsh_resources/document-preview.js';
import { createTestDom } from './features/v17p_w09/harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const ICONS_DIR = path.join(FRONTEND_DIR, 'web/assets/icons');

test('All icon assets under assets/icons pass strict SVG sanitization & receipt SHA-256 verification', () => {
  const receipt = JSON.parse(fs.readFileSync(path.join(ICONS_DIR, 'import-receipt-unified-20261201.json'), 'utf8'));
  const manifest = JSON.parse(fs.readFileSync(path.join(ICONS_DIR, 'manifest.json'), 'utf8'));
  const sharedManifest = JSON.parse(fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/icons/manifest.json'), 'utf8'));

  assert.ok(fs.existsSync(path.join(ICONS_DIR, 'licenses/simple-icons-LICENSE.txt')));
  assert.ok(fs.existsSync(path.join(ICONS_DIR, 'licenses/vscode-icons-LICENSE.txt')));
  assert.deepEqual(sharedManifest.namespaces, ['lobe', 'thesvg', 'simple-icons', 'lucide', 'vscode-icons']);

  // Verify every SVG in brand/, filetype/, system/ passes strict sanitization
  const walkSvgs = [];
  for (const sub of ['brand', 'filetype', 'system']) {
    const dir = path.join(ICONS_DIR, sub);
    for (const file of fs.readdirSync(dir)) {
      if (!file.endsWith('.svg')) continue;
      walkSvgs.push(path.join(dir, file));
    }
  }
  assert.ok(walkSvgs.length >= 140);
  for (const svgPath of walkSvgs) {
    const text = fs.readFileSync(svgPath, 'utf8');
    assert.ok(Buffer.byteLength(text, 'utf8') <= 65536, `${svgPath} exceeds 64KB`);
    assert.ok(text.includes('<svg') && text.includes('</svg>'), `${svgPath} missing <svg> root`);
    assert.equal(UNSAFE_SVG_PATTERN.test(text), false, `${svgPath} failed UNSAFE_SVG_PATTERN`);
  }

  // Verify receipt SHA-256 digests and Simple Icons fill="currentColor" normalization
  for (const row of receipt.brand) {
    const p = path.join(ICONS_DIR, 'brand', `${row.id}.svg`);
    const bytes = fs.readFileSync(p);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), row.sha256);
    assert.ok(manifest.brand[row.id]);
    assert.ok(BRAND_REGISTRY[row.id]);
    if (row.upstream === 'simple-icons') {
      const text = bytes.toString('utf8');
      assert.match(text, /<svg[^>]+fill="currentColor"/, `${row.id}.svg must have fill="currentColor"`);
      assert.equal(BRAND_REGISTRY[row.id].monochrome, true);
    }
  }
  for (const row of receipt.filetype) {
    const p = path.join(ICONS_DIR, 'filetype', `${row.id}.svg`);
    const bytes = fs.readFileSync(p);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), row.sha256);
    assert.ok(manifest.filetype[row.id]);
    assert.ok(FILETYPE_REGISTRY[row.id]);
  }
  for (const row of receipt.system) {
    const p = path.join(ICONS_DIR, 'system', `${row.id}.svg`);
    const bytes = fs.readFileSync(p);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), row.sha256);
    assert.ok(manifest.system[row.id]);
    assert.ok(SYSTEM_REGISTRY[row.id]);
  }
});

test('Iconify-compatible local namespace resolution & honest brandHit/genericFallback accounting', () => {
  resetIconResolutionStats();

  const siLinear = resolveIcon('simple-icons:linear');
  assert.equal(siLinear.src, '/web/assets/icons/brand/linear.svg');
  assert.equal(siLinear.source, 'brand_local');
  assert.equal(siLinear.brandHit, true);
  assert.equal(siLinear.genericFallback, false);
  assert.equal(siLinear.monochrome, true);

  const thesvgSlack = resolveIcon('thesvg:slack');
  assert.equal(thesvgSlack.src, '/web/assets/icons/brand/slack.svg');
  assert.equal(thesvgSlack.source, 'brand_local');
  assert.equal(thesvgSlack.brandHit, true);

  const lobeGroq = resolveIcon('lobe:groq');
  assert.equal(lobeGroq.src, '/web/assets/icons/brand/groq.svg');
  assert.equal(lobeGroq.brandHit, true);

  const lucideFile = resolveIcon('lucide:file');
  assert.equal(lucideFile.src, '/web/assets/icons/system/file.svg');
  assert.equal(lucideFile.source, 'system_fallback');
  assert.equal(lucideFile.brandHit, false);
  assert.equal(lucideFile.genericFallback, true);

  const vscPdf = resolveIcon('vscode-icons:pdf');
  assert.equal(vscPdf.src, '/web/assets/icons/filetype/pdf.svg');
  assert.equal(vscPdf.source, 'filetype_local');
  assert.equal(vscPdf.brandHit, false);
  assert.equal(vscPdf.genericFallback, false);

  const vscPyUpstream = resolveIcon('vscode-icons:file_type_python');
  assert.equal(vscPyUpstream.src, '/web/assets/icons/filetype/python.svg');
  assert.equal(vscPyUpstream.source, 'filetype_local');

  const unknownNs = resolveIcon('simple-icons:definitely-missing-slug-999');
  assert.equal(unknownNs.src, '/web/assets/icons/system/generic.svg');
  assert.equal(unknownNs.source, 'system_fallback');
  assert.equal(unknownNs.brandHit, false);
  assert.equal(unknownNs.genericFallback, true);

  // Aliases & exact website host mapping
  assert.equal(resolveIcon('aliyun').src, '/web/assets/icons/brand/alibabacloud.svg');
  assert.equal(resolveIcon({ service_id: 'aliyun_pds', kind: 'service' }).src, '/web/assets/icons/brand/alibabacloud.svg');
  assert.equal(resolveIcon({ service_id: 'shopify_shop', kind: 'service' }).brand_scope, 'vendor');
  assert.equal(resolveIcon('grok').src, '/web/assets/icons/brand/xai.svg');
  assert.equal(BRAND_ALIASES.k8s, 'kubernetes');
  assert.equal(MCP_SERVICE_ICON_ALIASES.aliyun, 'alibabacloud');

  assert.equal(brandForWebsite('linear.app'), 'linear');
  assert.equal(brandForWebsite('slack.com'), 'slack');
  assert.equal(brandForWebsite('arxiv.org'), 'arxiv');
  assert.equal(brandForWebsite('linear.app.evil.example'), '');
  assert.equal(WEBSITE_BRAND_HOSTS['x.ai'], 'xai');

  const stats = getIconResolutionStats();
  assert.ok(stats.brandHits >= 6);
  assert.ok(stats.genericFallbacks >= 2);
});

test('Payment identities resolve offline to the pinned PNGs or an honest functional fallback', (t) => {
  const manifest = JSON.parse(fs.readFileSync(path.join(ICONS_DIR, 'manifest.json'), 'utf8'));
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw new Error('expected offline resolution'); });
  for (const [id, network, filename] of [
    ['visa', 'visa', 'creditcard_visa.png'],
    ['visa_intelligent_commerce', 'visa', 'creditcard_visa.png'],
    ['mastercard', 'mastercard', 'creditcard_mastercard.png'],
    ['mastercard_agent_pay', 'mastercard', 'creditcard_mastercard.png'],
    ['unionpay', 'unionpay', 'unionpay.png'],
  ]) {
    const resolved = resolveIcon({ id });
    assert.equal(resolved.src, `/web/assets/icons/payment/${filename}`);
    assert.equal(resolved.source, 'brand_local');
    assert.equal(resolved.brand_scope, id === network ? 'identity' : 'vendor');
    assert.equal(resolved.brandHit, true);
    assert.equal(resolved.genericFallback, false);
    assert.equal(resolved.upstream, `${manifest.payment.repo}@${manifest.payment.commit}`);
    const entry = manifest.payment.icons[network];
    assert.equal(resolved.src, entry.path);
    const png = fs.readFileSync(path.join(ICONS_DIR, 'payment', filename));
    assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
    assert.equal(createHash('sha256').update(png).digest('hex'), entry.sha256);
    assert.ok(renderIconHTML({ id }).includes(`src="${resolved.src}"`));
  }
  for (const id of ['paypal', 'stripe', 'shopify']) {
    const resolved = resolveIcon({ id, kind: 'payment' });
    assert.equal(resolved.src, `/web/assets/icons/brand/${id}.svg`);
    assert.equal(resolved.brandHit, true);
  }
  for (const id of ['alipay', 'wechat_pay', 'apple_pay']) {
    const resolved = resolveIcon({ id });
    assert.equal(resolved.id, 'creditcard');
    assert.equal(resolved.source, 'system_fallback');
    assert.equal(resolved.brandHit, false);
    assert.equal(resolved.genericFallback, true);
    assert.match(renderIconHTML({ id }), /data-icon-id="creditcard".*<svg.*<rect/);
    assert.equal(UNSAFE_SVG_PATTERN.test(resolved.inlineSvg), false);
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test('VSCode Icons filetype.js & DSH + prototype.js Library wiring', async () => {
  assert.equal(EXTENSION_TO_FILETYPE.py, 'python');
  assert.equal(EXTENSION_TO_FILETYPE['tar.gz'], 'archive');
  assert.equal(MIME_TO_FILETYPE['application/pdf'], 'pdf');

  const pdfIcon = resolveFileTypeIcon('方法课笔记.pdf');
  assert.equal(pdfIcon.src, '/web/assets/icons/filetype/pdf.svg');
  assert.equal(pdfIcon.fallbackSrc, '/web/assets/icons/system/file.svg');
  assert.equal(pdfIcon.source, 'filetype_local');
  assert.equal(pdfIcon.brandHit, false);
  assert.equal(pdfIcon.genericFallback, false);

  const dirClosed = resolveFileTypeIcon('src', { isDirectory: true, open: false });
  const dirOpen = resolveFileTypeIcon('src', { isDirectory: true, open: true });
  assert.equal(dirClosed.src, '/web/assets/icons/filetype/folder.svg');
  assert.equal(dirOpen.src, '/web/assets/icons/filetype/folder-open.svg');

  const unknownFile = resolveFileTypeIcon('mystery.xyz123');
  assert.equal(unknownFile.src, '/web/assets/icons/filetype/default-file.svg');
  assert.equal(unknownFile.fallbackSrc, '/web/assets/icons/system/file.svg');
  assert.equal(unknownFile.genericFallback, true);

  // 1. sidebar-files.js navigator renders VSCode icons
  const { doc } = createTestDom({ lang: 'en' });
  const nav = createWorkspaceNavigator({
    doc,
    filesClient: {
      async list() {
        return {
          root: '/ws',
          entries: [
            { name: 'docs', type: 'directory' },
            { name: 'report.pdf', type: 'file', size: 120 },
            { name: 'main.py', type: 'file', size: 42 },
          ],
        };
      },
    },
  });
  await nav.openSession('s1');
  const treeHtml = nav.renderHTML();
  assert.match(treeHtml, /\/web\/assets\/icons\/filetype\/folder-open\.svg|\/web\/assets\/icons\/filetype\/folder\.svg/);
  assert.match(treeHtml, /\/web\/assets\/icons\/filetype\/pdf\.svg/);
  assert.match(treeHtml, /\/web\/assets\/icons\/filetype\/python\.svg/);

  // 2. workspace-files.js enriches listed entries with icon descriptor
  const wsClient = new WorkspaceFilesClient(async () => ({
    root: '/ws',
    entries: [{ name: 'schema.sql', type: 'file' }, { name: 'assets', type: 'directory' }],
  }));
  const listed = await wsClient.list('s1');
  assert.equal(listed.entries[0].icon.src, '/web/assets/icons/filetype/sql.svg');
  assert.equal(listed.entries[1].icon.src, '/web/assets/icons/filetype/folder.svg');

  // 3. document-preview.js attaches resolved filetype icon metadata
  const preview = await renderDocumentPreview({ name: 'notes.md', text: '# Hello\n' });
  assert.equal(preview.icon.src, '/web/assets/icons/filetype/markdown.svg');
  assert.equal(preview.icon.source, 'filetype_local');

  // 4. prototype.js Library wiring uses renderFileTypeIconHTML and preserves frozen R2 .plain-row structure
  const protoSrc = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shell/prototype.js'), 'utf8');
  assert.match(protoSrc, /renderFileTypeIconHTML/);
  assert.match(protoSrc, /class="plain-row".*class="row-icon".*class="row-body".*class="row-spacer".*class="row-end"/s);
  assert.match(renderFileTypeIconHTML('meeting_note.m4a', { size: 18, ariaHidden: true }), /\/web\/assets\/icons\/filetype\/audio\.svg/);

  // 5. spinners.js remains completely untouched by W23 workstream
  const spinnersSrc = fs.readFileSync(path.join(FRONTEND_DIR, 'web/shared/activity/spinners.js'), 'utf8');
  assert.match(spinnersSrc, /n3r4zzurr0\/svg-spinners/);
});

test('Lazy client-side favicon enrichment in activity & GenUI deduplicates, validates via safeSiteFavicon, and skips known brands', async () => {
  resetSiteFaviconClientCache();
  const { doc, root } = createTestDom({ lang: 'en' });
  const digest = 'a'.repeat(64);
  const cachedPath = `/cache/site-icons/${digest}.png`;
  const requests = [];

  const mockFetch = async (url, init) => {
    requests.push({ url, body: JSON.parse(init.body) });
    return {
      ok: true,
      async json() {
        return {
          items: requests[requests.length - 1].body.items.map((it) => {
            if (it.source_url.includes('custom-journal.org')) {
              return {
                host: 'custom-journal.org',
                favicon_host: 'custom-journal.org',
                cached_favicon_url: cachedPath,
                source: 'cached_favicon',
              };
            }
            if (it.source_url.includes('spoofed-reply.org')) {
              // Host mismatch or remote URL must be rejected by safeSiteFavicon
              return {
                host: 'spoofed-reply.org',
                favicon_host: 'other-host.org',
                cached_favicon_url: 'https://evil.example/track.png',
                source: 'cached_favicon',
              };
            }
            return { host: '', favicon_host: null, cached_favicon_url: null, source: 'system_fallback' };
          }),
        };
      },
    };
  };

  // Render activity with 1 known brand (github.com), 2 pills/list items for custom-journal.org, and 1 spoofed-reply.org
  const container = doc.createElement('div');
  root.append(container);
  renderActivity(
    {
      activity_id: 'act-fav-1',
      type: 'search',
      status: 'completed',
      sources: [
        { title: 'GitHub Repo', url: 'https://github.com/a/b', domain: 'github.com' },
        { title: 'Custom Journal A', url: 'https://custom-journal.org/paper/1', domain: 'custom-journal.org' },
        { title: 'Spoofed Reply', url: 'https://spoofed-reply.org/post', domain: 'spoofed-reply.org' },
      ],
    },
    container,
    { document: doc, resolveIcon, fetchFn: mockFetch },
  );

  // Wait for queued microtask batch flush
  await new Promise((r) => setTimeout(r, 15));

  assert.equal(requests.length, 1, 'Multiple unknown domains must coalesce into one batch request');
  const sentUrls = requests[0].body.items.map((x) => x.source_url);
  assert.equal(sentUrls.some((u) => u.includes('github.com')), false, 'WEBSITE_BRAND_HOSTS must not trigger network fetch');
  assert.equal(sentUrls.filter((u) => u.includes('custom-journal.org')).length, 1, 'Duplicate hosts must be deduplicated');

  // Verify custom-journal.org icon swapped to validated cachedPath
  const updatedImgs = container.querySelectorAll('[data-site-favicon-host="custom-journal.org"] img');
  assert.ok(updatedImgs.length >= 1);
  for (const img of updatedImgs) {
    assert.equal(img.getAttribute('src'), cachedPath);
    assert.equal(img.getAttribute('data-icon-source'), 'cached_favicon');
  }

  // Verify spoofed-reply.org rejected invalid favicon and kept globe.svg fallback
  const spoofedImgs = container.querySelectorAll('[data-site-favicon-host="spoofed-reply.org"] img');
  assert.ok(spoofedImgs.length >= 1);
  for (const img of spoofedImgs) {
    assert.equal(img.getAttribute('src'), '/web/assets/icons/system/globe.svg');
  }

  // Verify GenUI Sources reuses client cache synchronously on subsequent render
  assert.equal(getCachedSiteFavicon('custom-journal.org')?.cached_favicon_url, cachedPath);
  const refsMap = {
    'src:1': { kind: 'source', status: 'active', verified: true, source_url: 'https://custom-journal.org/paper/2', title: 'Paper 2' },
    'src:2': { kind: 'source', status: 'active', verified: true, source_url: 'https://another-unseen.org/doc', title: 'Doc 2' },
  };
  const genuiFetchCalls = [];
  const html = guHTML({
    id: 'm-sources',
    session_id: 's1',
    ui: {
      src: '<Sources title="Refs" refs="src:1|src:2" />',
      S: { __cl: {} },
      resolveRef: (ref) => refsMap[ref] || null,
      fetchFn: async (url, init) => {
        genuiFetchCalls.push(JSON.parse(init.body));
        return {
          ok: true,
          async json() {
            return { items: [{ host: 'another-unseen.org', favicon_host: 'another-unseen.org', cached_favicon_url: `/cache/site-icons/${'b'.repeat(64)}.png`, source: 'cached_favicon' }] };
          },
        };
      },
      done: true,
    },
  });
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(html.includes(cachedPath), 'GenUI Sources reuses validated client-cached favicon');
  assert.equal(genuiFetchCalls.length, 1, 'GenUI Sources enqueues lazy resolution only for uncached unknown domains');
  assert.equal(genuiFetchCalls[0].items.length, 1);
  assert.equal(genuiFetchCalls[0].items[0].source_url, 'https://another-unseen.org/doc');
  assert.ok(renderIconHTML({ kind: 'source', url: 'https://unknown-site.org/p' }).includes('data-site-favicon-host="unknown-site.org"'));

  // Offline / failed fetch leaves globe.svg intact without throwing
  resetSiteFaviconClientCache();
  assert.equal(safeSiteFavicon(cachedPath, 'custom-journal.org', 'custom-journal.org'), cachedPath);
  const queued = enqueueSiteFaviconResolution(
    [{ host: 'offline-site.org', source_url: 'https://offline-site.org/a' }],
    { fetchFn: async () => { throw new Error('offline'); } },
  );
  assert.equal(queued, true);
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(getCachedSiteFavicon('offline-site.org'), null);
});

test('Lazy favicon cache retries failures, expires hits and invalidates failed images', async (t) => {
  resetSiteFaviconClientCache();
  t.after(resetSiteFaviconClientCache);
  let now = 1_000;
  t.mock.method(Date, 'now', () => now);
  const { doc } = createTestDom({ lang: 'en' });
  let element = doc.createElement('img');
  const host = 'public-docs.org';
  const url = `https://${host}/guide`;
  const cachedPath = `/cache/site-icons/${'c'.repeat(64)}.png`;
  let calls = 0;
  const fetchFn = async () => {
    calls += 1;
    const src = calls === 1 ? 'data:image/svg+xml,<svg></svg>' : cachedPath;
    return {
      ok: true,
      async json() { return { items: [{ favicon_host: host, cached_favicon_url: src }] }; },
    };
  };
  const enqueue = () => enqueueSiteFaviconResolution([{ source_url: url, element }], { fetchFn });
  const flush = () => new Promise(resolve => setImmediate(resolve));

  assert.equal(enqueue(), true);
  await flush();
  assert.equal(getCachedSiteFavicon(host), null);
  assert.equal(enqueue(), false);

  now += 60_000;
  assert.equal(enqueue(), true);
  await flush();
  assert.equal(getCachedSiteFavicon(host).cached_favicon_url, cachedPath);
  assert.equal(element.getAttribute('src'), cachedPath);
  // A subsequent render can insert the cached path before enrichment runs.
  element = doc.createElement('img');
  element.setAttribute('src', cachedPath);
  assert.equal(enqueue(), false);
  element.dispatchEvent({ type: 'error', target: element });
  assert.equal(element.getAttribute('src'), '/web/assets/icons/system/globe.svg');
  assert.equal(getCachedSiteFavicon(host), null);
  assert.equal(enqueue(), true);
  await flush();
  assert.equal(element.getAttribute('src'), cachedPath);

  now += 3_600_000;
  assert.equal(getCachedSiteFavicon(host), null);
  assert.equal(enqueue(), true);
  await flush();
  assert.equal(calls, 4);
});

test('Resetting the favicon cache discards outdated in-flight responses', async (t) => {
  resetSiteFaviconClientCache();
  t.after(resetSiteFaviconClientCache);
  const host = 'public-docs.org';
  const items = [{ source_url: `https://${host}/` }];
  let finish;
  const pendingResponse = new Promise(resolve => { finish = resolve; });
  const flush = () => new Promise(resolve => setImmediate(resolve));
  assert.equal(enqueueSiteFaviconResolution(items, { fetchFn: () => pendingResponse }), true);
  await flush();
  resetSiteFaviconClientCache();
  finish({
    ok: true,
    async json() {
      return { items: [{ favicon_host: host, cached_favicon_url: `/cache/site-icons/${'d'.repeat(64)}.png` }] };
    },
  });
  await flush();
  assert.equal(getCachedSiteFavicon(host), null);
});
