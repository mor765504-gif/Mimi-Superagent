import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';

import {
  DSH_EXCEL_LIMITS,
  DSH_OFFICE_LIMITS,
  DSH_PDF_RASTER_MAX_PIXELS,
  DocumentPreviewRegistry,
  ResourceRegistry,
  ResourceRoutingError,
  SidebarRightController,
  SidebarRightTabRegistry,
  WorkspaceFilesClient,
  abbreviateHomePath,
  applyOp,
  createBuiltinDocumentPreviewRegistry,
  createInitialState,
  createWorkspaceNavigator,
  mountMimiResourceHost,
  parseDelimitedRows,
  parseFileAddress,
  parseFrontmatter,
  parseMimiResourceUri,
  parseTarEntries,
  parseZipEntries,
  protocolOf,
  renderDocumentPreview,
  scrollToLine,
  sessionFileAddress,
  unviewableBinaryPath,
  workspaceDescent,
} from '../../../web/shared/dsh_resources/index.js';
import { createUnifiedArtifactPreview } from '../../../web/shared/workshop/artifacts.js';
import { createRuntime } from '../../../web/shell/runtime.js';
import attachmentsFeature from '../../../web/features/attachments/feature.js';
import { createTestDom } from '../v17p_w09/harness.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DSH_DIR = path.resolve(__dirname, '../../../web/shared/dsh_resources');

/* ---------- Pure JS Minimal ZIP & TAR Builders for Real Binary Container Tests ---------- */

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
    lh.writeUInt16LE(8, 8); // deflate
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
  return new Uint8Array(Buffer.concat([...localParts, cdBuf, eocd]));
}

function buildTar(entriesObj) {
  const blocks = [];
  for (const [name, raw] of Object.entries(entriesObj)) {
    const dataBuf = Buffer.isBuffer(raw) ? raw : Buffer.from(raw, 'utf8');
    const hdr = Buffer.alloc(512, 0);
    Buffer.from(name).copy(hdr, 0);
    Buffer.from('0000644\0').copy(hdr, 100);
    Buffer.from('0000000\0').copy(hdr, 108);
    Buffer.from('0000000\0').copy(hdr, 116);
    Buffer.from(dataBuf.length.toString(8).padStart(11, '0') + '\0').copy(hdr, 124);
    Buffer.from('00000000000\0').copy(hdr, 136);
    hdr[156] = 48; // '0' regular file
    Buffer.from('ustar\0').copy(hdr, 257);
    Buffer.from('00').copy(hdr, 263);
    blocks.push(hdr);
    if (dataBuf.length > 0) {
      const pad = (512 - (dataBuf.length % 512)) % 512;
      blocks.push(dataBuf, Buffer.alloc(pad, 0));
    }
  }
  blocks.push(Buffer.alloc(1024, 0));
  return new Uint8Array(Buffer.concat(blocks));
}

function createHostShellDom() {
  const { doc, root } = createTestDom({ lang: 'en', viewportWidth: 1280 });
  if (!doc.head) {
    doc.head = doc.createElement('head');
    doc.documentElement.append(doc.head);
  }
  root.className = 'app no-panel';
  root.innerHTML =
    '<main class="sheet"><div id="scroll"><div id="thread"></div></div>' +
    '<form id="composer"><textarea id="input"></textarea></form></main>' +
    '<aside id="panel" class="today"><div class="today-in"><div class="t-head"><b id="p-title">Activity</b></div><div id="p-body"><p>Original Panel</p></div></div></aside>';
  const scroll = root.querySelector('#scroll');
  const input = root.querySelector('#input');
  scroll.scrollTop = 420;
  input.value = 'Draft question about report';
  input.selectionStart = 5;
  input.selectionEnd = 10;
  return { document: doc, app: root, scroll, input };
}

test('DSH MIT license and third-party notices pin upstream commit SHA', () => {
  const lic = fs.readFileSync(path.join(DSH_DIR, 'LICENSE.DSH'), 'utf8');
  const notices = fs.readFileSync(path.join(DSH_DIR, 'THIRD_PARTY_NOTICES.md'), 'utf8');
  assert.match(lic, /MIT License/);
  assert.match(lic, /Copyright \(c\) 2026 DeepSeek/);
  assert.match(notices, /841f76d3c51966375ebed9b25512ebce4ac02079/);
  assert.match(notices, /ui-sidebar-documentpreview/);
  assert.match(notices, /ui-dockkit/);
});

