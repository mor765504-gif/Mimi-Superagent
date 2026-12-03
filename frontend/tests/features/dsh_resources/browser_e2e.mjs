// Real Headless Chrome + Real server.app HTTP E2E Test for Mimi DSH Resource System
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '../../..');
const REPO_ROOT = path.resolve(FRONTEND_DIR, '..');
const CHROME_BIN = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const PYTHON_BIN = process.env.MIMI_TEST_PYTHON || 'python3';

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) {
    c ^= buf[i];
    for (let k = 0; k < 8; k += 1) c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function buildZip(entriesObj) {
  const localParts = [];
  const cdParts = [];
  let offset = 0;
  for (const [name, raw] of Object.entries(entriesObj)) {
    const nameBuf = Buffer.from(name, 'utf8');
    const dataBuf = Buffer.isBuffer(raw) ? raw : Buffer.from(raw, 'utf8');
    const compBuf = zlib.deflateRawSync(dataBuf);
    const crc = crc32(dataBuf);
    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0);
    lh.writeUInt16LE(20, 4);
    lh.writeUInt16LE(8, 8);
    lh.writeUInt32LE(crc, 14);
    lh.writeUInt32LE(compBuf.length, 18);
    lh.writeUInt32LE(dataBuf.length, 22);
    lh.writeUInt16LE(nameBuf.length, 26);
    localParts.push(lh, nameBuf, compBuf);
    const cd = Buffer.alloc(46);
    cd.writeUInt32LE(0x02014b50, 0);
    cd.writeUInt16LE(20, 4);
    cd.writeUInt16LE(20, 6);
    cd.writeUInt16LE(8, 10);
    cd.writeUInt32LE(crc, 16);
    cd.writeUInt32LE(compBuf.length, 20);
    cd.writeUInt32LE(dataBuf.length, 24);
    cd.writeUInt16LE(nameBuf.length, 28);
    cd.writeUInt32LE(offset, 42);
    cdParts.push(cd, nameBuf);
    offset += lh.length + nameBuf.length + compBuf.length;
  }
  const cdBuf = Buffer.concat(cdParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(Object.keys(entriesObj).length, 8);
  eocd.writeUInt16LE(Object.keys(entriesObj).length, 10);
  eocd.writeUInt32LE(cdBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...localParts, cdBuf, eocd]);
}

async function waitFor(fn, label, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const val = await fn();
      if (val) return val;
    } catch {}
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`Timeout waiting for ${label}`);
}

const tmpDir = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'mimi-dsh-e2e-')));
const wsDir = path.join(tmpDir, 'ws-e2e');
const outsideDir = path.join(tmpDir, 'outside');
const chromeProfileDir = path.join(tmpDir, 'chrome-profile');
fs.mkdirSync(path.join(wsDir, 'src'), { recursive: true });
fs.mkdirSync(outsideDir, { recursive: true });
fs.mkdirSync(chromeProfileDir, { recursive: true });

fs.writeFileSync(
  path.join(wsDir, 'src', 'app.py'),
  'def alpha():\n    x = 1\n    y = 2\n    return x + y  # target line 4\n',
);
fs.writeFileSync(path.join(wsDir, 'report.csv'), 'metric,value\nlatency_ms,0042\n');
fs.writeFileSync(path.join(wsDir, 'notes.md'), '---\ntitle: Field Notes\n---\n# Section One\n\nVerified **Doxa** summary.\n');
fs.writeFileSync(path.join(wsDir, 'chart.svg'), '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="80"><circle cx="40" cy="40" r="30"/></svg>');
fs.writeFileSync(path.join(wsDir, 'bundle.zip'), buildZip({ 'hello.txt': 'zip-entry-ok', 'sub/data.json': '{"ok":true}' }));
fs.writeFileSync(
  path.join(wsDir, 'sheet.xlsx'),
  buildZip({
    'xl/workbook.xml': '<workbook><sheets><sheet name="Summary" sheetId="1"/></sheets></workbook>',
    'xl/sharedStrings.xml': '<sst><si><t>Budget</t></si></sst>',
    'xl/worksheets/sheet1.xml': '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData><conditionalFormatting/></worksheet>',
  }),
);
fs.writeFileSync(path.join(outsideDir, 'secret.txt'), 'OUTSIDE_SECRET');
fs.symlinkSync(path.join(outsideDir, 'secret.txt'), path.join(wsDir, 'escape.txt'));

