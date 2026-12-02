import assert from 'node:assert/strict';
import test from 'node:test';
import { deflateRawSync, gzipSync } from 'node:zlib';
import {
  gunzipBytes,
  inspectDocxBytes,
  parseTarEntries,
  parseZipEntries,
  readZipEntryBytes,
} from '../web/shared/dsh_resources/archive-inspect.js';
import {
  buildIsolatedInteractiveHtmlSrcdoc,
  renderDocumentPreview,
} from '../web/shared/dsh_resources/document-preview.js';

const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:";
const MiB = 1024 * 1024;
const english = { documentElement: { lang: 'en' } };

function decodeAttribute(value) {
  const entities = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };
  return value.replace(/&(amp|lt|gt|quot|#39);/g, (_, entity) => entities[entity]);
}

function assertStaticFrame(html) {
  const frames = [...html.matchAll(/<iframe\b[^>]*>/gi)];
  assert.equal(frames.length, 1);
  const [frame] = frames[0];
  assert.match(frame, /\ssandbox=""/);
  assert.match(frame, /\sreferrerpolicy="no-referrer"/);
  const srcdocAttribute = frame.match(/\ssrcdoc="([^"]*)"/);
  assert.ok(srcdocAttribute);
  assert.doesNotMatch(frame.replace(srcdocAttribute[0], ''), /allow-scripts|allow-same-origin|\ssrc=/i);
  const srcdoc = decodeAttribute(srcdocAttribute[1]);
  assert.ok(srcdoc.startsWith('<!doctype html>'));
  assert.ok(srcdoc.includes(`<meta http-equiv="Content-Security-Policy" content="${CSP}">`));
  return srcdoc;
}

const activeMarkup = [
  '<script>globalThis.previewCanary = 1</script>',
  '<img src="data:," ONERROR="globalThis.previewCanary = 2">',
  '<meta data-note=">" http-equiv="refresh" content="0;url=about:blank">',
  '<meta http-equiv="&#114;efresh" content="0;url=about:blank">',
  '<meta http-equiv="content-security-policy" content="script-src *">',
].join('');

test('default, static, legacy, and unknown HTML modes emit the same confined preview', async () => {
  for (const viewMode of [undefined, 'static', 'interactive', 'allow-same-origin']) {
    const preview = await renderDocumentPreview({
      name: 'example.html', text: '<h1>Static content</h1>' + activeMarkup, viewMode,
    });
    assert.deepEqual(preview.modes, ['static', 'source']);
    assert.equal(preview.activeMode, 'static');
    const srcdoc = assertStaticFrame(preview.html);
    assert.match(srcdoc, /<h1>Static content<\/h1>/);
    assert.doesNotMatch(srcdoc, /previewCanary|<script\b|\sonerror=|about:blank|script-src/i);
  }
});

test('the legacy srcdoc builder also blocks scripts and refresh directives', () => {
  const srcdoc = buildIsolatedInteractiveHtmlSrcdoc(activeMarkup);
  assert.ok(srcdoc.includes(CSP));
  assert.doesNotMatch(srcdoc, /previewCanary|about:blank|script-src/i);
});

test('HTML/SVG MIME takes the sandboxed route even with a mismatched extension', async () => {
  for (const mime of ['text/html', 'application/xhtml+xml', 'image/svg+xml']) {
    const preview = await renderDocumentPreview({
      name: 'mismatch.pdf', mime, bytes: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"/>'),
      url: 'https://example.invalid/raw',
    });
    assertStaticFrame(preview.html);
    assert.doesNotMatch(preview.html, /example\.invalid/);
  }
});

test('SVG renders as a data image inside the static frame, with source and zoom preserved', async () => {
  const text = '<svg xmlns="http://www.w3.org/2000/svg" onload="globalThis.previewCanary = 3">' +
    '<script>globalThis.previewCanary = 4</script><circle r="5"/>' +
    '<foreignObject><meta http-equiv="refresh" content="0;url=about:blank"></foreignObject></svg>';
  for (const viewMode of [undefined, 'rendered', 'interactive']) {
    const preview = await renderDocumentPreview({
      name: 'example.svg', bytes: Buffer.from(text), viewMode, zoom: 150, url: 'https://example.invalid/raw.svg',
    });
    assert.equal(preview.activeMode, 'rendered');
    assert.match(preview.html, /150%/);
    const srcdoc = assertStaticFrame(preview.html);
    const data = srcdoc.match(/<img\b[^>]*\ssrc="data:image\/svg\+xml;charset=utf-8,([^"]+)"/)[1];
    const svg = decodeURIComponent(data);
    assert.match(svg, /<circle r="5"\/>/);
    assert.doesNotMatch(svg, /previewCanary|about:blank/);
    assert.doesNotMatch(preview.html, /example\.invalid/);
  }
});

test('an SVG URL without source bytes is never loaded by the preview', async () => {
  const preview = await renderDocumentPreview({ doc: english, name: 'example.svg', url: 'https://example.invalid/raw.svg' });
  assert.match(preview.html, /SVG content unavailable/);
  assert.doesNotMatch(preview.html, /example\.invalid|<(?:img|iframe)\b/);
});