test('DSH ported modules: workspace-path, workspaceDescent, dockkit undo/redo, registry priority', () => {
  const addr = sessionFileAddress('sess-1', './src/hello world#1.ts');
  assert.equal(addr, 'mimi-resource://file/session/sess-1/src/hello%20world%231.ts');
  assert.deepEqual(parseFileAddress(addr), { scope: 'session', sessionId: 'sess-1', path: 'src/hello world#1.ts' });
  assert.equal(abbreviateHomePath('/Users/alice/docs/a.md', '/Users/alice'), '~/docs/a.md');
  assert.equal(workspaceDescent('/ws/proj', '/ws/proj/src/lib'), 'src/lib');
  assert.equal(workspaceDescent('/ws/proj', '/ws/proj/../etc'), undefined);

  // DockKit pure layout engine + inverse undo
  const s0 = createInitialState({ next: (() => { let n = 0; return () => `p${++n}`; })() });
  const r1 = applyOp(s0, { type: 'setExpanded', expanded: true });
  assert.equal(r1.state.expanded, true);
  assert.equal(applyOp(r1.state, r1.inverse[0]).state.expanded, false);

  // DocumentPreviewRegistry ranking: extension > builtin, longest suffix wins
  const reg = createBuiltinDocumentPreviewRegistry();
  reg.register({ id: 'ext-targz', extensions: ['tar.gz'], priority: 'extension', loading: 'bytes-complete', title: () => 'Custom TGZ' });
  assert.equal(reg.candidates('release.tar.gz')[0].id, 'ext-targz');
  assert.equal(unviewableBinaryPath('malware.exe'), true);
  assert.equal(unviewableBinaryPath('song.mp3'), false);
});

