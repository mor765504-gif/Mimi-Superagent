// Ported from @deepseek-ai/dsh-client-ui-sidebar-documentpreview (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079
// Plus Mimi extensions: audio/video playback, ZIP/TAR archive TOC, EPUB/font renderers, and native Quick Look handoff.

import {
  gunzipBytes,
  inspectDocxBytes,
  inspectEpubBytes,
  inspectFontBytes,
  inspectPptxBytes,
  inspectXlsxBytes,
  parseTarEntries,
  parseZipEntries,
} from './archive-inspect.js';
import { resolveFileTypeIcon } from '../icons/filetype.js';

export const DSH_EXCEL_LIMITS = Object.freeze({
  maxBytes: 16 * 1024 * 1024, // 16 MiB
  maxCells: 250000,
  timeoutMs: 15000,
});

export const DSH_OFFICE_LIMITS = Object.freeze({
  maxCachedEntries: 8,
  maxCachedBytes: 64 * 1024 * 1024, // 64 MiB
  maxPending: 8,
  maxReaders: 32,
});

export const DSH_PDF_RASTER_MAX_PIXELS = 16777216; // 16,777,216 px

export const escapeHTML = (value) =>
  String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const e = escapeHTML;

const tr = (doc, zh, en) => ((doc?.documentElement?.lang || '').toLowerCase().startsWith('en') ? en : zh);

export function normalizeSuffix(extension) {
  return String(extension || '').toLowerCase().replace(/^\./u, '');
}

export function documentFileName(path) {
  const normalized = String(path || '').replaceAll('\\', '/').toLowerCase();
  return normalized.slice(normalized.lastIndexOf('/') + 1);
}

export function matchedSuffixLength(name, extensions) {
  if (!Array.isArray(extensions) || !extensions.length) return 0;
  return Math.max(
    0,
    ...extensions
      .map(normalizeSuffix)
      .filter((extension) => extension && name.endsWith(`.${extension}`))
      .map((extension) => extension.length),
  );
}

// Known binary container suffixes with no inline preview renderer in Mimi/DSH.
// Note: audio, video, zip/tar/tgz, epub, fonts, office, pdf, and images all have dedicated renderers.
const UNVIEWABLE_BINARY_EXTENSIONS = [
  '7z', 'rar', 'gz', 'bz2', 'xz', 'zst',
  'exe', 'dll', 'so', 'dylib', 'bin', 'o', 'class', 'pyc', 'wasm',
  'dmg', 'iso', 'img', 'sqlite', 'db',
  'psd', 'ai', 'sketch', 'tiff', 'tif', 'heic', 'heif',
];

export function unviewableBinaryPath(path) {
  return matchedSuffixLength(documentFileName(path), UNVIEWABLE_BINARY_EXTENSIONS) > 0;
}

export function officeFallback(path) {
  return /\.xlsx?$/i.test(String(path || '')) ? 'spreadsheet' : 'pdf';
}

export function matchingDocumentPreviews(definitions, path) {
  const name = documentFileName(path);
  return definitions
    .map((definition, order) => ({
      definition,
      order,
      rank: definition.priority === 'builtin' ? 0 : 1,
      length: matchedSuffixLength(name, definition.extensions),
    }))
    .filter((c) => c.length > 0)
    .sort((a, b) => b.rank - a.rank || b.length - a.length || a.order - b.order)
    .map((c) => c.definition);
}

export function binaryDocumentPath(definitions, path) {
  const name = documentFileName(path);
  return definitions.some((def) => matchedSuffixLength(name, def.binaryExtensions ?? []) > 0);
}

export class DocumentPreviewRegistry {
  constructor() {
    this.registered = new Map();
    this.listeners = new Set();
    this.snapshot = [];
  }

  getSnapshot = () => this.snapshot;

  subscribe = (listener) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  register(definition) {
    if (this.registered.has(definition.id)) {
      throw new Error(`documentPreviews: duplicate implementation "${definition.id}"`);
    }
    const declared = new Set((definition.extensions || []).map(normalizeSuffix));
    for (const ext of definition.binaryExtensions ?? []) {
      if (!declared.has(normalizeSuffix(ext))) {
        throw new Error(`documentPreviews: "${definition.id}" declares binary suffix "${ext}" outside its extensions`);
      }
    }
    this.registered.set(definition.id, definition);
    this._publish();
    let active = true;
    return () => {
      if (!active) return;
      active = false;
      this.registered.delete(definition.id);
      this._publish();
    };
  }

  candidates(path) {
    return matchingDocumentPreviews(this.snapshot, path);
  }

  _publish() {
    this.snapshot = [...this.registered.values()];
    for (const fn of [...this.listeners]) {
      try { fn(); } catch {}
    }
  }
}