test('source mode escapes HTML and SVG as text outside any frame', async () => {
  for (const name of ['example.html', 'example.svg']) {
    const preview = await renderDocumentPreview({ name, viewMode: 'source', text: activeMarkup });
    assert.equal(preview.activeMode, 'source');
    assert.match(preview.html, /&lt;/);
    assert.doesNotMatch(preview.html, /<(?:iframe|script|meta|img)\b/i);
  }
});

function zip(entries) {
  const locals = [];
  const central = [];
  let offset = 0;
  for (const { name, localName = name, data = Buffer.alloc(0), method = 0,
    size = data.length, compressed = method === 8 ? deflateRawSync(data) : data, mode = 0 } of entries) {
    const nameBytes = Buffer.from(name);
    const localNameBytes = Buffer.from(localName);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(method, 8);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(size, 22);
    local.writeUInt16LE(localNameBytes.length, 26);
    locals.push(local, localNameBytes, compressed);

    const header = Buffer.alloc(46);
    header.writeUInt32LE(0x02014b50, 0);
    header.writeUInt16LE(0x0314, 4);
    header.writeUInt16LE(20, 6);
    header.writeUInt16LE(method, 10);
    header.writeUInt32LE(compressed.length, 20);
    header.writeUInt32LE(size, 24);
    header.writeUInt16LE(nameBytes.length, 28);
    header.writeUInt16LE(mode, 40);
    header.writeUInt32LE(offset, 42);
    central.push(header, nameBytes);
    offset += local.length + localNameBytes.length + compressed.length;
  }
  const directory = Buffer.concat(central);
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50, 0);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(directory.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, directory, end]);
}

function tar(entries) {
  const blocks = [];
  for (const { name, prefix = '', type = '0', data = Buffer.alloc(0), size = data.length } of entries) {
    const header = Buffer.alloc(512);
    header.write(name, 0, 100);
    header.write('0000644\0', 100, 8);
    header.write(size.toString(8).padStart(11, '0') + '\0', 124, 12);
    header.fill(32, 148, 156);
    header.write(type, 156, 1);
    header.write('ustar\0', 257, 6);
    header.write('00', 263, 2);
    header.write(prefix, 345, 155);
    const checksum = header.reduce((sum, byte) => sum + byte, 0);
    header.write(checksum.toString(8).padStart(6, '0') + '\0 ', 148, 8);
    blocks.push(header, data, Buffer.alloc((512 - data.length % 512) % 512));
  }
  return Buffer.concat([...blocks, Buffer.alloc(1024)]);
}

test('ZIP and TAR reject unsafe paths across the entire table of contents', () => {
  for (const name of ['../entry', 'dir/../entry', '/etc/passwd', 'C:/entry', 'dir\\..\\entry', 'entry\0suffix']) {
    assert.equal(parseZipEntries(zip([{ name: 'safe.txt' }, { name }])), null, JSON.stringify(name));
    assert.equal(parseTarEntries(tar([{ name: 'safe.txt' }, { name }])), null, JSON.stringify(name));
  }
  assert.equal(parseTarEntries(tar([{ name: 'safe.txt', prefix: '../dir' }])), null);
  assert.equal(parseTarEntries(tar([{ name: '/etc/passwd', prefix: 'folder' }])), null);
});

test('links and inconsistent ZIP local paths invalidate the whole archive', () => {
  assert.equal(parseZipEntries(zip([{ name: 'link', data: Buffer.from('safe.txt'), mode: 0o120777 }])), null);
  assert.equal(parseZipEntries(zip([{ name: 'safe.txt', localName: '../entry' }])), null);
  for (const type of ['1', '2', 'x', 'L']) {
    assert.equal(parseTarEntries(tar([{ name: 'link', type }])), null, type);
  }
});

test('ZIP rejects a central directory that underreports the number of entries', () => {
  const bytes = zip([{ name: 'a.txt' }, { name: 'b.txt' }]);
  bytes.writeUInt16LE(1, bytes.length - 14);
  bytes.writeUInt16LE(1, bytes.length - 12);
  assert.equal(parseZipEntries(bytes), null);
});

test('ZIP preflight enforces entry count, member size, aggregate size, and ratio independently', () => {
  const member = { method: 8, size: 16 * MiB, compressed: Buffer.alloc(96 * 1024) };
  assert.equal(parseZipEntries(zip([{ name: 'boundary', ...member }])).length, 1);
  assert.equal(parseZipEntries(zip([{ name: 'large', ...member, size: 16 * MiB + 1 }])), null);
  const atLimit = Array.from({ length: 4 }, (_, i) => ({ name: `entry-${i}`, ...member }));
  assert.equal(parseZipEntries(zip(atLimit)).length, 4);
  assert.equal(parseZipEntries(zip([...atLimit, { name: 'extra', data: Buffer.from('x') }])), null);
  const entries = Array.from({ length: 4097 }, (_, i) => ({ name: `${i}` }));
  assert.equal(parseZipEntries(zip(entries.slice(1))).length, 4096);
  assert.equal(parseZipEntries(zip(entries)), null);
  assert.equal(parseZipEntries(zip([{ name: 'ratio', method: 8, data: Buffer.alloc(64 * 1024) }])), null);
});