// Spawn real frontend/server/app.py HTTP server with attachments + workspace_roots
const pyScript = `
import json, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path[:0] = [${JSON.stringify(FRONTEND_DIR)}, ${JSON.stringify(REPO_ROOT)}, ${JSON.stringify(path.join(REPO_ROOT, 'core'))}]
from server.app import App, create_server
from server.features.mimi_memory.feature import MemoryBackend
from assisthub_core.memory_service import MemoryService, bind_host_memory
from assisthub_core.store import Store
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

writer = PdfWriter()
page = writer.add_blank_page(width=595, height=842)
page[NameObject('/Resources')] = DictionaryObject({
    NameObject('/Font'): DictionaryObject({
        NameObject('/F1'): DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        }),
    }),
})
content = DecodedStreamObject()
content.set_data(b'BT /F1 18 Tf 40 740 Td (Mimi PDF E2E Text) Tj ET')
page[NameObject('/Contents')] = writer._add_object(content.flate_encode())
with (Path(${JSON.stringify(wsDir)}) / 'sample.pdf').open('wb') as pdf:
    writer.write(pdf)

app = App(root=Path(${JSON.stringify(FRONTEND_DIR)}), fixture=True)
app.auth_provider = lambda req: {
    'authenticated': True,
    'principal': 'e2e-owner',
    'profile': 'default',
    'allowed_sessions': ['sess-e2e'],
    'allowed_seats': [],
}
app.services['workspace_roots'] = {('e2e-owner', 'default', 'sess-e2e'): Path(${JSON.stringify(wsDir)})}
state_root = Path(${JSON.stringify(tmpDir)})
store = Store(state_root / 'memory.db', state_root / 'memory-blobs')
grant = dict(principal='e2e-owner', profile='default', owner_ref='test-owner',
             scope='shared:preferences', selector='test-memory', read=True, write=True)
memory = MemoryService(store, {'test-memory': {k: grant[k] for k in ('owner_ref', 'scope', 'read', 'write')}},
                       lambda: datetime.now(timezone.utc), recovery_guard=bind_host_memory(store, provision=True))

class MemoryClient:
    def memory(self, operation, args, *, selector):
        return memory.call(operation, args, selector)

backend = MemoryBackend(MemoryClient(), [grant])
seed = backend.mutate(dict(authenticated=True, principal='e2e-owner', profile='default'), 'remember',
                      dict(scope=grant['scope'], subject_key='doxa-closure', summary='Real Core memory fact',
                           request_key='e2e:seed', expected_version=0, expected_scope_revision='0'))
assert seed['receipt']['applied'] is True, seed
app.services['mimi_memory'] = backend
app.register_features()
server = create_server(app, port=0)
print(json.dumps({'port': server.server_port}), flush=True)
server.serve_forever()
`;

let serverProc = null;
let chromeProc = null;
let ws = null;

