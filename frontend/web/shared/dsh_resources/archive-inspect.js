// Pure ESM container parsers for ZIP, TAR, EPUB, OOXML (DOCX/PPTX/XLSX), and SFNT/WOFF fonts.
// Zero external dependencies; runs identically in Node and modern browsers.

const decoderUtf8 = new TextDecoder('utf-8', { fatal: false });

function readUint16LE(bytes, offset) {
  return bytes[offset] | (bytes[offset + 1] << 8);
}

function readUint32LE(bytes, offset) {
  return (bytes[offset] | (bytes[offset + 1] << 8) | (bytes[offset + 2] << 16) | (bytes[offset + 3] << 24)) >>> 0;
}

/** Parse ZIP End-of-Central-Directory and Central Directory headers. */
export function parseZipEntries(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 22) return null;
  // Find EOCD signature 0x06054b50 scanning backwards (up to 64 KiB comment)
  const minOffset = Math.max(0, bytes.length - 65557);
  let eocd = -1;
  for (let i = bytes.length - 22; i >= minOffset; i -= 1) {
    if (bytes[i] === 0x50 && bytes[i + 1] === 0x4b && bytes[i + 2] === 0x05 && bytes[i + 3] === 0x06) {
      eocd = i;
      break;
    }
  }
  if (eocd < 0) return null;
  const totalEntries = readUint16LE(bytes, eocd + 10);
  const cdOffset = readUint32LE(bytes, eocd + 16);
  if (cdOffset >= bytes.length) return null;

  const entries = [];
  let ptr = cdOffset;
  for (let idx = 0; idx < totalEntries && ptr + 46 <= bytes.length; idx += 1) {
    if (readUint32LE(bytes, ptr) !== 0x02014b50) break;
    const method = readUint16LE(bytes, ptr + 10);
    const compressedSize = readUint32LE(bytes, ptr + 20);
    const uncompressedSize = readUint32LE(bytes, ptr + 24);
    const nameLen = readUint16LE(bytes, ptr + 28);
    const extraLen = readUint16LE(bytes, ptr + 30);
    const commentLen = readUint16LE(bytes, ptr + 32);
    const localHeaderOffset = readUint32LE(bytes, ptr + 42);
    const nameBytes = bytes.subarray(ptr + 46, ptr + 46 + nameLen);
    const name = decoderUtf8.decode(nameBytes);
    entries.push({
      name,
      directory: name.endsWith('/'),
      method,
      compressedSize,
      uncompressedSize,
      localHeaderOffset,
    });
    ptr += 46 + nameLen + extraLen + commentLen;
  }
  return entries;
}

/** Extract raw or deflated bytes for a single ZIP entry using browser/Node DecompressionStream('deflate-raw'). */
export async function readZipEntryBytes(bytes, entry) {
  if (!entry || entry.directory) return new Uint8Array(0);
  const off = entry.localHeaderOffset;
  if (off + 30 > bytes.length || readUint32LE(bytes, off) !== 0x04034b50) {
    throw new Error('Invalid ZIP local header');
  }
  const nameLen = readUint16LE(bytes, off + 26);
  const extraLen = readUint16LE(bytes, off + 28);
  const dataStart = off + 30 + nameLen + extraLen;
  const slice = bytes.subarray(dataStart, dataStart + entry.compressedSize);
  if (entry.method === 0) return slice;
  if (entry.method === 8 && typeof DecompressionStream === 'function') {
    const ds = new DecompressionStream('deflate-raw');
    const writer = ds.writable.getWriter();
    void writer.write(slice).then(() => writer.close());
    const buf = await new Response(ds.readable).arrayBuffer();
    return new Uint8Array(buf);
  }
  throw new Error(`Unsupported ZIP compression method ${entry.method}`);
}

export async function readZipEntryText(bytes, entry) {
  const raw = await readZipEntryBytes(bytes, entry);
  return decoderUtf8.decode(raw);
}