export function createBuiltinDocumentPreviewRegistry() {
  const registry = new DocumentPreviewRegistry();
  const defs = [
    { id: 'pdf', extensions: ['pdf'], binaryExtensions: ['pdf'], priority: 'builtin', loading: 'bytes-complete', title: () => 'PDF' },
    { id: 'office-word', extensions: ['doc', 'docx'], binaryExtensions: ['doc', 'docx'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Word' },
    { id: 'office-ppt', extensions: ['ppt', 'pptx'], binaryExtensions: ['ppt', 'pptx'], priority: 'builtin', loading: 'bytes-complete', title: () => 'PowerPoint' },
    { id: 'excel', extensions: ['xlsx', 'xls'], binaryExtensions: ['xlsx', 'xls'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Spreadsheet' },
    { id: 'delimited', extensions: ['csv', 'tsv'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Table' },
    { id: 'markdown', extensions: ['md', 'markdown', 'mdx'], priority: 'builtin', loading: 'text-pages', wrap: true, title: () => 'Markdown' },
    { id: 'html', extensions: ['html', 'htm'], priority: 'builtin', loading: 'bytes-complete', wrap: true, sourceLines: true, title: () => 'HTML' },
    { id: 'svg', extensions: ['svg'], priority: 'builtin', loading: 'bytes-complete', wrap: true, sourceLines: true, title: () => 'SVG' },
    { id: 'image', extensions: ['png', 'jpg', 'jpeg', 'gif', 'webp', 'avif'], binaryExtensions: ['png', 'jpg', 'jpeg', 'gif', 'webp', 'avif'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Image' },
    { id: 'json', extensions: ['json', 'jsonl'], priority: 'builtin', loading: 'text-pages', wrap: true, sourceLines: true, title: () => 'JSON' },
    { id: 'yaml', extensions: ['yaml', 'yml'], priority: 'builtin', loading: 'text-pages', wrap: true, sourceLines: true, title: () => 'YAML' },
    {
      id: 'code',
      extensions: [
        'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'py', 'rs', 'go', 'java', 'kt', 'swift',
        'c', 'cpp', 'h', 'hpp', 'cs', 'rb', 'php', 'sh', 'bash', 'zsh', 'css', 'scss',
        'sql', 'xml', 'toml', 'diff', 'patch', 'ini', 'conf', 'csv',
      ],
      priority: 'builtin',
      loading: 'text-pages',
      wrap: true,
      sourceLines: true,
      title: () => 'Code',
    },
    { id: 'audio', extensions: ['mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'opus', 'weba'], binaryExtensions: ['mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'opus', 'weba'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Audio' },
    { id: 'video', extensions: ['mp4', 'mov', 'webm', 'm4v', 'mkv'], binaryExtensions: ['mp4', 'mov', 'webm', 'm4v', 'mkv'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Video' },
    { id: 'archive', extensions: ['zip', 'tar', 'tar.gz', 'tgz', 'jar'], binaryExtensions: ['zip', 'tar', 'tar.gz', 'tgz', 'jar'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Archive' },
    { id: 'epub', extensions: ['epub'], binaryExtensions: ['epub'], priority: 'builtin', loading: 'bytes-complete', title: () => 'EPUB' },
    { id: 'font', extensions: ['ttf', 'otf', 'woff', 'woff2'], binaryExtensions: ['ttf', 'otf', 'woff', 'woff2'], priority: 'builtin', loading: 'bytes-complete', title: () => 'Font' },
    { id: 'text', extensions: ['txt', 'log', 'srt', 'vtt', 'env'], priority: 'builtin', loading: 'text-pages', wrap: true, sourceLines: true, title: () => 'Text' },
  ];
  for (const def of defs) registry.register(def);
  return registry;
}

/* ---------- Line Navigation & Highlighting (DSH text/lines.ts port) ---------- */

export function scrollToLine(body, line) {
  if (!body || !Number.isFinite(line) || line < 1) return undefined;
  const plain = body.querySelector?.(`[data-textpreview-line="${line}"]`);
  const code = (body.querySelectorAll?.('pre .line') || [])[line - 1];
  const row = plain ?? code ?? null;
  if (!row) return undefined;
  if (typeof row.scrollIntoView === 'function') {
    try { row.scrollIntoView({ block: 'center', behavior: 'auto' }); } catch {}
  }
  if (typeof row.offsetTop === 'number') {
    body.scrollTop = Math.max(0, row.offsetTop - 36);
  }
  return row;
}

export function clearLineMark(body) {
  if (!body) return;
  for (const el of [...(body.querySelectorAll('[data-textpreview-mark]') || [])]) {
    el.remove?.();
  }
  for (const el of [...(body.querySelectorAll('.is-line-marked') || [])]) {
    el.classList?.remove?.('is-line-marked');
  }
}

export function markLine(body, row, line) {
  if (!body || !row) return;
  clearLineMark(body);
  row.classList?.add?.('is-line-marked');
  row.setAttribute?.('data-textpreview-marked-line', String(line));
  const mark = body.ownerDocument?.createElement?.('div');
  if (mark) {
    mark.className = 'dsh-line-mark';
    mark.setAttribute('data-textpreview-mark', String(line));
    if (typeof row.offsetTop === 'number') mark.style.top = `${row.offsetTop}px`;
    if (typeof row.offsetHeight === 'number' && row.offsetHeight > 0) mark.style.height = `${row.offsetHeight}px`;
    body.append?.(mark);
    const t1 = setTimeout(() => {
      mark.classList?.add?.('is-fading');
      const t2 = setTimeout(() => mark.remove?.(), 1400);
      t2?.unref?.();
    }, 600);
    t1?.unref?.();
  }
}

/* ---------- Image Panning (DSH image/pan.ts port) ---------- */

export function bindImagePan(image) {
  if (!image || typeof image.closest !== 'function') return () => {};
  const scrollport = image.closest('[data-document-zoom-scrollport]');
  if (!scrollport) return () => {};
  let pointer = null;
  const overflowing = () => scrollport.scrollWidth > scrollport.clientWidth || scrollport.scrollHeight > scrollport.clientHeight;
  const measure = () => {
    if (pointer) return;
    const pan = overflowing();
    image.dataset.pan = pan ? 'available' : 'none';
    image.draggable = !pan;
  };
  const finish = () => {
    const prev = pointer;
    pointer = null;
    if (prev && image.hasPointerCapture?.(prev.id)) image.releasePointerCapture(prev.id);
    measure();
  };
  const down = (ev) => {
    if (ev.button !== 0 || ev.pointerType !== 'mouse') return;
    measure();
    const pan = overflowing();
    pointer = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, pan };
    if (!pan) return;
    ev.preventDefault();
    image.dataset.pan = 'active';
    image.setPointerCapture?.(ev.pointerId);
  };
  const move = (ev) => {
    if (!pointer || !pointer.pan || ev.pointerId !== pointer.id) return;
    if (ev.buttons !== 1) { finish(); return; }
    ev.preventDefault();
    scrollport.scrollLeft = Math.max(0, Math.min(scrollport.scrollWidth - scrollport.clientWidth, scrollport.scrollLeft + pointer.x - ev.clientX));
    scrollport.scrollTop = Math.max(0, Math.min(scrollport.scrollHeight - scrollport.clientHeight, scrollport.scrollTop + pointer.y - ev.clientY));
    pointer.x = ev.clientX;
    pointer.y = ev.clientY;
  };
  const up = (ev) => { if (ev.pointerId === pointer?.id) finish(); };
  image.addEventListener('load', measure);
  image.addEventListener('pointerdown', down);
  image.addEventListener('pointermove', move);
  image.addEventListener('pointerup', up);
  image.addEventListener('pointercancel', up);
  measure();
  return () => {
    image.removeEventListener('load', measure);
    image.removeEventListener('pointerdown', down);
    image.removeEventListener('pointermove', move);
    image.removeEventListener('pointerup', up);
    image.removeEventListener('pointercancel', up);
    finish();
  };
}

/* ---------- Text / Frontmatter / Delimited / Markdown / Code ---------- */

export function decodeTextBytes(bytes) {
  if (!(bytes instanceof Uint8Array)) return String(bytes ?? '');
  const encoding = bytes[0] === 0xff && bytes[1] === 0xfe ? 'utf-16le'
    : bytes[0] === 0xfe && bytes[1] === 0xff ? 'utf-16be' : 'utf-8';
  return new TextDecoder(encoding, { fatal: false }).decode(bytes);
}

export function parseFrontmatter(text) {
  const src = String(text ?? '');
  const match = src.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/);
  if (!match) return { fields: [], body: src };
  const fields = [];
  for (const line of match[1].split(/\r?\n/)) {
    const kv = line.match(/^([A-Za-z0-9_.-]+)\s*:\s*(.*)$/);
    if (kv) fields.push({ key: kv[1].trim(), value: kv[2].trim().replace(/^["']|["']$/g, '') });
  }
  return { fields, body: match[2] };
}

export function parseDelimitedRows(text, delimiter = ',', maxCells = DSH_EXCEL_LIMITS.maxCells) {
  const rows = [];
  let row = [];
  let cell = '';
  let inQuotes = false;
  let maxCols = 1;
  const src = String(text ?? '').replace(/^\uFEFF/, '');
  for (let i = 0; i < src.length; i += 1) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"') {
        if (src[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
      continue;
    }
    if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell);
      cell = '';
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && src[i + 1] === '\n') i += 1;
      row.push(cell);
      rows.push(row);
      maxCols = Math.max(maxCols, row.length);
      if (rows.length * maxCols > maxCells) {
        throw Object.assign(new Error('Delimited table exceeds maxCells limit'), { code: 'tooLarge' });
      }
      row = [];
      cell = '';
    } else {
      cell += ch;
    }
  }
  if (inQuotes) {
    throw Object.assign(new Error('Malformed quoted field in delimited file'), { code: 'invalid' });
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell);
    rows.push(row);
    maxCols = Math.max(maxCols, row.length);
  }
  return { rows, maxCols };
}

function slugifyHeading(text) {
  return String(text || '')
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s-]/gu, '')
    .replace(/\s+/g, '-');
}

function renderInlineMarkdown(text) {
  let out = e(text);
  // Inline code
  out = out.replace(/`([^`]+)`/g, (_, code) => `<code class="dsh-md-code">${code}</code>`);
  // Bold & italic
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  // Safe links (https/http/mimi-resource/relative anchor)
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
    const unesc = href.replace(/&amp;/g, '&');
    if (/^(?:https?:\/\/|mimi-resource:\/\/|#)/i.test(unesc)) {
      const isRes = unesc.startsWith('mimi-resource://');
      return `<a href="${e(unesc)}"${isRes ? ` data-mimi-resource="${e(unesc)}"` : ' target="_blank" rel="noopener noreferrer"'}>${label}</a>`;
    }
    return label;
  });
  return out;
}

export function renderMarkdownHtml(text) {
  const { fields, body } = parseFrontmatter(text);
  const lines = body.split(/\r?\n/);
  const parts = [];
  if (fields.length) {
    parts.push(
      `<div class="dsh-frontmatter" data-dsh-frontmatter>${fields
        .map((f) => `<span class="dsh-fm-pill"><b>${e(f.key)}</b> ${e(f.value)}</span>`)
        .join('')}</div>`,
    );
  }
  let inCode = false;
  let codeLang = '';
  let codeBuf = [];
  let inList = false;

  const flushList = () => {
    if (inList) {
      parts.push('</ul>');
      inList = false;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const fence = line.match(/^```([\w-]*)\s*$/);
    if (fence) {
      flushList();
      if (!inCode) {
        inCode = true;
        codeLang = fence[1] || '';
        codeBuf = [];
      } else {
        parts.push(`<pre class="dsh-md-pre" data-lang="${e(codeLang)}"><code>${highlightCodeLines(codeBuf.join('\n'), codeLang)}</code></pre>`);
        inCode = false;
      }
      continue;
    }
    if (inCode) {
      codeBuf.push(line);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      flushList();
      const lvl = heading[1].length;
      const slug = slugifyHeading(heading[2]);
      parts.push(`<h${lvl} id="${e(slug)}" data-md-anchor="${e(slug)}">${renderInlineMarkdown(heading[2])}</h${lvl}>`);
      continue;
    }
    if (/^\s*[-*+]\s+/.test(line)) {
      if (!inList) {
        parts.push('<ul class="dsh-md-list">');
        inList = true;
      }
      const item = line.replace(/^\s*[-*+]\s+/, '');
      const task = item.match(/^\[([ xX])\]\s+(.*)$/);
      if (task) {
        const checked = task[1].toLowerCase() === 'x';
        parts.push(`<li class="dsh-md-task"><input type="checkbox" disabled${checked ? ' checked' : ''}> ${renderInlineMarkdown(task[2])}</li>`);
      } else {
        parts.push(`<li>${renderInlineMarkdown(item)}</li>`);
      }
      continue;
    }
    flushList();
    if (/^>\s?/.test(line)) {
      parts.push(`<blockquote class="dsh-md-quote">${renderInlineMarkdown(line.replace(/^>\s?/, ''))}</blockquote>`);
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      parts.push('<hr class="dsh-md-hr">');
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?[\s:-]+\|/.test(lines[i + 1])) {
      const headers = line.split('|').map((s) => s.trim()).filter(Boolean);
      i += 1;
      const bodyRows = [];
      while (i + 1 < lines.length && lines[i + 1].includes('|') && lines[i + 1].trim() !== '') {
        i += 1;
        bodyRows.push(lines[i].split('|').map((s) => s.trim()).filter((_, idx, arr) => !(idx === 0 && _ === '') && !(idx === arr.length - 1 && _ === '')));
      }
      parts.push(
        `<div class="dsh-table-wrap"><table class="dsh-table"><thead><tr>${headers.map((h) => `<th>${renderInlineMarkdown(h)}</th>`).join('')}</tr></thead><tbody>${bodyRows.map((r) => `<tr>${r.map((c) => `<td>${renderInlineMarkdown(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`,
      );
      continue;
    }
    if (line.trim() === '') continue;
    parts.push(`<p>${renderInlineMarkdown(line)}</p>`);
  }
  flushList();
  if (inCode) {
    parts.push(`<pre class="dsh-md-pre"><code>${e(codeBuf.join('\n'))}</code></pre>`);
  }
  return parts.join('\n');
}

const CODE_KEYWORDS = /\b(?:async|await|break|case|catch|class|const|continue|def|default|delete|do|elif|else|enum|export|extends|false|finally|fn|for|from|func|function|if|impl|import|in|interface|let|match|mut|new|null|None|package|private|pub|public|raise|return|self|static|struct|switch|throw|true|True|False|try|type|typeof|undefined|using|var|void|while|yield)\b/g;

function highlightLineTokens(lineText) {
  const raw = String(lineText ?? '');
  if (!raw) return ' ';
  // Tokenize comments, strings, numbers, keywords cleanly in a single pass
  const tokenRe = /(\/\/.*$|#.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b(?:async|await|break|case|catch|class|const|continue|def|default|delete|do|elif|else|enum|export|extends|false|finally|fn|for|from|func|function|if|impl|import|in|interface|let|match|mut|new|null|None|package|private|pub|public|raise|return|self|static|struct|switch|throw|true|True|False|try|type|typeof|undefined|using|var|void|while|yield)\b)/gm;
  let out = '';
  let last = 0;
  for (const m of raw.matchAll(tokenRe)) {
    const idx = m.index ?? 0;
    if (idx > last) out += e(raw.slice(last, idx));
    const tok = m[0];
    let cls = 'dsh-tok-kw';
    if (tok.startsWith('//') || tok.startsWith('#')) cls = 'dsh-tok-cmt';
    else if (tok.startsWith('"') || tok.startsWith("'") || tok.startsWith('`')) cls = 'dsh-tok-str';
    else if (/^\d/.test(tok)) cls = 'dsh-tok-num';
    out += `<span class="${cls}">${e(tok)}</span>`;
    last = idx + tok.length;
  }
  if (last < raw.length) out += e(raw.slice(last));
  return out || ' ';
}

export function highlightCodeLines(text, _lang = '', { wrap = true, targetLine = null } = {}) {
  const lines = String(text ?? '').split(/\r?\n/);
  return lines
    .map((lineText, idx) => {
      const ln = idx + 1;
      const marked = targetLine === ln ? ' is-line-marked' : '';
      return `<div class="line dsh-code-line${marked}" data-textpreview-line="${ln}"><span class="dsh-ln" aria-hidden="true">${ln}</span><span class="dsh-lc${wrap ? ' is-wrap' : ''}">${highlightLineTokens(lineText)}</span></div>`;
    })
    .join('');
}

export function renderNumberedTextLines(text, { wrap = true, targetLine = null } = {}) {
  const lines = String(text ?? '').split(/\r?\n/);
  return `<div class="dsh-text-lines${wrap ? ' is-wrap' : ''}" data-code-block-content>${lines
    .map((lineText, idx) => {
      const ln = idx + 1;
      const marked = targetLine === ln ? ' is-line-marked' : '';
      return `<div class="line dsh-text-line${marked}" data-textpreview-line="${ln}"><span class="dsh-ln" aria-hidden="true">${ln}</span><span class="dsh-lc">${e(lineText) || ' '}</span></div>`;
    })
    .join('')}</div>`;
}

/* ---------- PDF Text & Paged Shell Helpers ---------- */

export function extractPdfTextPages(bytes) {
  if (!(bytes instanceof Uint8Array)) return [];
  const raw = new TextDecoder('latin1').decode(bytes);
  // Split rough PDF page objects or fall back to single page text stream extraction
  const pageMatches = [...raw.matchAll(/\/Type\s*\/Page\b[\s\S]*?(?=\/Type\s*\/Page\b|$)/g)];
  const chunks = pageMatches.length ? pageMatches.map((m) => m[0]) : [raw];
  const pages = [];
  for (const chunk of chunks) {
    const texts = [];
    for (const tj of chunk.matchAll(/\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*(?:Tj|'|")/g)) {
      const decoded = tj[1]
        .replace(/\\n/g, '\n')
        .replace(/\\r/g, '')
        .replace(/\\t/g, ' ')
        .replace(/\\([()\\])/g, '$1');
      if (decoded.trim()) texts.push(decoded);
    }
    pages.push(texts.join(' ').trim());
  }
  const nonEmpty = pages.filter(Boolean);
  if (!nonEmpty.length) {
    // Try generic literal string scan
    const fallback = [];
    for (const m of raw.matchAll(/\(([\x20-\x7e]{3,})\)/g)) {
      if (!/^(?:PDF|ReportLab|Type|Font|Catalog)/.test(m[1])) fallback.push(m[1]);
    }
    return [fallback.join(' ').trim() || ''];
  }
  return pages;
}

/* ---------- Static HTML and SVG previews ---------- */

const STATIC_PREVIEW_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:";

function stripActivePreviewMarkup(markup) {
  // Cleanup is for display. The iframe sandbox and CSP enforce the security boundary.
  return String(markup || '')
    .replace(/<script(?=[\t\n\f\r />])(?:[^"'<>]|"[^"]*"|'[^']*')*?(?:\/>|>[\s\S]*?(?:<\/script\s*>|$))/gi, '')
    .replace(/<meta(?=[\t\n\f\r />])(?:[^"'<>]|"[^"]*"|'[^']*')*>/gi, '')
    .replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '');
}

function staticPreviewDocument(body, bodyStyle = '') {
  return (
    `<!doctype html><html><head><meta charset="utf-8">` +
    `<meta http-equiv="Content-Security-Policy" content="${STATIC_PREVIEW_CSP}">` +
    `<meta name="referrer" content="no-referrer"></head><body${bodyStyle}>${body}</body></html>`
  );
}

export function buildStaticHtmlSrcdoc(rawHtml) {
  return staticPreviewDocument(stripActivePreviewMarkup(rawHtml));
}

// Keep the existing import usable by artifact consumers with the static policy.
export const buildIsolatedInteractiveHtmlSrcdoc = buildStaticHtmlSrcdoc;

function staticPreviewFrame(name, srcdoc, svg = false) {
  const presentation = svg
    ? ' style="display:block;width:100%;height:60vh;border:0;pointer-events:none" tabindex="-1"'
    : ' class="gu-art-html-frame" data-dsh-html-frame';
  return `<iframe${presentation} title="${e(name)}" sandbox="" referrerpolicy="no-referrer" srcdoc="${e(srcdoc)}"></iframe>`;
}

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return 'UNKNOWN';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

/* ---------- Unified Document Preview Renderer ---------- */

export async function renderDocumentPreview(input = {}) {
  const doc = input.doc || globalThis.document;
  const name = input.name || documentFileName(input.path || '') || 'document';
  const ext = normalizeSuffix(name.includes('.') ? name.split('.').pop() : '');
  const compoundExt = /\.tar\.gz$/i.test(name) ? 'tar.gz' : ext;
  const mime = String(input.mime || '').split(';', 1)[0].trim().toLowerCase();
  const bytes = input.bytes instanceof Uint8Array ? input.bytes : null;
  const text = typeof input.text === 'string' ? input.text : (bytes && !binaryHint(compoundExt, mime) ? decodeTextBytes(bytes) : null);
  const viewMode = input.viewMode || null;
  const zoom = Number.isFinite(input.zoom) || (typeof input.zoom === 'string' && Number.isFinite(Number(input.zoom)))
    ? Math.max(50, Math.min(300, Number(input.zoom))) : 100;
  const page = Number.isInteger(input.page) && input.page >= 1 ? input.page : 1;
  const wrap = input.wrap !== false;
  const targetLine = Number.isInteger(input.line) && input.line >= 1 ? input.line : null;
  const disposers = [];
  const registerDispose = (fn) => { if (typeof fn === 'function') disposers.push(fn); };

  const makeObjectUrl = (fallbackMime) => {
    if (input.url) return input.url;
    if (!bytes || typeof URL?.createObjectURL !== 'function') return null;
    const objUrl = URL.createObjectURL(new Blob([bytes], { type: mime || fallbackMime }));
    registerDispose(() => URL.revokeObjectURL(objUrl));
    return objUrl;
  };

  // Check active document formats before other extension-based handlers.
  if (compoundExt === 'html' || compoundExt === 'htm' || mime === 'text/html' || mime === 'application/xhtml+xml') {
    const rawHtml = text ?? (bytes ? decodeTextBytes(bytes) : '');
    const mode = viewMode === 'source' ? 'source' : 'static';
    const bodyHtml = mode === 'source'
      ? `<div class="dsh-code-viewport" data-dsh-scrollport>${highlightCodeLines(rawHtml, 'html', { wrap, targetLine })}</div>`
      : staticPreviewFrame(name, buildStaticHtmlSrcdoc(rawHtml));
    return result('html', bodyHtml, { modes: ['static', 'source'], activeMode: mode, supportsWrap: mode === 'source' });
  }

  if (compoundExt === 'svg' || mime === 'image/svg+xml') {
    const rawSvg = text ?? (bytes ? decodeTextBytes(bytes) : '');
    const mode = viewMode === 'source' ? 'source' : 'rendered';
    let bodyHtml = '';
    if (mode === 'source') {
      bodyHtml = `<div class="dsh-code-viewport" data-dsh-scrollport>${highlightCodeLines(rawSvg, 'xml', { wrap, targetLine })}</div>`;
    } else if (rawSvg) {
      // Image mode also disables SVG scripts and external resource loads.
      const dataUrl = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(stripActivePreviewMarkup(rawSvg).toWellFormed())}`;
      const svgImage = `<img src="${e(dataUrl)}" alt="${e(name)}" style="display:block;max-width:100%;max-height:100vh">`;
      const srcdoc = staticPreviewDocument(svgImage, ' style="margin:0"');
      bodyHtml =
        `<div class="dsh-zoom-toolbar"><button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="-25">−</button><span data-dsh-zoom-label>${zoom}%</span><button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="25">+</button></div>` +
        `<div class="dsh-image-scrollport" data-document-zoom-scrollport><div data-dsh-pan-img style="transform:scale(${(zoom / 100).toFixed(2)});transform-origin:top left">${staticPreviewFrame(name, srcdoc, true)}</div></div>`;
    } else {
      bodyHtml = `<div class="dsh-empty-state"><p>${e(tr(doc, 'SVG 内容不可用。', 'SVG content unavailable.'))}</p></div>`;
    }
    return result('svg', bodyHtml, { modes: ['rendered', 'source'], activeMode: mode, zoom });
  }

  // 1. Unviewable binary container check (executables/disk images)
  if (unviewableBinaryPath(name) && !bytes && !input.url && !input.meta) {
    return result('binary', `<div class="dsh-empty-state" role="status"><p>${e(tr(doc, '此二进制文件类型不支持在线预览。', 'Inline preview is not supported for this binary file type.'))}</p></div>`);
  }

  // 2. CSV / TSV
  if (compoundExt === 'csv' || compoundExt === 'tsv' || mime === 'text/csv' || mime === 'text/tab-separated-values') {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    const mode = viewMode || 'table';
    const delim = compoundExt === 'tsv' || mime === 'text/tab-separated-values' ? '\t' : ',';
    let bodyHtml = '';
    if (mode === 'raw') {
      bodyHtml = `<div class="dsh-code-viewport" data-dsh-scrollport>${renderNumberedTextLines(rawText, { wrap, targetLine })}</div>`;
    } else {
      try {
        const { rows } = parseDelimitedRows(rawText, delim, DSH_EXCEL_LIMITS.maxCells);
        const header = rows[0] || [];
        const rest = rows.slice(1);
        bodyHtml =
          `<div class="dsh-table-wrap" data-dsh-csv-table>` +
          `<table class="dsh-table"><thead><tr>${header.map((c) => `<th>${e(c)}</th>`).join('')}</tr></thead>` +
          `<tbody>${rest.map((r) => `<tr>${r.map((c) => `<td>${e(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>` +
          `</div>`;
      } catch (err) {
        bodyHtml = `<div class="dsh-notice is-warn" role="alert">${e(err.message)}</div>` +
          `<div class="dsh-code-viewport" data-dsh-scrollport>${renderNumberedTextLines(rawText, { wrap, targetLine })}</div>`;
      }
    }
    return result('delimited', bodyHtml, { modes: ['table', 'raw'], activeMode: mode, supportsWrap: true });
  }

  // 3. Excel (.xlsx / .xls)
  if (compoundExt === 'xlsx' || compoundExt === 'xls' || mime.includes('spreadsheetml') || mime === 'application/vnd.ms-excel') {
    const limitsNote = tr(
      doc,
      `Excel 预览限制：上限 ${Math.round(DSH_EXCEL_LIMITS.maxBytes / 1048576)} MiB / ${DSH_EXCEL_LIMITS.maxCells.toLocaleString()} 单元格；显示已保存公式结果，不重新计算；不支持图表、图片/形状、条件格式与编辑。`,
      `Excel preview limits: up to ${Math.round(DSH_EXCEL_LIMITS.maxBytes / 1048576)} MiB / ${DSH_EXCEL_LIMITS.maxCells.toLocaleString()} cells. Displays saved formula results without recalculation; charts, shapes, conditional formatting, and editing are unsupported.`,
    );
    const parsed = bytes && compoundExt === 'xlsx'
      ? await inspectXlsxBytes(bytes, DSH_EXCEL_LIMITS).catch(() => null)
      : input.meta?.excel || null;
    if (parsed?.error === 'tooLarge') {
      return result('excel', `<div class="dsh-notice is-warn" role="alert">${e(tr(doc, '此表格超过预览大小限制。', 'This workbook exceeds the preview size limit.'))}</div><p class="dsh-meta-note">${e(limitsNote)}</p>`);
    }
    const sheets = parsed?.sheets || [];
    const activeSheetIdx = Math.max(0, Math.min(sheets.length - 1, (input.sheetIndex ?? 0)));
    const activeSheet = sheets[activeSheetIdx];
    const warnings = [];
    if (parsed?.unsupportedFeatures?.length) {
      warnings.push(
        tr(
          doc,
          `此工作簿包含不支持的要素（${parsed.unsupportedFeatures.join('、')}），建议使用系统应用打开以获得完整体验。`,
          `This workbook contains unsupported features (${parsed.unsupportedFeatures.join(', ')}). Open in a system application for full fidelity.`,
        ),
      );
    }
    if (parsed?.missingResults > 0) {
      warnings.push(
        tr(
          doc,
          '此工作簿包含未缓存结果的公式，部分单元格可能显示为空白。',
          'This workbook contains formulas without cached values; some cells may appear blank.',
        ),
      );
    }
    const tabsHtml = sheets.length
      ? `<div class="dsh-sheet-tabs" role="tablist">${sheets.map((s, idx) => `<button type="button" role="tab" class="dsh-sheet-tab${idx === activeSheetIdx ? ' is-active' : ''}" data-dsh-sheet-idx="${idx}" aria-selected="${idx === activeSheetIdx}">${e(s.name)}</button>`).join('')}</div>`
      : '';
    const gridHtml = activeSheet
      ? `<div class="dsh-table-wrap"><table class="dsh-table dsh-excel-grid"><tbody>${activeSheet.rows
          .map((row) => `<tr>${row.map((cell) => `<td title="${e(cell.formula || cell.value)}">${e(cell.value)}</td>`).join('')}</tr>`)
          .join('')}</tbody></table></div>`
      : `<div class="dsh-empty-state"><p>${e(tr(doc, '二进制 .xls 或外部表格请通过快速查看 / 系统应用打开以获得完整排版。', 'Open legacy .xls or external spreadsheets with Quick Look / system app for full layout.'))}</p></div>`;

    return result(
      'excel',
      `<div class="dsh-office-limits" data-dsh-excel-limits>${e(limitsNote)}</div>` +
        (warnings.length ? `<div class="dsh-notice is-warn" role="status">${e(warnings.join(' '))}</div>` : '') +
        tabsHtml +
        gridHtml,
    );
  }

  // 4. Word / PowerPoint (.doc, .docx, .ppt, .pptx)
  if (['doc', 'docx', 'ppt', 'pptx'].includes(compoundExt) || mime.includes('wordprocessingml') || mime.includes('presentationml')) {
    const officeNote = tr(
      doc,
      `Office 预览限制（缓存上限 ${DSH_OFFICE_LIMITS.maxCachedEntries} 份 / ${Math.round(DSH_OFFICE_LIMITS.maxCachedBytes / 1048576)} MiB）：不启动外部编辑器；复杂版式与缺失字体建议使用原生快速查看（Quick Look）。`,
      `Office preview limits (${DSH_OFFICE_LIMITS.maxCachedEntries} entries / ${Math.round(DSH_OFFICE_LIMITS.maxCachedBytes / 1048576)} MiB): external editors are never launched; use native Quick Look for full typography.`,
    );
    let previewBody = '';
    if (compoundExt === 'docx' && bytes) {
      const docx = await inspectDocxBytes(bytes).catch(() => null);
      if (docx?.paragraphs?.length) {
        previewBody = `<div class="dsh-office-doc">${docx.paragraphs.map((p) => `<p>${e(p)}</p>`).join('')}</div>`;
      }
    } else if (compoundExt === 'pptx' && bytes) {
      const pptx = await inspectPptxBytes(bytes).catch(() => null);
      if (pptx?.slides?.length) {
        previewBody = `<div class="dsh-office-slides">${pptx.slides
          .map((s, idx) => `<section class="dsh-slide-card"><h5>Slide ${idx + 1}</h5>${s.lines.map((l) => `<p>${e(l)}</p>`).join('')}</section>`)
          .join('')}</div>`;
      }
    } else if (input.meta?.paragraphs?.length) {
      previewBody = `<div class="dsh-office-doc">${input.meta.paragraphs.map((p) => `<p>${e(p)}</p>`).join('')}</div>`;
    }
    if (!previewBody) {
      previewBody = `<div class="dsh-empty-state"><p>${e(tr(doc, '二进制 Office 文档可通过快速查看或下载授权原件查看完整内容。', 'Use Quick Look or download the authorized original to view this binary Office document.'))}</p></div>`;
    }
    return result('office', `<div class="dsh-office-limits" data-dsh-office-limits>${e(officeNote)}</div>${previewBody}`, {
      supportsQuickLook: true,
    });
  }

  // 5. PDF (paged / zoom / text-selection shell)
  if (compoundExt === 'pdf' || mime === 'application/pdf') {
    const pdfUrl = makeObjectUrl('application/pdf');
    const textPages = input.meta?.pages || (bytes ? extractPdfTextPages(bytes) : []);
    const totalPages = Math.max(1, textPages.length || input.meta?.pageCount || 1);
    const curPage = Math.min(totalPages, page);
    const pageText = textPages[curPage - 1] || '';
    const mode = viewMode || (pdfUrl ? 'hybrid' : 'text');
    const fitWidth = input.zoom == null;
    const fitScale = Number.isFinite(input.fitScale) ? Math.max(25, Math.min(300, input.fitScale)) : 100;
    const hasFrame = Boolean(pdfUrl && mode !== 'text');
    const fitLabel = tr(doc, '适合宽度', 'Fit width');
    const zoomLabel = fitWidth && hasFrame
      ? (fitScale === 100 ? fitLabel : `${fitLabel} · ${fitScale}%`)
      : `${zoom}%`;

    const toolbar =
      `<div class="dsh-pdf-toolbar" data-dsh-pdf-toolbar>` +
      `<div class="dsh-pdf-nav">` +
      `<button type="button" class="dsh-btn-sm" data-dsh-pdf-page="${curPage - 1}"${curPage <= 1 ? ' disabled' : ''}>‹</button>` +
      `<span data-dsh-pdf-page-label>${curPage} / ${totalPages}</span>` +
      `<button type="button" class="dsh-btn-sm" data-dsh-pdf-page="${curPage + 1}"${curPage >= totalPages ? ' disabled' : ''}>›</button>` +
      `</div>` +
      `<div class="dsh-pdf-zoom">` +
      `<button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="-25">−</button>` +
      `<span data-dsh-zoom-label>${e(zoomLabel)}</span>` +
      `<button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="25">+</button>` +
      (hasFrame ? `<button type="button" class="dsh-btn-sm" data-dsh-act="pdf-fit-width" aria-pressed="${fitWidth && fitScale === 100}">${e(fitLabel)}</button>` : '') +
      `<button type="button" class="dsh-btn-sm" data-dsh-act="pdf-actual-size" aria-pressed="${!fitWidth && zoom === 100}">100%</button>` +
      `</div>` +
      `</div>`;

    // Chromium reads FitH, while the PDF.js viewer reads page-width.
    const fragment = `page=${curPage}&${fitWidth ? 'view=FitH&zoom=page-width' : `zoom=${zoom}`}`;
    const frameHtml = hasFrame
      ? `<div class="dsh-pdf-frame-wrap" data-dsh-pdf-frame-wrap style="--dsh-pdf-width:${fitWidth ? fitScale : 100}%"><iframe class="dsh-pdf-frame" src="${e(`${pdfUrl.split('#', 1)[0]}#${fragment}`)}" title="${e(name)}" referrerpolicy="no-referrer"></iframe></div>`
      : '';
    const textHtml =
      `<div class="dsh-pdf-text-shell" data-dsh-pdf-text style="font-size:${Math.round(13 * (zoom / 100))}px">` +
      `<div class="dsh-pdf-text-label">${e(tr(doc, `第 ${curPage} 页可选文本`, `Selectable text · Page ${curPage}`))}</div>` +
      `<div class="dsh-pdf-selectable" tabindex="0">${pageText ? e(pageText) : e(tr(doc, '（此页无内嵌可提取文本，可切换视图或使用快速查看）', '(No embedded selectable text on this page)'))}</div>` +
      `</div>`;

    return result('pdf', toolbar + frameHtml + textHtml, {
      modes: pdfUrl ? ['hybrid', 'text'] : ['text'],
      activeMode: mode,
      page: curPage,
      totalPages,
      zoom,
      supportsQuickLook: true,
    });
  }

  // 6. Markdown
  if (['md', 'markdown', 'mdx'].includes(compoundExt) || mime === 'text/markdown') {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    const mode = viewMode || 'rendered';
    const bodyHtml = mode === 'source'
      ? `<div class="dsh-code-viewport" data-dsh-scrollport>${renderNumberedTextLines(rawText, { wrap, targetLine })}</div>`
      : `<article class="dsh-markdown-body" data-dsh-scrollport>${renderMarkdownHtml(rawText)}</article>`;
    return result('markdown', bodyHtml, {
      modes: ['rendered', 'source'],
      activeMode: mode,
      supportsWrap: mode === 'source',
    });
  }

  // 8. Raster images (zoom & pan)
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'avif'].includes(compoundExt) || mime.startsWith('image/')) {
    const imgUrl = makeObjectUrl('image/png');
    const bodyHtml = imgUrl
      ? `<div class="dsh-zoom-toolbar"><button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="-25">−</button><span data-dsh-zoom-label>${zoom}%</span><button type="button" class="dsh-btn-sm" data-dsh-zoom-delta="25">+</button></div>` +
        `<div class="dsh-image-scrollport" data-document-zoom-scrollport><img class="dsh-preview-img" data-dsh-pan-img src="${e(imgUrl)}" alt="${e(name)}" style="transform:scale(${(zoom / 100).toFixed(2)});transform-origin:top left"></div>`
      : `<div class="dsh-empty-state"><p>${e(tr(doc, '缺少图片预览地址。', 'Image preview URL unavailable.'))}</p></div>`;
    return result('image', bodyHtml, { zoom, supportsQuickLook: true });
  }

  // 9. Audio / Video (Mimi Extensions)
  if (['mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'opus', 'weba'].includes(compoundExt) || mime.startsWith('audio/')) {
    const mediaUrl = makeObjectUrl('audio/mpeg');
    const bodyHtml =
      `<div class="dsh-media-card" data-dsh-audio>` +
      `<div class="dsh-media-title">${e(name)}</div>` +
      (mediaUrl
        ? `<audio class="dsh-audio-player" controls preload="metadata" src="${e(mediaUrl)}"></audio>`
        : `<p class="dsh-meta-note">${e(tr(doc, '音频流不可用。', 'Audio stream unavailable.'))}</p>`) +
      `</div>`;
    return result('audio', bodyHtml, { supportsQuickLook: true });
  }

  if (['mp4', 'mov', 'webm', 'm4v', 'mkv'].includes(compoundExt) || mime.startsWith('video/')) {
    const mediaUrl = makeObjectUrl('video/mp4');
    const bodyHtml =
      `<div class="dsh-media-card" data-dsh-video>` +
      `<div class="dsh-media-title">${e(name)}</div>` +
      (mediaUrl
        ? `<video class="dsh-video-player" controls playsinline preload="metadata" src="${e(mediaUrl)}"></video>`
        : `<p class="dsh-meta-note">${e(tr(doc, '视频流不可用。', 'Video stream unavailable.'))}</p>`) +
      `</div>`;
    return result('video', bodyHtml, { supportsQuickLook: true });
  }

  // 10. Archive TOC (ZIP / TAR / TAR.GZ / TGZ)
  if (['zip', 'tar', 'tar.gz', 'tgz', 'jar'].includes(compoundExt) || mime === 'application/zip' || mime === 'application/x-tar') {
    // Metadata alone omits link types and can contain only part of the directory.
    let entries = null;
    if (bytes) {
      if (compoundExt === 'zip' || compoundExt === 'jar' || mime === 'application/zip') {
        entries = parseZipEntries(bytes);
      } else if (compoundExt === 'tar.gz' || compoundExt === 'tgz') {
        const tarBytes = await gunzipBytes(bytes).catch(() => null);
        if (tarBytes) entries = parseTarEntries(tarBytes);
      } else {
        entries = parseTarEntries(bytes);
      }
    }
    const bodyHtml = entries && entries.length
      ? `<div class="dsh-archive-summary">${e(tr(doc, `共 ${entries.length} 个归档条目`, `${entries.length} archive entries`))}</div>` +
        `<div class="dsh-table-wrap"><table class="dsh-table dsh-archive-toc"><thead><tr><th>${e(tr(doc, '路径', 'Path'))}</th><th>${e(tr(doc, '大小', 'Size'))}</th></tr></thead>` +
        `<tbody>${entries.slice(0, 500).map((item) => `<tr><td class="dsh-mono">${e(item.name)}</td><td>${item.directory ? 'dir' : e(formatSize(item.uncompressedSize ?? item.size ?? 0))}</td></tr>`).join('')}</tbody></table></div>`
      : `<div class="dsh-empty-state"><p>${e(tr(doc, '无法解析归档目录。', 'Archive table of contents unavailable.'))}</p></div>`;
    return result('archive', bodyHtml);
  }

  // 11. EPUB
  if (compoundExt === 'epub' || mime === 'application/epub+zip') {
    const epub = bytes ? await inspectEpubBytes(bytes).catch(() => null) : null;
    const bodyHtml = epub
      ? `<div class="dsh-epub-card">` +
        `<h4>${e(epub.title || name)}</h4>` +
        `<div class="dsh-epub-meta">${e([epub.creator, epub.language].filter(Boolean).join(' · ') || 'EPUB')}</div>` +
        (epub.chapters?.length ? `<div class="dsh-epub-chapters"><b>${e(tr(doc, `章节 (${epub.chapters.length})`, `Chapters (${epub.chapters.length})`))}</b><ol>${epub.chapters.slice(0, 40).map((c) => `<li>${e(c)}</li>`).join('')}</ol></div>` : '') +
        (epub.excerpt ? `<div class="dsh-epub-excerpt">${e(epub.excerpt)}</div>` : '') +
        `</div>`
      : `<div class="dsh-empty-state"><p>${e(tr(doc, 'EPUB 元数据不可用。', 'EPUB metadata unavailable.'))}</p></div>`;
    return result('epub', bodyHtml, { supportsQuickLook: true });
  }

  // 12. Font (.ttf / .otf / .woff / .woff2)
  if (['ttf', 'otf', 'woff', 'woff2'].includes(compoundExt) || mime.startsWith('font/')) {
    const fontMeta = input.meta?.font || (bytes ? inspectFontBytes(bytes) : { format: compoundExt.toUpperCase(), bytes: null });
    const fontUrl = makeObjectUrl(`font/${compoundExt}`);
    const fontFamily = `MimiPreviewFont_${Math.random().toString(36).slice(2, 8)}`;
    const styleBlock = fontUrl
      ? `<style>@font-face{font-family:'${fontFamily}';src:url('${e(fontUrl)}');font-display:swap;}</style>`
      : '';
    const sampleStyle = fontUrl ? ` style="font-family:'${fontFamily}',sans-serif"` : '';
    const bodyHtml =
      `${styleBlock}<div class="dsh-font-card" data-dsh-font>` +
      `<div class="dsh-font-meta"><span>${e(fontMeta?.format || compoundExt.toUpperCase())}</span>${fontMeta?.bytes ? `<span>${e(formatSize(fontMeta.bytes))}</span>` : ''}</div>` +
      `<div class="dsh-font-waterfall"${sampleStyle}>` +
      `<div style="font-size:14px">Aa Bb Cc 0123456789 · 秘秘字体预览</div>` +
      `<div style="font-size:22px">The quick brown fox jumps over the lazy dog</div>` +
      `<div style="font-size:32px">清晰可读 · Typography Specimen</div>` +
      `</div></div>`;
    return result('font', bodyHtml);
  }

  // 13. JSON / JSONL
  if (compoundExt === 'json' || compoundExt === 'jsonl' || mime === 'application/json' || mime.endsWith('+json')) {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    const mode = viewMode || 'formatted';
    let display = rawText;
    let jsonError = null;
    if (mode === 'formatted' && compoundExt !== 'jsonl') {
      try {
        display = JSON.stringify(JSON.parse(rawText), null, 2);
      } catch (err) {
        jsonError = err.message;
      }
    }
    const bodyHtml =
      (jsonError ? `<div class="dsh-notice is-warn" role="status">${e(tr(doc, 'JSON 语法提示：', 'JSON parse notice: '))}${e(jsonError)}</div>` : '') +
      `<div class="dsh-code-viewport" data-dsh-scrollport>${highlightCodeLines(display, 'json', { wrap, targetLine })}</div>`;
    return result('json', bodyHtml, { modes: ['formatted', 'raw'], activeMode: mode, supportsWrap: true });
  }

  // 14. YAML
  if (compoundExt === 'yaml' || compoundExt === 'yml' || mime.includes('yaml')) {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    return result(
      'yaml',
      `<div class="dsh-code-viewport" data-dsh-scrollport>${highlightCodeLines(rawText, 'yaml', { wrap, targetLine })}</div>`,
      { supportsWrap: true },
    );
  }

  // 15. Code
  const CODE_EXTS = new Set([
    'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'py', 'rs', 'go', 'java', 'kt', 'swift',
    'c', 'cpp', 'h', 'hpp', 'cs', 'rb', 'php', 'sh', 'bash', 'zsh', 'css', 'scss',
    'sql', 'xml', 'toml', 'diff', 'patch',
  ]);
  if (CODE_EXTS.has(compoundExt) || /^text\/(javascript|typescript|css|xml|x-python|x-shellscript)|^application\/(javascript|typescript|xml|sql)/i.test(mime)) {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    return result(
      'code',
      `<div class="dsh-code-viewport" data-dsh-scrollport>${highlightCodeLines(rawText, compoundExt, { wrap, targetLine })}</div>`,
      { supportsWrap: true },
    );
  }

  // 16. Plain text fallback
  if (text !== null || mime.startsWith('text/') || !unviewableBinaryPath(name)) {
    const rawText = text ?? (bytes ? decodeTextBytes(bytes) : '');
    if (rawText.includes('\u0000')) {
      return result('binary', `<div class="dsh-empty-state" role="status"><p>${e(tr(doc, '检测到二进制字节，请下载授权原件。', 'Binary content detected; download the authorized original.'))}</p></div>`);
    }
    return result(
      'text',
      `<div class="dsh-code-viewport" data-dsh-scrollport>${renderNumberedTextLines(rawText, { wrap, targetLine })}</div>`,
      { supportsWrap: true },
    );
  }

  return result('binary', `<div class="dsh-empty-state"><p>${e(tr(doc, '此文件类型暂不支持在线预览。', 'Inline preview is not supported for this file type.'))}</p></div>`);

  function result(category, html, extra = {}) {
    const icon = resolveFileTypeIcon(name || input.path || category, { mime });
    return {
      category,
      name,
      mime: mime || null,
      icon,
      html,
      modes: extra.modes || null,
      activeMode: extra.activeMode || null,
      page: extra.page || null,
      totalPages: extra.totalPages || null,
      zoom: extra.zoom || null,
      supportsWrap: Boolean(extra.supportsWrap),
      supportsQuickLook: Boolean(extra.supportsQuickLook),
      dispose() {
        for (const fn of disposers) {
          try { fn(); } catch {}
        }
      },
      mount(container) {
        if (!container) return () => {};
        const cleanups = [];
        for (const img of container.querySelectorAll?.('[data-dsh-pan-img]') || []) {
          cleanups.push(bindImagePan(img));
        }
        if (targetLine && (category === 'code' || category === 'json' || category === 'yaml' || category === 'text' || extra.activeMode === 'source')) {
          const vp = container.querySelector?.('[data-dsh-scrollport]');
          const row = scrollToLine(vp, targetLine);
          if (row) markLine(vp, row, targetLine);
        } else if (input.anchor && category === 'markdown') {
          const vp = container.querySelector?.('[data-dsh-scrollport]');
          const heading = vp?.querySelector?.(`[data-md-anchor="${input.anchor}"]`);
          heading?.scrollIntoView?.({ block: 'start' });
        }
        return () => {
          for (const fn of cleanups) {
            try { fn(); } catch {}
          }
        };
      },
    };
  }
}

function binaryHint(ext, mime) {
  if (mime.startsWith('image/') && mime !== 'image/svg+xml') return true;
  if (mime.startsWith('audio/') || mime.startsWith('video/') || mime.startsWith('font/')) return true;
  if (mime === 'application/pdf' || mime === 'application/zip' || mime === 'application/epub+zip') return true;
  return new Set([
    'pdf', 'doc', 'docx', 'ppt', 'pptx', 'xls', 'xlsx',
    'png', 'jpg', 'jpeg', 'gif', 'webp', 'avif',
    'mp3', 'wav', 'flac', 'ogg', 'm4a', 'aac', 'opus', 'weba',
    'mp4', 'mov', 'webm', 'm4v', 'mkv',
    'zip', 'tar', 'tar.gz', 'tgz', 'jar', 'epub',
    'ttf', 'otf', 'woff', 'woff2',
  ]).has(ext);
}