try {
  serverProc = spawn(PYTHON_BIN, ['-c', pyScript], { stdio: ['ignore', 'pipe', 'pipe'] });
  const serverInfo = await new Promise((resolve, reject) => {
    let buf = '';
    const timer = setTimeout(() => reject(new Error('Server boot timeout')), 10000);
    serverProc.once('error', (error) => { clearTimeout(timer); reject(error); });
    serverProc.once('exit', (code, signal) => {
      clearTimeout(timer);
      reject(new Error(`DSH test server exited during startup (${code ?? signal})`));
    });
    serverProc.stdout.on('data', (chunk) => {
      buf += chunk.toString();
      const line = buf.split('\n')[0].trim();
      if (line.startsWith('{')) {
        clearTimeout(timer);
        resolve(JSON.parse(line));
      }
    });
    serverProc.stderr.on('data', (d) => {
      if (d.toString().includes('Error')) process.stderr.write(d);
    });
  });

  const baseUrl = `http://127.0.0.1:${serverInfo.port}`;
  const cdpPort = 19390 + (serverInfo.port % 500);
  chromeProc = spawn(
    CHROME_BIN,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-sandbox',
      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-background-networking',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${chromeProfileDir}`,
      'about:blank',
    ],
    { stdio: 'ignore' },
  );

  const pages = await waitFor(async () => {
    const res = await fetch(`http://127.0.0.1:${cdpPort}/json/list`);
    const list = await res.json();
    return list.find((p) => p.type === 'page') ? list : null;
  }, 'Chrome CDP');

  const pageTarget = pages.find((p) => p.type === 'page');
  ws = new WebSocket(pageTarget.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

  let seq = 0;
  const pending = new Map();
  const exceptions = [];
  const pendingUrls = new Map();
  const consoleMsgs = [];
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id) {
      const p = pending.get(msg.id);
      if (!p) return;
      pending.delete(msg.id);
      clearTimeout(p.timer);
      if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
      else p.resolve(msg.result);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      exceptions.push(msg.params.exceptionDetails);
    } else if (msg.method === 'Runtime.consoleAPICalled') {
      consoleMsgs.push(msg.params.args?.map((a) => a.value ?? a.description).join(' '));
    } else if (msg.method === 'Network.requestWillBeSent') {
      pendingUrls.set(msg.params.requestId, msg.params.request.url);
    } else if (msg.method === 'Network.loadingFinished' || msg.method === 'Network.loadingFailed') {
      pendingUrls.delete(msg.params.requestId);
    }
  };
  const cdp = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++seq;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout ${method}`)); }, 15000);
      pending.set(id, { resolve, reject, timer });
      ws.send(JSON.stringify({ id, method, params }));
    });
  const evalJs = async (expression) => {
    const res = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) throw new Error(JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  };

  await cdp('Runtime.enable');
  await cdp('Page.enable');
  await cdp('Network.enable');
  await cdp('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await cdp('Page.navigate', { url: `${baseUrl}/` });
  try {
    await waitFor(() => evalJs('window.ui26?.ready === true'), 'window.ui26.ready', 20000);
  } catch (err) {
    const diag = await evalJs('({ ready: window.ui26?.ready, text: document.body?.innerText?.slice(0, 400), href: location.href })').catch(() => null);
    throw new Error(`${err.message}; diag=${JSON.stringify(diag)}; pendingUrls=${JSON.stringify([...pendingUrls.values()])}; console=${JSON.stringify(consoleMsgs)}; exceptions=${JSON.stringify(exceptions)}`);
  }

  // Ensure attachments feature (and DSH resource controller) is mounted
  await evalJs('window.ui26.ctx.dispatch("attachments:set-session", { session_id: "sess-e2e" }).catch(() => null); true');
  const mountedOk = await evalJs(`(async () => {
    const { mountMimiResourceHost, getMimiResourceController } = await import('/web/shared/dsh_resources/mimi-router.js');
    let ctrl = getMimiResourceController(window.ui26.ctx);
    if (!ctrl) ctrl = mountMimiResourceHost(window.ui26.ctx, { sessionId: 'sess-e2e' });
    ctrl.setSession('sess-e2e');
    window.__dshCtrl = ctrl;
    return Boolean(ctrl);
  })()`);
  assert.equal(mountedOk, true);

  // Set real chat scroll position & draft text
  await evalJs(`(() => {
    const thread = document.querySelector('#thread');
    const scroll = document.querySelector('#scroll');
    const input = document.querySelector('#input');
    for (let i = 0; i < 40; i++) {
      const d = document.createElement('div');
      d.className = 'bub';
      d.textContent = 'Chat message ' + i;
      thread.appendChild(d);
    }
    scroll.scrollTop = 320;
    input.value = 'Keep my draft!';
    const link = document.createElement('a');
    link.href = 'mimi-resource://file/session/sess-e2e/src/app.py#L4';
    link.textContent = 'Open app.py:4';
    link.id = 'e2e-link-py';
    thread.appendChild(link);
    return scroll.scrollTop;
  })()`);
  const preScroll = await evalJs('document.querySelector("#scroll").scrollTop');
  assert.ok(preScroll > 0, 'scrollTop should be > 0 before opening');

  // 1. Click mimi-resource:// link -> opens code preview with line 4 marked, preserves scroll & draft
  await evalJs('document.querySelector("#e2e-link-py").click()');
  try {
    await waitFor(() => evalJs('document.querySelector("[data-textpreview-line=\\"4\\"]") !== null'), 'app.py preview');
  } catch (error) {
    const panel = await evalJs('document.querySelector("#p-body")?.textContent?.slice(0, 400)');
    throw new Error(`${error.message}; panel=${panel}; console=${JSON.stringify(consoleMsgs)}; exceptions=${JSON.stringify(exceptions)}`);
  }
  const pyCheck = await evalJs(`({
    text: document.querySelector('#p-body')?.textContent || '',
    markedLine: document.querySelector('[data-textpreview-line="4"]')?.classList.contains('is-line-marked'),
    scrollTop: document.querySelector('#scroll').scrollTop,
    draft: document.querySelector('#input').value,
    expanded: document.querySelector('#app').dataset.dshResourceOpen,
  })`);
  assert.match(pyCheck.text, /target line 4/);
  assert.equal(pyCheck.markedLine, true);
  assert.equal(pyCheck.scrollTop, preScroll);
  assert.equal(pyCheck.draft, 'Keep my draft!');
  assert.equal(pyCheck.expanded, 'true');

  // 2. Open CSV -> Table + Raw toggle
  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/report.csv")');
  await waitFor(() => evalJs('document.querySelector("[data-dsh-csv-table]") !== null'), 'csv table');
  assert.match(await evalJs('document.querySelector("[data-dsh-csv-table]").textContent'), /0042/);
  await evalJs('document.querySelector("[data-dsh-act=\\"set-mode\\"][data-mode=\\"raw\\"]").click()');
  await waitFor(() => evalJs('document.querySelector("[data-textpreview-line=\\"2\\"]") !== null'), 'csv raw');

  // 3. Open Markdown, XLSX, PDF, ZIP, Concept
  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/notes.md")');
  await waitFor(() => evalJs('document.querySelector(".dsh-markdown-body")?.textContent?.includes("Field Notes") || document.querySelector(".dsh-markdown-body")?.textContent?.includes("Section One")'), 'markdown');

  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/sheet.xlsx")');
  await waitFor(() => evalJs('document.querySelector("[data-dsh-excel-limits]") !== null'), 'excel limits');
  assert.match(await evalJs('document.querySelector("#p-body").textContent'), /Budget/);

  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/sample.pdf")');
  await waitFor(() => evalJs('document.querySelector("[data-dsh-pdf-text]") !== null'), 'pdf shell');
  assert.match(await evalJs('document.querySelector("[data-dsh-pdf-text]").textContent'), /Mimi PDF E2E Text/);
  const pdf = await evalJs(`(() => {
    const frame = document.querySelector('.dsh-pdf-frame');
    const body = document.querySelector('[data-dsh-doc-body]');
    return { hash: new URL(frame.src).hash, frame: frame.getBoundingClientRect().width, body: body.clientWidth };
  })()`);
  assert.equal(pdf.hash, '#page=1&view=FitH&zoom=page-width');
  assert.ok(pdf.frame > 0 && pdf.frame <= pdf.body && pdf.body < 400, JSON.stringify(pdf));
  await evalJs(`document.querySelector('[data-dsh-act="pdf-actual-size"]').click()`);
  await waitFor(() => evalJs('document.querySelector(".dsh-pdf-frame").src.endsWith("#page=1&zoom=100")'), 'PDF 100%');


  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/bundle.zip")');
  await waitFor(() => evalJs('document.querySelector(".dsh-archive-toc") !== null'), 'zip toc');
  assert.match(await evalJs('document.querySelector(".dsh-archive-toc").textContent'), /hello\.txt/);

  await evalJs('window.__dshCtrl.openResource("mimi-resource://concept/doxa-closure?title=Doxa&summary=Verified")');
  await waitFor(() => evalJs('document.querySelector("[data-dsh-entity=\\"concept\\"]") !== null'), 'concept entity');

  assert.match(await evalJs('document.querySelector("[data-dsh-entity=concept]").textContent'), /Real Core memory fact/);

  // 4. Verify cross-session and symlink escape fail closed
  const crossDenied = await evalJs(`window.__dshCtrl.openResource("mimi-resource://file/session/sess-other/secret.txt").then(() => "ALLOWED", err => err.code)`);
  assert.equal(crossDenied, 'SESSION_SCOPE_MISMATCH');

  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/escape.txt")');
  await waitFor(() => evalJs('document.querySelector(".dsh-notice.is-error")?.textContent?.includes("symlink_escape_forbidden")'), 'symlink escape error');

  // 5. Close preview -> scrollTop & draft preserved
  await evalJs('document.querySelector("[data-dsh-act=\\"close-all\\"]").click()');
  await waitFor(() => evalJs('!document.querySelector("[data-dsh-viewport]")'), 'closed viewport');
  assert.equal(await evalJs('document.querySelector("#scroll").scrollTop'), preScroll);
  assert.equal(await evalJs('document.querySelector("#input").value'), 'Keep my draft!');

  // 6. Mobile responsive viewport (390x844) -> zero horizontal overflow
  await cdp('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await evalJs('window.__dshCtrl.openResource("mimi-resource://file/session/sess-e2e/notes.md")');
  try {
    await waitFor(() => evalJs('document.querySelector(".dsh-markdown-body") !== null'), 'mobile markdown', 5000);
  } catch (err) {
    const diag = await evalJs('document.querySelector("#p-body")?.innerHTML?.slice(0, 500)').catch(() => null);
    throw new Error(`${err.message}; pBody=${diag}`);
  }
  const mobileMetrics = await evalJs(`({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    panelOpen: document.querySelector('#app').classList.contains('today-open'),
  })`);
  assert.equal(mobileMetrics.panelOpen, true);
  assert.ok(mobileMetrics.scrollWidth <= mobileMetrics.innerWidth, `Mobile overflow: ${mobileMetrics.scrollWidth} > ${mobileMetrics.innerWidth}`);
  await evalJs('document.querySelector("[data-dsh-act=\\"close-all\\"]").click()');

  assert.equal(exceptions.length, 0, `Unexpected browser exceptions: ${JSON.stringify(exceptions)}`);
  console.log('BROWSER_E2E_PASS: Desktop (1440x900) + Mobile (390x844) verified with zero runtime exceptions.');
} finally {
  try { ws?.close(); } catch {}
  try { chromeProc?.kill('SIGKILL'); } catch {}
  try { serverProc?.kill('SIGKILL'); } catch {}
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