/** Parse USTAR 512-byte TAR headers into archive TOC entries. */
export function parseTarEntries(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 512) return null;
  const entries = [];
  let ptr = 0;
  while (ptr + 512 <= bytes.length) {
    const header = bytes.subarray(ptr, ptr + 512);
    if (header.every((b) => b === 0)) break;
    const rawName = decoderUtf8.decode(header.subarray(0, 100)).replace(/\0.*$/, '');
    const prefix = decoderUtf8.decode(header.subarray(345, 500)).replace(/\0.*$/, '');
    const name = prefix ? `${prefix}/${rawName}` : rawName;
    const sizeOctal = decoderUtf8.decode(header.subarray(124, 136)).replace(/\0.*$/, '').trim();
    const size = Number.parseInt(sizeOctal || '0', 8) || 0;
    const typeFlag = String.fromCharCode(header[156] || 48);
    if (name) {
      entries.push({
        name,
        directory: typeFlag === '5' || name.endsWith('/'),
        uncompressedSize: size,
        compressedSize: size,
      });
    }
    ptr += 512 + Math.ceil(size / 512) * 512;
  }
  return entries.length ? entries : null;
}

/** Decompress .gz / .tgz using DecompressionStream('gzip') when available. */
export async function gunzipBytes(bytes) {
  if (typeof DecompressionStream !== 'function') return null;
  const ds = new DecompressionStream('gzip');
  const writer = ds.writable.getWriter();
  void writer.write(bytes).then(() => writer.close());
  const buf = await new Response(ds.readable).arrayBuffer();
  return new Uint8Array(buf);
}

function decodeXmlEntities(str) {
  return String(str || '')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&');
}