test('TAR rejects count and size overflow and never returns a partial table', () => {
  const entries = Array.from({ length: 4097 }, (_, i) => ({ name: `${i}` }));
  assert.equal(parseTarEntries(tar(entries.slice(1))).length, 4096);
  assert.ok(parseTarEntries(tar(entries)) === null, 'reject a TAR with 4097 entries');
  assert.equal(parseTarEntries(tar([{ name: 'large', data: Buffer.alloc(16 * MiB + 1) }])), null);
  const full = Buffer.alloc(16 * MiB);
  const members = Array.from({ length: 4 }, (_, i) => ({ name: `entry-${i}`, data: full }));
  assert.equal(parseTarEntries(tar(members)).length, 4);
  assert.equal(parseTarEntries(tar([...members, { name: 'extra', data: Buffer.from('x') }])), null);
  assert.equal(parseTarEntries(tar([{ name: 'truncated', size: 4096 }])), null);
});

test('ZIP extraction binds entries to their validated archive and checks actual output length', async () => {
  const data = Buffer.from('static content');
  const bytes = zip([{ name: 'folder/stored.txt', data }, { name: 'folder/deflated.txt', data, method: 8 }]);
  const entries = parseZipEntries(bytes);
  assert.deepEqual(entries.map(({ name }) => name), ['folder/stored.txt', 'folder/deflated.txt']);
  for (const entry of entries) assert.deepEqual(Buffer.from(await readZipEntryBytes(bytes, entry)), data);
  await assert.rejects(readZipEntryBytes(bytes, { ...entries[0] }), /validat/i);
  await assert.rejects(readZipEntryBytes(Buffer.from(bytes), entries[0]), /validat/i);

  for (const size of [1, 1025]) {
    const malformed = zip([{ name: 'under-or-overreported', method: 8, data: Buffer.alloc(1024), size }]);
    await assert.rejects(readZipEntryBytes(malformed, parseZipEntries(malformed)[0]), /size/i);
  }
});

test('gzip is bounded by actual output size and ratio, including concatenated members', async () => {
  const bytes = tar([{ name: 'folder/entry.txt', data: Buffer.from('content') }]);
  assert.deepEqual(Buffer.from(await gunzipBytes(gzipSync(bytes))), bytes);
  const smallMember = gzipSync(Buffer.from('first'));
  const highRatioMember = gzipSync(Buffer.alloc(64 * 1024));
  await assert.rejects(gunzipBytes(highRatioMember), /limit/i);
  await assert.rejects(gunzipBytes(Buffer.concat([highRatioMember, smallMember])), /limit/i);
});

test('gzip enforces the aggregate byte cap even below the ratio limit', async () => {
  const block = Buffer.alloc(MiB / 2);
  let state = 1;
  for (let i = 0; i < 8192; i += 1) {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    block[i] = state & 0xff;
  }
  const data = Buffer.concat(Array(129).fill(block));
  const compressed = gzipSync(data);
  assert.ok(data.length / compressed.length < 200);
  await assert.rejects(gunzipBytes(compressed), /limit/i);
});

test('DOCX validates all ZIP entries before reading document XML', async () => {
  const document = { name: 'word/document.xml', method: 8,
    data: Buffer.from('<w:p><w:t>Visible paragraph</w:t></w:p>') };
  assert.deepEqual((await inspectDocxBytes(zip([document]))).paragraphs, ['Visible paragraph']);
  assert.equal(await inspectDocxBytes(zip([document, { name: '../entry' }])), null);
});

test('archive metadata cannot override bytes rejected by validation', async () => {
  const preview = await renderDocumentPreview({
    doc: english, name: 'example.zip', bytes: zip([{ name: '../entry' }]),
    meta: { archiveEntries: [{ name: 'safe-looking.txt', uncompressedSize: 1, compressedSize: 1 }] },
  });
  assert.match(preview.html, /table of contents unavailable/);
  assert.doesNotMatch(preview.html, /safe-looking|dsh-archive-toc/);
});

test('valid ZIP, TAR, and TGZ previews display their validated directory', async () => {
  const member = { name: 'folder/readme.txt', data: Buffer.from('hello') };
  for (const [name, bytes] of [
    ['bundle.zip', zip([member])],
    ['bundle.tar', tar([member])],
    ['bundle.tgz', gzipSync(tar([member]))],
  ]) {
    const preview = await renderDocumentPreview({ doc: english, name, bytes });
    assert.equal(preview.category, 'archive');
    assert.match(preview.html, /folder\/readme\.txt/);
  }
});

test('invalid decompressed member size yields an unavailable DOCX preview', async () => {
  const bytes = zip([{ name: 'word/document.xml', method: 8, data: Buffer.alloc(1024), size: 1 }]);
  const preview = await renderDocumentPreview({ doc: english, name: 'report.docx', bytes });
  assert.equal(preview.category, 'office');
  assert.match(preview.html, /Use Quick Look or download/);
  assert.doesNotMatch(preview.html, /dsh-office-doc/);
});