test('DocumentPreview renders all DSH + Mimi file types with explicit Office/Excel limits', async () => {
  // 1. PDF (paged/zoom/text-selection shell)
  const pdfBytes = new TextEncoder().encode('%PDF-1.4\n1 0 obj << /Type /Page >> (Page One Hello) Tj\n2 0 obj << /Type /Page >> (Page Two World) Tj\n%%EOF');
  const pdf1 = await renderDocumentPreview({ name: 'paper.pdf', mime: 'application/pdf', bytes: pdfBytes, page: 2, zoom: 125, url: '/api/raw/paper.pdf' });
  assert.equal(pdf1.category, 'pdf');
  assert.equal(pdf1.totalPages, 2);
  assert.equal(pdf1.page, 2);
  assert.equal(pdf1.zoom, 125);
  assert.match(pdf1.html, /Page Two World/);
  assert.match(pdf1.html, /125%/);
  assert.equal(DSH_PDF_RASTER_MAX_PIXELS, 16777216);

  // 2. CSV/TSV (table + raw toggle, preserving leading zeros)
  const csvTable = await renderDocumentPreview({ name: 'data.csv', text: 'id,zip\n1,00421\n', viewMode: 'table' });
  assert.equal(csvTable.category, 'delimited');
  assert.deepEqual(csvTable.modes, ['table', 'raw']);
  assert.match(csvTable.html, /<td>00421<\/td>/);
  const csvRaw = await renderDocumentPreview({ name: 'data.csv', text: 'id,zip\n1,00421\n', viewMode: 'raw' });
  assert.match(csvRaw.html, /data-textpreview-line="2"/);
  assert.throws(() => parseDelimitedRows('"unclosed'), /Malformed quoted/);

  // 3. Markdown (frontmatter, GFM table, heading anchor, rendered/source toggle)
  const md = '---\nauthor: Mimi\n---\n# Section Two\n\n| A | B |\n| - | - |\n| 1 | 2 |\n';
  const mdRendered = await renderDocumentPreview({ name: 'readme.md', text: md, viewMode: 'rendered' });
  assert.equal(mdRendered.category, 'markdown');
  assert.match(mdRendered.html, /data-dsh-frontmatter/);
  assert.match(mdRendered.html, /data-md-anchor="section-two"/);
  assert.match(mdRendered.html, /<table class="dsh-table">/);
  const mdSource = await renderDocumentPreview({ name: 'readme.md', text: md, viewMode: 'source' });
  assert.match(mdSource.html, /data-textpreview-line="1"/);

  // 4. HTML (static sandbox, including requests for the retired interactive mode)
  const htmlSrc = '<h1>Hi</h1><script>window.__ran=1</script>';
  const htmlStatic = await renderDocumentPreview({ name: 'page.html', text: htmlSrc, viewMode: 'static' });
  assert.match(htmlStatic.html, /sandbox=""/);
  assert.doesNotMatch(htmlStatic.html, /__ran/);
  const htmlInteractive = await renderDocumentPreview({ name: 'page.html', text: htmlSrc, viewMode: 'interactive' });
  assert.match(htmlInteractive.html, /sandbox=""/);
  assert.doesNotMatch(htmlInteractive.html, /__ran/);
  const htmlRaw = await renderDocumentPreview({ name: 'page.html', text: htmlSrc, viewMode: 'source' });
  assert.match(htmlRaw.html, /data-textpreview-line="1"/);

  // 5. SVG & Image (zoom + source toggle + XSS script strip)
  const svgRes = await renderDocumentPreview({ name: 'icon.svg', text: '<svg><script>alert(1)</script><circle r="5"/></svg>', zoom: 150 });
  assert.equal(svgRes.category, 'svg');
  assert.match(svgRes.html, /150%/);
  assert.doesNotMatch(svgRes.html, /%3Cscript|alert\(/i);

  // 6. Code (syntax highlighting, line numbers, wrap)
  const codeRes = await renderDocumentPreview({ name: 'app.py', text: 'def f():\n    # comment\n    return 42\n', line: 3, wrap: true });
  assert.equal(codeRes.category, 'code');
  assert.match(codeRes.html, /dsh-tok-kw/);
  assert.match(codeRes.html, /dsh-tok-cmt/);
  assert.match(codeRes.html, /data-textpreview-line="3"/);
  assert.match(codeRes.html, /is-line-marked/);

  // 7. JSON / YAML / Text
  const jsonRes = await renderDocumentPreview({ name: 'cfg.json', text: '{"a":1}' });
  assert.equal(jsonRes.category, 'json');
  assert.match(jsonRes.html, /40|1/);
  const yamlRes = await renderDocumentPreview({ name: 'cfg.yaml', text: 'host: 127.0.0.1\nport: 18260\n' });
  assert.equal(yamlRes.category, 'yaml');

  // 8. Excel (.xlsx) with DrawingML chart & missing formula cache warnings + DSH limits
  const xlsxBytes = buildZip({
    'xl/workbook.xml': '<workbook><sheets><sheet name="Revenue" sheetId="1" r:id="rId1"/></sheets></workbook>',
    'xl/sharedStrings.xml': '<sst><si><t>Total</t></si></sst>',
    'xl/worksheets/sheet1.xml': '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><f>SUM(A1:A2)</f></c></row></sheetData><conditionalFormatting/></worksheet>',
    'xl/charts/chart1.xml': '<chartSpace/>',
  });
  const xlsxRes = await renderDocumentPreview({ name: 'model.xlsx', bytes: xlsxBytes });
  assert.equal(xlsxRes.category, 'excel');
  assert.equal(DSH_EXCEL_LIMITS.maxBytes, 16777216);
  assert.equal(DSH_EXCEL_LIMITS.maxCells, 250000);
  assert.match(xlsxRes.html, /Revenue/);
  assert.match(xlsxRes.html, /Total/);
  assert.match(xlsxRes.html, /charts/);
  assert.match(xlsxRes.html, /conditionalFormatting/);

  // 9. Word (.docx) & PowerPoint (.pptx) + DSH Office limits
  const docxBytes = buildZip({ 'word/document.xml': '<w:document><w:body><w:p><w:t>Contract Clause 1</w:t></w:p></w:body></w:document>' });
  const docxRes = await renderDocumentPreview({ name: 'contract.docx', bytes: docxBytes });
  assert.equal(docxRes.category, 'office');
  assert.equal(docxRes.supportsQuickLook, true);
  assert.equal(DSH_OFFICE_LIMITS.maxCachedEntries, 8);
  assert.match(docxRes.html, /Contract Clause 1/);

  const pptxBytes = buildZip({ 'ppt/slides/slide1.xml': '<p:sld><a:p><a:t>Q4 Roadmap</a:t></a:p></p:sld>' });
  const pptxRes = await renderDocumentPreview({ name: 'deck.pptx', bytes: pptxBytes });
  assert.equal(pptxRes.category, 'office');
  assert.match(pptxRes.html, /Q4 Roadmap/);

  // 10. Mimi Extensions: Audio, Video, Archive (ZIP + TAR), EPUB, Font
  const audioRes = await renderDocumentPreview({ name: 'voice.mp3', url: '/api/raw/voice.mp3' });
  assert.equal(audioRes.category, 'audio');
  assert.match(audioRes.html, /<audio/);

  const videoRes = await renderDocumentPreview({ name: 'clip.mp4', url: '/api/raw/clip.mp4' });
  assert.equal(videoRes.category, 'video');
  assert.match(videoRes.html, /<video/);

  const zipBytes = buildZip({ 'src/index.js': 'console.log(1);', 'README.md': '# hi' });
  const zipRes = await renderDocumentPreview({ name: 'pkg.zip', bytes: zipBytes });
  assert.equal(zipRes.category, 'archive');
  assert.match(zipRes.html, /src\/index\.js/);

  const tarBytes = buildTar({ 'hello.txt': 'tar-hello' });
  const tarRes = await renderDocumentPreview({ name: 'pkg.tar', bytes: tarBytes });
  assert.equal(tarRes.category, 'archive');
  assert.match(tarRes.html, /hello\.txt/);

  const epubBytes = buildZip({
    'META-INF/container.xml': '<container><rootfiles><rootfile full-path="OEBPS/c.opf"/></rootfiles></container>',
    'OEBPS/c.opf': '<package><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Mimi Guide</dc:title><dc:creator>Jeon</dc:creator></metadata><manifest><item id="c1" href="c1.html"/></manifest><spine><itemref idref="c1"/></spine></package>',
    'OEBPS/c1.html': '<body><p>Opening chapter text</p></body>',
  });
  const epubRes = await renderDocumentPreview({ name: 'book.epub', bytes: epubBytes });
  assert.equal(epubRes.category, 'epub');
  assert.match(epubRes.html, /Mimi Guide/);
  assert.match(epubRes.html, /Opening chapter text/);

  const fontBytes = new Uint8Array([0x77, 0x4f, 0x46, 0x32, 0, 1, 0, 0, 0, 0, 0, 16]); // wOF2
  const fontRes = await renderDocumentPreview({ name: 'inter.woff2', bytes: fontBytes, url: '/api/raw/inter.woff2' });
  assert.equal(fontRes.category, 'font');
  assert.match(fontRes.html, /WOFF2/);
  assert.match(fontRes.html, /@font-face/);
});

test('mimi-resource:// router, line/anchor navigation, version subscription, isolation, and chat state preservation', async () => {
  const { document, app, scroll, input } = createHostShellDom();

  let fileVersion = 'v1';
  let fileContent = 'line 1\nline 2\nline 3 target\nline 4\n';
  const filesBySession = {
    'sess-a': {
      'src/app.py': () => ({ text: fileContent, version: fileVersion, mime: 'text/x-python', size: fileContent.length }),
      'guide.md': () => ({ text: '# Intro\n\n## Section Two\nDetails here.\n', version: 'md-1', mime: 'text/markdown', size: 40 }),
    },
    'sess-b': {
      'secret.txt': () => ({ text: 'forbidden session b', version: 'b1', mime: 'text/plain', size: 19 }),
    },
  };

  const entityLists = {
    '/api/features/mimi_memory/scopes': { scopes: [{ scope: 'notes', read: true }] },
    '/api/features/mimi_memory/snapshot?scope=notes': { facts: [{ context_id: 'doxa', subject_key: 'Doxa', summary: 'Field concept' }] },
    '/api/features/environments': { environments: [{ env_id: 'mac-1', label: 'Mac Studio', status: 'ready' }] },
    '/api/features/connections/sources': { sources: [{ source: 'zotero', full_ready: true }] },
    '/api/features/workshop_redo/tasks': { tasks: [{ task_id: 'R6', state: 'RUNNING', spec: { goal: 'Review' } }] },
  };
  const fakeHttp = async (url) => {
    if (entityLists[url]) return entityLists[url];
    const parsed = new URL(url, 'http://127.0.0.1');
    const sid = parsed.searchParams.get('session_id');
    const filePath = parsed.searchParams.get('path') || '';
    const op = parsed.pathname.split('/').pop();
    const bucket = filesBySession[sid];
    if (!bucket) throw Object.assign(new Error('session_forbidden'), { status: 403, code: 'session_forbidden' });
    if (op === 'list') {
      return { session_id: sid, path: filePath, root: 'ws', entries: Object.keys(bucket).map((k) => ({ name: k, type: 'file', size: 20 })), truncated: false };
    }
    const loader = bucket[filePath];
    if (!loader) throw Object.assign(new Error('not-found'), { status: 404, code: 'workspace-file/not-found' });
    const data = loader();
    if (op === 'stat') return { session_id: sid, path: filePath, name: path.basename(filePath), type: 'file', size: data.size, version: data.version, mime: data.mime, binary: false };
    if (op === 'read') return { session_id: sid, path: filePath, name: path.basename(filePath), offset: 1, lines: data.text.split('\n').length, total_lines: data.text.split('\n').length, text: data.text, eof: true, version: data.version, mime: data.mime };
    if (op === 'meta') return { session_id: sid, path: filePath, name: path.basename(filePath), version: data.version, mime: data.mime };
    return {};
  };

  const ctx = {
    root: app,
    doc: document,
    auth: { authenticated: true, principal: 'owner-a', profile: 'default', allowed_sessions: ['sess-a'] },
    http: fakeHttp,
    emit() {},
    on() { return () => {}; },
    ui: { toast() {} },
  };

  const ctrl = mountMimiResourceHost(ctx, { sessionId: 'sess-a', pollIntervalMs: 0 });

  // 1. All 7 mimi-resource:// kinds parse cleanly; unsafe host paths/traversals reject
  assert.equal(parseMimiResourceUri('mimi-resource://file/session/sess-a/src/app.py#L3').line, 3);
  assert.equal(parseMimiResourceUri('mimi-resource://concept/doxa-closure').kind, 'concept');
  assert.equal(parseMimiResourceUri('mimi-resource://paper/doi-10-1').kind, 'paper');
  assert.equal(parseMimiResourceUri('mimi-resource://task/R6').kind, 'task');
  assert.equal(parseMimiResourceUri('mimi-resource://device/mac-studio').kind, 'device');
  assert.equal(parseMimiResourceUri('mimi-resource://connector/zotero').kind, 'connector');
  assert.equal(parseMimiResourceUri('mimi-resource://artifact/art-9').kind, 'artifact');
  assert.throws(() => parseMimiResourceUri('mimi-resource://file/session/sess-a/../../etc/passwd'), /Path traversal/);
  assert.throws(() => parseMimiResourceUri('mimi-resource://file/absolute/Users/alice/secret.txt'), /session workspace scope/);

  // 2. Cross-session isolation blocks sess-b
  await assert.rejects(
    ctrl.openResource('mimi-resource://file/session/sess-b/secret.txt'),
    (err) => err instanceof ResourceRoutingError && err.code === 'SESSION_SCOPE_MISMATCH',
  );

  // 3. Plain text mentioning a concept does NOT auto-pop detail viewport
  const thread = document.querySelector('#thread');
  thread.innerHTML = '<div class="bub">We discussed Doxa closure and src/app.py today.</div>';
  assert.equal(ctrl.sidebarRight.isExpanded('sess-a'), false);

  // 4. Open file with #L3 line navigation -> marks line 3 & preserves chat scrollTop + draft
  await ctrl.openResource('mimi-resource://file/session/sess-a/src/app.py#L3');
  await new Promise((r) => setTimeout(r, 25));
  const pBody = document.querySelector('#p-body');
  assert.match(pBody.textContent, /line 3 target/);
  assert.match(pBody.innerHTML, /data-textpreview-line="3"/);
  assert.match(pBody.innerHTML, /is-line-marked/);
  assert.equal(scroll.scrollTop, 420);
  assert.equal(input.value, 'Draft question about report');

  // 5. Resource version update subscription pushes live update to subscribers
  const subUpdates = [];
  const srcSnap = ctrl.resources.source('mimi-resource://file/session/sess-a/src/app.py');
  const unsub = srcSnap.subscribe((s) => subUpdates.push(s));
  fileVersion = 'v2';
  fileContent = 'line 1\nline 2 updated\nline 3 target\n';
  ctrl.resources.reload('mimi-resource://file/session/sess-a/src/app.py');
  await new Promise((r) => setTimeout(r, 25));
  assert.ok(subUpdates.some((s) => s.status === 'live' && s.value?.version === 'v2'));
  assert.match(pBody.textContent, /line 2 updated/);
  unsub();

  // 6. Open concept, paper, device, connector, task, artifact
  for (const uri of [
    'mimi-resource://concept/doxa?title=Doxa&summary=Field%20concept',
    'mimi-resource://paper/p1?title=Paper%20One&year=2026',
    'mimi-resource://device/mac-1?title=Mac%20Studio&status=online',
    'mimi-resource://connector/zotero?title=Zotero&status=connected',
    'mimi-resource://task/R6',
  ]) {
    await ctrl.openResource(uri);
    await new Promise((r) => setTimeout(r, 15));
    assert.ok(pBody.innerHTML.includes('data-dsh-entity'));
  }

  // 7. Quick Look native bridge dispatch
  let qlMsg = null;
  globalThis.window = { webkit: { messageHandlers: { mimiQuickLook: { postMessage: (m) => { qlMsg = m; } } } } };
  await ctrl.openResource('mimi-resource://file/session/sess-a/guide.md#section-two');
  await new Promise((r) => setTimeout(r, 20));
  const qlRes = ctrl.triggerQuickLook('mimi-resource://file/session/sess-a/guide.md');
  assert.equal(qlRes.native, true);
  assert.equal(qlMsg.op, 'preview');
  assert.equal(qlMsg.path, 'guide.md');
  delete globalThis.window;

  // 8. Close restores original panel content & preserves scrollTop + draft
  await ctrl.closeAll();
  await new Promise((r) => setTimeout(r, 15));
  assert.match(pBody.innerHTML, /Original Panel/);
  assert.equal(scroll.scrollTop, 420);
  assert.equal(input.value, 'Draft question about report');
  assert.equal(input.selectionStart, 5);
  assert.equal(input.selectionEnd, 10);

  ctrl.dispose();
});

test('Unified single preview authority: workshop artifacts + attachments runtime integration', async () => {
  const mdPreview = await createUnifiedArtifactPreview({
    name: 'summary.md',
    mime: 'text/markdown',
    content: '# Result\n- item 1\n',
  });
  assert.equal(mdPreview.category, 'markdown');
  assert.match(mdPreview.html, /<h1[^>]*>Result<\/h1>/);

  const { document, app } = createHostShellDom();
  const runtime = createRuntime({
    http: async () => ({}),
    auth: { authenticated: true, principal: 'p1', profile: 'default', allowed_sessions: ['s1'] },
    root: app,
    ui: { toast() {} },
  });
  runtime.attachPrototype({ get: () => 's1', set() {}, call() {} });
  await runtime.mount(attachmentsFeature, 'attachments');
  assert.ok(document.head.querySelector('[data-dsh-resources-css]'));
  runtime.dispose();
});

test('DSH right-pane default expand opens PDF, code, and web links alongside chat without external popups', async () => {
  const { document, app } = createHostShellDom();
  const classes = new Set(['app', 'no-panel', 'calm']);
  app.classList = {
    add: (...xs) => xs.forEach((x) => classes.add(x)),
    remove: (...xs) => xs.forEach((x) => classes.delete(x)),
    contains: (x) => classes.has(x),
  };
  const listeners = new Map();
  const ctx = {
    root: app,
    doc: document,
    auth: { authenticated: true, principal: 'owner-dsh', profile: 'default', allowed_sessions: ['sess-dsh'] },
    http: async () => ({}),
    on: (name, fn) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
      return () => listeners.get(name)?.delete(fn);
    },
    emit: (name, detail) => {
      for (const fn of listeners.get(name) || []) fn(detail);
    },
    ui: { toast() {} },
  };
  const ctrl = mountMimiResourceHost(ctx, { sessionId: 'sess-dsh' });

  // 1. Artifact preview (code & PDF) expands DSH right pane by default when #p-body exists
  ctx.emit('mimi:artifact-preview', {
    id: 'art-code-1',
    name: 'server.py',
    mime: 'text/x-python',
    content: 'def run():\n    return 42\n',
    session_id: 'sess-dsh',
  });
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(app.dataset.dshResourceOpen, 'true');
  assert.equal(app.classList.contains('today-open'), true);
  assert.equal(app.classList.contains('no-panel'), false);
  assert.equal(app.classList.contains('calm'), false);
  assert.match(document.querySelector('#p-body').innerHTML, /def/);

  const pdfBytes = new TextEncoder().encode('%PDF-1.4\n1 0 obj << /Type /Page >> (DSH PDF Hello) Tj\n%%EOF');
  ctx.emit('mimi:artifact-preview', {
    id: 'art-pdf-1',
    name: 'report.pdf',
    mime: 'application/pdf',
    bytesData: pdfBytes,
    session_id: 'sess-dsh',
  });
  await new Promise((r) => setTimeout(r, 25));
  assert.match(document.querySelector('#p-body').textContent, /DSH PDF Hello/);

  // 2. Clicking a web link inside #thread prevents default external navigation and opens in right pane
  const thread = document.querySelector('#thread');
  const link = document.createElement('a');
  link.setAttribute('href', 'https://docs.python.org/3/library/asyncio.html');
  link.setAttribute('target', '_blank');
  link.textContent = 'Asyncio Docs';
  thread.append(link);
  let prevented = false;
  for (const fn of app.listeners.get('click') || []) {
    fn({ target: link, preventDefault() { prevented = true; } });
  }
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(prevented, true);
  assert.match(document.querySelector('#p-body').innerHTML, /data-dsh-entity="web"/);
  assert.match(document.querySelector('#p-body').innerHTML, /dsh-web-frame/);
  assert.match(document.querySelector('#p-body').innerHTML, /docs\.python\.org/);

  // 3. mimi:sources-open with https URL opens right pane; closing restores calm state
  ctx.emit('mimi:sources-open', {
    session_id: 'sess-dsh',
    url: 'https://github.com/deepseek-ai',
    title: 'DeepSeek GitHub',
  });
  await new Promise((r) => setTimeout(r, 25));
  assert.match(document.querySelector('#p-body').innerHTML, /github\.com/);

  await ctrl.closeAll();
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(app.dataset.dshResourceOpen, undefined);
  ctrl.dispose();
});