function stripXmlTags(xml) {
  return decodeXmlEntities(String(xml || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim());
}

/** Extract readable paragraphs from a DOCX OOXML archive. */
export async function inspectDocxBytes(bytes) {
  const entries = parseZipEntries(bytes);
  if (!entries) return null;
  const docEntry = entries.find((e) => e.name === 'word/document.xml');
  if (!docEntry) return { valid: false, paragraphs: [], entries };
  const xml = await readZipEntryText(bytes, docEntry);
  const paragraphs = [];
  for (const m of xml.matchAll(/<w:p\b[\s\S]*?<\/w:p>/g)) {
    const texts = [];
    for (const t of m[0].matchAll(/<w:t\b[^>]*>([\s\S]*?)<\/w:t>/g)) {
      texts.push(decodeXmlEntities(t[1]));
    }
    const line = texts.join('').trim();
    if (line) paragraphs.push(line);
  }
  return { valid: true, paragraphs, entryCount: entries.length };
}

/** Extract slide outlines from a PPTX OOXML archive. */
export async function inspectPptxBytes(bytes) {
  const entries = parseZipEntries(bytes);
  if (!entries) return null;
  const slideEntries = entries
    .filter((e) => /^ppt\/slides\/slide\d+\.xml$/i.test(e.name))
    .sort((a, b) => {
      const na = Number(a.name.match(/(\d+)/)?.[1] || 0);
      const nb = Number(b.name.match(/(\d+)/)?.[1] || 0);
      return na - nb;
    });
  const slides = [];
  for (const se of slideEntries) {
    const xml = await readZipEntryText(bytes, se);
    const lines = [];
    for (const m of xml.matchAll(/<a:p\b[\s\S]*?<\/a:p>/g)) {
      const texts = [];
      for (const t of m[0].matchAll(/<a:t\b[^>]*>([\s\S]*?)<\/a:t>/g)) {
        texts.push(decodeXmlEntities(t[1]));
      }
      const line = texts.join('').trim();
      if (line) lines.push(line);
    }
    slides.push({ name: se.name, lines });
  }
  return { valid: slideEntries.length > 0, slides, entryCount: entries.length };
}

function colLettersToIndex(letters) {
  let col = 0;
  for (const ch of String(letters || '').toUpperCase()) {
    col = col * 26 + (ch.charCodeAt(0) - 64);
  }
  return Math.max(0, col - 1);
}

/** Extract sheets, cells, formulas, and unsupported DrawingML/conditionalFormatting notices from XLSX. */
export async function inspectXlsxBytes(bytes, limits = { maxBytes: 16777216, maxCells: 250000 }) {
  if (bytes.byteLength > limits.maxBytes) {
    return { error: 'tooLarge', sheets: [], unsupportedFeatures: [], missingResults: 0 };
  }
  const entries = parseZipEntries(bytes);
  if (!entries) return { error: 'invalid', sheets: [], unsupportedFeatures: [], missingResults: 0 };

  const unsupported = new Set();
  if (entries.some((e) => /(?:^|\/)xl\/charts\//i.test(e.name))) unsupported.add('charts');
  if (entries.some((e) => /(?:^|\/)xl\/media\//i.test(e.name))) unsupported.add('images');
  if (entries.some((e) => /(?:^|\/)xl\/drawings\//i.test(e.name))) unsupported.add('shapes');

  let sharedStrings = [];
  const ssEntry = entries.find((e) => e.name.toLowerCase() === 'xl/sharedstrings.xml');
  if (ssEntry) {
    const ssXml = await readZipEntryText(bytes, ssEntry);
    sharedStrings = [...ssXml.matchAll(/<si\b[\s\S]*?<\/si>/g)].map((m) =>
      [...m[0].matchAll(/<t\b[^>]*>([\s\S]*?)<\/t>/g)].map((t) => decodeXmlEntities(t[1])).join(''),
    );
  }

  const wbEntry = entries.find((e) => e.name.toLowerCase() === 'xl/workbook.xml');
  const sheetNames = [];
  if (wbEntry) {
    const wbXml = await readZipEntryText(bytes, wbEntry);
    for (const m of wbXml.matchAll(/<sheet\b[^>]*\bname="([^"]+)"/g)) {
      sheetNames.push(decodeXmlEntities(m[1]));
    }
  }

  const wsEntries = entries
    .filter((e) => /^xl\/worksheets\/sheet\d+\.xml$/i.test(e.name))
    .sort((a, b) => Number(a.name.match(/(\d+)/)?.[1] || 0) - Number(b.name.match(/(\d+)/)?.[1] || 0));

  const sheets = [];
  let missingResults = 0;
  let totalCells = 0;

  for (let i = 0; i < wsEntries.length; i += 1) {
    const wsXml = await readZipEntryText(bytes, wsEntries[i]);
    if (/<conditionalFormatting\b/i.test(wsXml)) unsupported.add('conditionalFormatting');
    if (/<drawing\b/i.test(wsXml)) unsupported.add('shapes');

    const rowsMap = new Map();
    let maxRow = 0;
    let maxCol = 0;

    for (const cMatch of wsXml.matchAll(/<c\b([^>]*)>([\s\S]*?)<\/c>/g)) {
      const attrs = cMatch[1];
      const inner = cMatch[2];
      const ref = attrs.match(/\br="([A-Z]+)(\d+)"/i);
      if (!ref) continue;
      const col = colLettersToIndex(ref[1]);
      const row = Math.max(0, Number.parseInt(ref[2], 10) - 1);
      maxRow = Math.max(maxRow, row);
      maxCol = Math.max(maxCol, col);

      const typeMatch = attrs.match(/\bt="([^"]+)"/);
      const cellType = typeMatch ? typeMatch[1] : '';
      const fMatch = inner.match(/<f\b[^>]*>([\s\S]*?)<\/f>/);
      const vMatch = inner.match(/<v\b[^>]*>([\s\S]*?)<\/v>/);
      const isMatch = inner.match(/<is\b[\s\S]*?<t\b[^>]*>([\s\S]*?)<\/t>[\s\S]*?<\/is>/);

      let value = '';
      if (cellType === 's' && vMatch) {
        const idx = Number.parseInt(vMatch[1], 10);
        value = sharedStrings[idx] ?? '';
      } else if (cellType === 'inlineStr' && isMatch) {
        value = decodeXmlEntities(isMatch[1]);
      } else if (cellType === 'b' && vMatch) {
        value = vMatch[1] === '1' ? 'TRUE' : 'FALSE';
      } else if (vMatch) {
        value = decodeXmlEntities(vMatch[1]);
      } else if (fMatch) {
        // DSH parity: formulas without saved cached <v> remain blank and increment missingResults.
        missingResults += 1;
      }

      if (!rowsMap.has(row)) rowsMap.set(row, new Map());
      rowsMap.get(row).set(col, {
        value,
        formula: fMatch ? `=${decodeXmlEntities(fMatch[1])}` : null,
      });
    }

    totalCells += (maxRow + 1) * (maxCol + 1);
    if (totalCells > limits.maxCells) {
      return { error: 'tooLarge', sheets, unsupportedFeatures: [...unsupported], missingResults };
    }

    const grid = [];
    for (let r = 0; r <= maxRow; r += 1) {
      const rowArr = [];
      const rMap = rowsMap.get(r);
      for (let c = 0; c <= maxCol; c += 1) {
        rowArr.push(rMap?.get(c) || { value: '', formula: null });
      }
      grid.push(rowArr);
    }

    sheets.push({
      name: sheetNames[i] || `Sheet${i + 1}`,
      rows: grid,
      rowCount: maxRow + 1,
      colCount: maxCol + 1,
    });
  }

  return {
    error: sheets.length ? null : 'invalid',
    sheets,
    unsupportedFeatures: [...unsupported],
    missingResults,
  };
}

/** Extract EPUB metadata & spine chapters from an EPUB ZIP container. */
export async function inspectEpubBytes(bytes) {
  const entries = parseZipEntries(bytes);
  if (!entries) return null;
  const containerEntry = entries.find((e) => e.name === 'META-INF/container.xml');
  let opfPath = null;
  if (containerEntry) {
    const cXml = await readZipEntryText(bytes, containerEntry);
    opfPath = cXml.match(/full-path="([^"]+)"/i)?.[1] || null;
  }
  const opfEntry = (opfPath && entries.find((e) => e.name === opfPath)) || entries.find((e) => e.name.endsWith('.opf'));
  if (!opfEntry) return { title: null, creator: null, language: null, chapters: [], entries };

  const opfXml = await readZipEntryText(bytes, opfEntry);
  const title = stripXmlTags(opfXml.match(/<dc:title[^>]*>([\s\S]*?)<\/dc:title>/i)?.[1] || '') || null;
  const creator = stripXmlTags(opfXml.match(/<dc:creator[^>]*>([\s\S]*?)<\/dc:creator>/i)?.[1] || '') || null;
  const language = stripXmlTags(opfXml.match(/<dc:language[^>]*>([\s\S]*?)<\/dc:language>/i)?.[1] || '') || null;

  const baseDir = opfEntry.name.includes('/') ? opfEntry.name.slice(0, opfEntry.name.lastIndexOf('/') + 1) : '';
  const manifest = new Map();
  for (const item of opfXml.matchAll(/<item\b([^>]+)\/?>/gi)) {
    const attrs = item[1];
    const id = attrs.match(/\bid="([^"]+)"/i)?.[1];
    const href = attrs.match(/\bhref="([^"]+)"/i)?.[1];
    const mediaType = attrs.match(/\bmedia-type="([^"]+)"/i)?.[1] || '';
    if (id && href) manifest.set(id, { href: `${baseDir}${href}`, mediaType });
  }

  const chapters = [];
  for (const ref of opfXml.matchAll(/<itemref\b[^>]*\bidref="([^"]+)"/gi)) {
    const item = manifest.get(ref[1]);
    if (item) chapters.push(item.href);
  }

  let excerpt = '';
  if (chapters.length > 0) {
    const firstEntry = entries.find((e) => e.name === chapters[0]);
    if (firstEntry) {
      const html = await readZipEntryText(bytes, firstEntry);
      const body = html.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i)?.[1] || html;
      excerpt = stripXmlTags(body).slice(0, 1200);
    }
  }

  return { title, creator, language, chapters, excerpt, entryCount: entries.length };
}

/** Parse basic SFNT / WOFF / WOFF2 magic and table directory metadata for font previews. */
export function inspectFontBytes(bytes) {
  if (!(bytes instanceof Uint8Array) || bytes.length < 12) return null;
  const sig = String.fromCharCode(bytes[0], bytes[1], bytes[2], bytes[3]);
  const sfntTag = (bytes[0] << 24) | (bytes[1] << 16) | (bytes[2] << 8) | bytes[3];
  let format = 'unknown';
  if (sig === 'wOFF') format = 'WOFF';
  else if (sig === 'wOF2') format = 'WOFF2';
  else if (sig === 'OTTO') format = 'OpenType (CFF)';
  else if (sfntTag === 0x00010000 || sig === 'true') format = 'TrueType (TTF)';
  else if (sig === 'ttcf') format = 'TrueType Collection';
  return {
    format,
    bytes: bytes.length,
    signature: sig,
  };
}
