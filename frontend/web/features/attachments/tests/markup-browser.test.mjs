import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {readFile, mkdtemp, rm} from 'node:fs/promises';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {promisify} from 'node:util';

const exec = promisify(execFile);
const web = new URL('../../../', import.meta.url);
const chrome = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const fixture = `<!doctype html><meta charset="utf-8">
<div id="host"></div>
<script type="module">
  import {createAttachmentController} from '/web/features/attachments/feature.js';
  document.cookie = 'attachment_preview_fixture=parent; SameSite=Strict';
  const files = {
    html: '<h1>Attachment heading</h1><a href="/preview-probe">Static link label</a>' +
      '<img src="/preview-probe"><meta http-equiv="refresh" content="1;url=/preview-probe">' +
      '<div onclick="this.textContent=1">Static event label</div><script>document.body.dataset.ran=1<' + '/script>',
    svg: '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="16">' +
      '<rect width="24" height="16" fill="blue"/></svg>',
    zip: 'Attachment archived bytes',
  };
  const host = document.querySelector('#host');
  let loaded, downloadBlob;
  const controller = createAttachmentController({
    root: host,
    auth: {authenticated: true, principal: 'local-fixture', allowed_sessions: ['fixture']},
    prototype: {
      call(action, anchor, body) {
        if (action !== 'openMenu') throw new Error('Unexpected action ' + action);
        const template = document.createElement('template');
        template.innerHTML = body;
        const frame = template.content.querySelector('iframe');
        if (frame) loaded = new Promise(resolve => frame.addEventListener('load', resolve, {once: true}));
        host.replaceChildren(template.content);
      },
    },
  }, {url: {
    createObjectURL(blob) {
      downloadBlob = blob;
      return URL.createObjectURL(blob);
    },
    revokeObjectURL: value => URL.revokeObjectURL(value),
  }, client: {async original({session_id, request_key, preview}) {
    if (session_id !== 'fixture' || preview !== '1') throw new Error('Expected authorized preview request');
    const content = files[request_key];
    const bytes = new TextEncoder().encode(content);
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return {
      bytes: bytes.length,
      content_base64: btoa(content),
      preview_error: request_key === 'zip' ? 'archive_preview_limit' : null,
      material_ref: {
        source_ref: {session_id}, sha256: new Uint8Array(digest).toHex(),
        original_name: 'attachment.' + request_key,
        mime: {html: 'text/html', svg: 'image/svg+xml', zip: 'application/zip'}[request_key],
        revision: 'fixture', blob_ref: 'fixture', fetched_at: '2026-11-30T00:00:00Z',
        kind: 'original', locators: [],
      },
    };
  }}});
  const results = {};
  for (const kind of ['html', 'svg']) {
    await controller.openOriginal('fixture', kind);
    await loaded;
    const frame = host.querySelector('iframe');
    const doc = new DOMParser().parseFromString(frame.srcdoc, 'text/html');
    let originBlocked = false;
    try { void frame.contentWindow.document; }
    catch (error) { originBlocked = error.name === 'SecurityError'; }
    const check = {
      opaque: originBlocked && frame.contentDocument === null,
      noCapabilities: frame.getAttribute('sandbox') === '',
      noReferrer: frame.referrerPolicy === 'no-referrer',
      restrictedCsp: doc.querySelector('meta[http-equiv="Content-Security-Policy"]').content.includes("default-src 'none'"),
    };
    if (kind === 'html') {
      check.staticContent = doc.querySelector('h1')?.textContent === 'Attachment heading' &&
        doc.querySelector('a')?.textContent === 'Static link label';
      check.noNavigationOrHandlers = !doc.querySelector('script, [href], [src], [onclick], meta[http-equiv="refresh"]');
    } else {
      const image = new Image();
      image.src = doc.querySelector('img').src;
      await image.decode();
      check.staticContent = image.naturalWidth === 24 && image.naturalHeight === 16;
    }
    results[kind] = check;
  }
  await controller.openOriginal('fixture', 'zip');
  const link = host.querySelector('a[download]');
  results.zip = {
    fallback: !host.querySelector('iframe') && !!host.querySelector('[role="status"]'),
    download: link.download === 'attachment.zip' && link.protocol === 'blob:' &&
      downloadBlob.type === 'application/octet-stream' && downloadBlob.size === files.zip.length,
  };
  controller.dispose();
  host.setAttribute('data-passed',
    String(document.cookie.includes('attachment_preview_fixture=parent') &&
      Object.values(results).every(check => Object.values(check).every(Boolean))));
</script>`;

test('Chromium isolates HTML and SVG attachment previews', async () => {
  let previewRequests = 0;
  const server = createServer(async (req, res) => {
    if (req.url === '/') {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end(fixture);
    } else if (req.url === '/preview-probe') {
      previewRequests += 1;
      res.end();
    } else if (/^\/web\/[a-zA-Z0-9_./-]+\.js$/.test(req.url) && !req.url.includes('..')) {
      try {
        const body = await readFile(new URL(req.url.slice('/web/'.length), web));
        res.setHeader('Content-Type', 'text/javascript');
        res.end(body);
      } catch {
        res.writeHead(404).end();
      }
    } else {
      res.writeHead(404).end();
    }
  });
  const profile = await mkdtemp(join(tmpdir(), 'l42-preview-chromium-'));
  try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const {stdout} = await exec(chrome, [
      '--headless=new', '--disable-background-networking', '--no-first-run',
      '--disable-component-update', '--disable-sync', '--password-store=basic',
      '--use-mock-keychain', `--user-data-dir=${profile}`, '--dump-dom',
      '--virtual-time-budget=10000', `http://127.0.0.1:${server.address().port}/`,
    ], {timeout: 20000});
    assert.match(stdout, /<div id="host" data-passed="true">/);
    assert.equal(previewRequests, 0);
  } finally {
    await new Promise(resolve => server.close(resolve));
    await rm(profile, {recursive: true, force: true, maxRetries: 5});
  }
});