test('Boot regression: mountMimiResourceHost works before runtime.attachPrototype attaches prototype', () => {
  const { app } = createHostShellDom();
  const runtime = createRuntime({
    http: async () => ({}),
    auth: { authenticated: true, principal: 'boot-owner', profile: 'default', allowed_sessions: ['sess-boot'] },
    root: app,
    ui: { toast() {} },
  });
  // Mimics main.js:119 -> mountPrototype -> ensureDshResourceController before attachPrototype completes.
  assert.doesNotThrow(() => runtime.ctx.prototype.get('view'));
  assert.equal(runtime.ctx.prototype.get('view'), undefined);
  const ctrl = mountMimiResourceHost(runtime.ctx, { doc: app.ownerDocument, root: app });
  assert.ok(ctrl);
  ctrl.dispose();
  runtime.dispose();
});

const flushResourceRender = () => new Promise(setImmediate);

function clickResourceControl(app, selector) {
  const target = app.querySelector(selector);
  assert.ok(target, `Missing control ${selector}`);
  for (const fn of app.listeners.get('click') || []) fn({ target, preventDefault() {} });
}

test('PDF opens fitted to the panel and supports zoom, actual size, and expansion', async (t) => {
  const { document, app } = createHostShellDom();
  const ctrl = mountMimiResourceHost({
    root: app, doc: document, auth: { authenticated: true, allowed_sessions: ['s1'] },
  }, { pollIntervalMs: 0, sessionId: 's1' });
  t.after(() => ctrl.dispose());
  const uri = ctrl.registerArtifact({
    id: 'pdf', name: 'wide.pdf', mime: 'application/pdf',
    url: '/api/raw/wide.pdf', bytesData: new TextEncoder().encode('%PDF-1.4\n1 0 obj << /Type /Page >> (Selectable body) Tj'),
  });
  await ctrl.openResource(uri);
  await flushResourceRender();
  const panel = app.querySelector('#p-body');
  assert.match(panel.querySelector('.dsh-pdf-frame').getAttribute('src'), /#page=1&view=FitH&zoom=page-width$/);
  assert.match(panel.textContent, /Fit width/);
  assert.match(panel.textContent, /Selectable body/);
  clickResourceControl(app, '[data-dsh-zoom-delta="-25"]');
  await flushResourceRender();
  assert.match(panel.querySelector('.dsh-pdf-frame-wrap').getAttribute('style'), /75%/);
  clickResourceControl(app, '[data-dsh-zoom-delta="25"]');
  await flushResourceRender();
  assert.match(panel.querySelector('.dsh-pdf-frame-wrap').getAttribute('style'), /100%/);
  clickResourceControl(app, '[data-dsh-act="pdf-actual-size"]');
  await flushResourceRender();
  assert.match(panel.querySelector('.dsh-pdf-frame').getAttribute('src'), /#page=1&zoom=100$/);
  clickResourceControl(app, '[data-dsh-zoom-delta="25"]');
  await flushResourceRender();
  assert.match(panel.querySelector('.dsh-pdf-frame').getAttribute('src'), /#page=1&zoom=125$/);
  clickResourceControl(app, '[data-dsh-act="pdf-fit-width"]');
  await flushResourceRender();
  clickResourceControl(app, '[data-dsh-act="fullscreen"]');
  await flushResourceRender();
  assert.equal(app.dataset.dshResourceFullscreen, 'true');
  assert.match(panel.querySelector('.dsh-pdf-frame').getAttribute('src'), /view=FitH/);
});

test('browser mounts poll the open file and tree, pause while hidden, and stop on close or dispose', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { document, app } = createHostShellDom();
  const files = new Map([['first.txt', 'original text']]);
  const requests = [];
  const stat = (name, text) => ({ name, type: 'file', size: text.length, version: text, mime: 'text/plain' });
  const http = async (url, { signal }) => {
    const req = new URL(url, 'http://localhost');
    const op = req.pathname.split('/').pop();
    const name = req.searchParams.get('path');
    requests.push({ op, signal });
    if (op === 'list') return { entries: [...files].map(([key, value]) => stat(key, value)) };
    if (!files.has(name)) throw Object.assign(new Error('Missing file'), { code: 'workspace-file/not-found', status: 404 });
    const text = files.get(name);
    return op === 'read' ? { text } : stat(name, text);
  };
  const ctx = { root: app, doc: document, auth: { authenticated: true, allowed_sessions: ['s1'] }, http };
  const ctrl = mountMimiResourceHost(ctx, { sessionId: 's1' });
  t.after(() => ctrl.dispose());
  const uri = 'mimi-resource://file/session/s1/first.txt';
  await ctrl.openResource(uri);
  await flushResourceRender();
  clickResourceControl(app, '[data-dsh-act="toggle-nav"]');
  await flushResourceRender();
  assert.ok(app.querySelector('[data-dsh-tree-path="first.txt"]'));

  app.querySelector('#scroll').scrollTop = 480;
  files.set('second.txt', 'new file');
  files.set('first.txt', 'edited text');
  t.mock.timers.tick(2500);
  await flushResourceRender();
  assert.match(app.querySelector('[data-dsh-doc-body]').textContent, /edited text/);
  assert.equal(app.querySelector('#scroll').scrollTop, 480);
  assert.ok(app.querySelector('[data-dsh-tree-path="second.txt"]'));

  document.hidden = true;
  document.dispatchEvent({ type: 'visibilitychange' });
  const hiddenCount = requests.length;
  files.delete('first.txt');
  t.mock.timers.tick(10000);
  await flushResourceRender();
  assert.equal(requests.length, hiddenCount);

  document.hidden = false;
  document.dispatchEvent({ type: 'visibilitychange' });
  t.mock.timers.tick(2500);
  await flushResourceRender();
  assert.match(app.querySelector('[data-dsh-doc-body]').textContent, /File was removed/);
  assert.equal(app.querySelector('[data-dsh-tree-path="first.txt"]'), null);

  files.set('first.txt', 'recreated file');
  t.mock.timers.tick(2500);
  await flushResourceRender();
  assert.match(app.querySelector('[data-dsh-doc-body]').textContent, /recreated file/);
  assert.ok(app.querySelector('[data-dsh-tree-path="first.txt"]'));

  await ctrl.closeAll();
  const closedCount = requests.length;
  t.mock.timers.tick(10000);
  await flushResourceRender();
  assert.equal(requests.length, closedCount);

  await ctrl.openResource(uri);
  await flushResourceRender();
  ctrl.dispose();
  const disposedCount = requests.length;
  document.dispatchEvent({ type: 'visibilitychange' });
  t.mock.timers.tick(10000);
  await flushResourceRender();
  assert.equal(requests.length, disposedCount);
  assert.equal(document.listeners.get('visibilitychange')?.size ?? 0, 0);

  const disabled = mountMimiResourceHost(ctx, { sessionId: 's1', pollIntervalMs: 0 });
  t.after(() => disabled.dispose());
  await disabled.openResource(uri);
  await flushResourceRender();
  const disabledCount = requests.length;
  t.mock.timers.tick(10000);
  await flushResourceRender();
  assert.equal(requests.length, disabledCount);
});

test('entity previews read live memory, Workshop, environments, and connector records', async (t) => {
  const { document, app } = createHostShellDom();
  const calls = [];
  const routes = new Map([
    ['/api/features/mimi_memory/scopes', { scopes: [{ scope: 'private notes', read: true }] }],
    ['/api/features/mimi_memory/snapshot?scope=private+notes', { facts: [
      { context_id: 'c-1', subject_key: 'Doxa', summary: '<script>Concept body</script>', version: 3, lifecycle: 'active', scope: 'private notes' },
    ] }],
    ['/api/features/workshop_redo/tasks', {
      tasks: [{ task_id: 'R6', spec: { task_id: 'R6', goal: 'Repair preview', dependencies: ['R5'] },
        state: 'RUNNING', stage: 'Routed', current_attempt_id: 'a-1', session_id: 's1',
        result_links: [{ ref: 'mimi-resource://artifact/report' }] }],
      attempts: [{ attempt_id: 'a-1', runner_ref: 'mac-worker' }],
    }],
    ['/api/features/environments', {
      environments: [{ env_id: 'local', label: 'Local Mac', status: 'ready', os_name: 'macOS', arch: 'arm64' }],
      paired_devices: [{ device_id: 'mac-1', label: 'Paired Mac', revoked: true, last_verified_at: '2026-12-04' }],
      active_environment_id: 'local',
    }],
    ['/api/features/connections/sources', { sources: [{ source: 'zotero', configured: true, authorized: true, full_ready: true, last_verified: '2026-12-04' }] }],
    ['/api/features/plugins/status', { plugins: [{ plugin_id: 'example.plugin', name: 'Example plugin', runtime_state: 'ready', installed: true, version: '2.1', active_grant: true, grants: [{ scopes: ['read:library'], revoked: false }] }] }],
  ]);
  const ctrl = mountMimiResourceHost({
    root: app, doc: document, auth: { authenticated: true, allowed_sessions: ['s1'] },
    http: async (url, { signal } = {}) => {
      calls.push(url);
      assert.ok(signal);
      assert.ok(routes.has(url), `Unexpected route ${url}`);
      const payload = routes.get(url);
      if (payload instanceof Error) throw payload;
      return payload;
    },
  }, { sessionId: 's1', pollIntervalMs: 0 });
  t.after(() => ctrl.dispose());
  const panel = app.querySelector('#p-body');
  for (const [uri, texts, route] of [
    ['concept/c-1?title=Fake', ['Doxa', 'Concept body', 'private notes', '3'], '/api/features/mimi_memory/snapshot?scope=private+notes'],
    ['task/R6', ['Repair preview', 'RUNNING', 'Routed', 'mac-worker'], '/api/features/workshop_redo/tasks'],
    ['device/mac-1?status=online', ['Paired Mac', 'Revoked', '2026-12-04'], '/api/features/environments'],
    ['device/local', ['Local Mac', 'macOS', 'arm64'], '/api/features/environments'],
    ['connector/zotero', ['Authorized', '2026-12-04'], '/api/features/connections/sources'],
    ['connector/example.plugin', ['Example plugin', 'ready', '2.1', 'read:library'], '/api/features/plugins/status'],
  ]) {
    const prior = calls.length;
    await ctrl.openResource(`mimi-resource://${uri}`);
    await flushResourceRender();
    const card = panel.querySelector('[data-dsh-entity]');
    assert.ok(card, panel.textContent);
    for (const value of texts) assert.ok(card.textContent.includes(value), `Missing ${value} in ${uri}`);
    assert.ok(calls.slice(prior).includes(route), uri);
    assert.equal(card.querySelector('script'), null);
    if (uri === 'task/R6') {
      assert.ok(card.querySelector('[data-mimi-resource="mimi-resource://task/R5"]'));
      assert.ok(card.querySelector('[data-mimi-resource="mimi-resource://artifact/report"]'));
    }
  }

  for (const kind of ['concept', 'task', 'device', 'connector']) {
    await ctrl.openResource(`mimi-resource://${kind}/missing?title=Fake&status=ready`);
    await flushResourceRender();
    assert.match(panel.querySelector('[role="alert"]').textContent, /RESOURCE_NOT_FOUND/);
    assert.equal(panel.querySelector('[data-dsh-entity]'), null);
  }
  routes.set('/api/features/workshop_redo/tasks', Object.assign(new Error('Workshop unavailable'), { code: 'WORKSHOP_UNAVAILABLE', status: 503 }));
  await ctrl.openResource('mimi-resource://task/unavailable');
  await flushResourceRender();
  assert.match(panel.querySelector('[role="alert"]').textContent, /WORKSHOP_UNAVAILABLE/);
  assert.equal(panel.querySelector('[data-dsh-entity]'), null);
  routes.set('/api/features/workshop_redo/tasks', {});
  await ctrl.openResource('mimi-resource://task/bad-response');
  await flushResourceRender();
  assert.match(panel.querySelector('[role="alert"]').textContent, /RESOURCE_RESPONSE_INVALID/);
});
