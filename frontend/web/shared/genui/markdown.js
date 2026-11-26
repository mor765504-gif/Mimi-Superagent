// Safe vanilla-JS Markdown renderer for VNext16 mixed Markdown / GenUI streaming.
// Guarantees raw HTML/scripts are always escaped and only verified refs render media/citations.

export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}[c]));

export function safeHref(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return '';
  if (!/^https?:\/\//i.test(trimmed)) return '';
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
    return parsed.toString();
  } catch {
    return '';
  }
}

export function safeMediaUrl(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return '';
  if (trimmed.startsWith('/api/') && !trimmed.startsWith('//') && !trimmed.includes('..')) {
    return trimmed;
  }
  return safeHref(trimmed);
}

// Deterministic lightweight hash for stable data-render-stamp on completed Markdown blocks.
function hashString(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return 'md_' + (h >>> 0).toString(36);
}

const REF_TOKEN_RE = /^\[(cite|img|ref):([A-Za-z0-9:_-]+)(?:\|([^\]\n]*))?\]/;

export function parseInlineRefs(text) {
  if (typeof text !== 'string' || !text) return [];
  const refs = [];
  const re = /\[(cite|img|ref):([A-Za-z0-9:_-]+)(?:\|([^\]\n]*))?\]/g;
  let m;
  while ((m = re.exec(text))) {
    const normalized = normalizeRefToken(m[1], m[2], m[3]);
    if (normalized) refs.push({ ...normalized, start: m.index, end: m.index + m[0].length, raw: m[0] });
  }
  return refs;
}

function normalizeRefToken(prefix, body, label) {
  if (!body) return null;
  if (prefix === 'img') {
    const ref = body.startsWith('img:') ? body : body;
    return { kind: 'img', ref, canonicalRef: body.startsWith('img:') ? body : `img:${body}`, label: label ?? '' };
  }
  if (prefix === 'cite') {
    const ref = body;
    return { kind: 'cite', ref, canonicalRef: /^(src|evd):/.test(body) ? body : `src:${body}`, label: label ?? '' };
  }
  if (prefix === 'ref') {
    if (body.startsWith('img:')) return { kind: 'img', ref: body, canonicalRef: body, label: label ?? '' };
    if (body.startsWith('src:') || body.startsWith('evd:')) return { kind: 'cite', ref: body, canonicalRef: body, label: label ?? '' };
    return { kind: 'cite', ref: body, canonicalRef: body, label: label ?? '' };
  }
  return null;
}

function resolveScopedRef(token, options) {
  const resolver = options?.resolveRef;
  if (typeof resolver !== 'function') return null;
  const scope = {
    session_id: options.session_id || '',
    message_id: options.message_id || '',
    presentation_key: options.presentation_key || '',
    run_id: options.run_id || '',
  };
  let resolved = resolver(token.ref, scope);
  if (!resolved && token.canonicalRef && token.canonicalRef !== token.ref) {
    resolved = resolver(token.canonicalRef, scope);
  }
  if (!resolved || typeof resolved !== 'object') return null;
  return resolved;
}

function ensureKeyOnHtml(html, renderKey, fallbackClass) {
  const trimmed = String(html ?? '').trim();
  if (!trimmed) return '';
  if (/data-render-key="/.test(trimmed)) return trimmed;
  if (/^<[A-Za-z][\w-]*/.test(trimmed)) {
    return trimmed.replace(/^<([A-Za-z][\w-]*)/, `<$1 data-render-key="${esc(renderKey)}"`);
  }
  return `<span class="${esc(fallbackClass)}" data-render-key="${esc(renderKey)}">${trimmed}</span>`;
}

function renderInlineRef(token, refIndex, options) {
  const renderKey = `${options.renderPrefix || 'md'}:ref:${refIndex}:${token.ref}`;
  const resolved = resolveScopedRef(token, options);
  const verified = Boolean(resolved && resolved.status !== 'unverified');
  const leafCtx = {
    renderKey,
    session_id: options.session_id || '',
    message_id: options.message_id || '',
    presentation_key: options.presentation_key || '',
    leaves: options.leaves || {},
    resolveRef: options.resolveRef || null,
    emit: options.emit || null,
    esc,
  };

  if (token.kind === 'cite') {
    const props = {
      ref: resolved?.ref || token.ref,
      label: token.label || resolved?.label || resolved?.title || token.ref,
      scope: resolved?.read_depth || '',
      resolved: verified ? resolved : null,
    };
    const leaf = options.leaves?.research?.renderInlineCite;
    if (typeof leaf === 'function') {
      try {
        const out = leaf(props, leafCtx);
        if (typeof out === 'string' && out.trim()) return ensureKeyOnHtml(out, renderKey, 'gu-cite-wrap');
      } catch {
        // Degrade cleanly if leaf fails.
      }
    }
    if (!verified) {
      const text = token.label || token.ref;
      return `<span class="gu-cite gu-cite-unverified" data-render-key="${esc(renderKey)}" data-ref="${esc(token.ref)}" data-ref-status="unverified" title="未核实引用">[${esc(text)}]</span>`;
    }
    const label = token.label || resolved.title || resolved.source_title || resolved.ref || token.ref;
    const sourceUrl = safeHref(resolved.source_url || resolved.url || '');
    return `<button type="button" class="gu-cite" data-render-key="${esc(renderKey)}" data-ref="${esc(props.ref)}" data-ref-status="verified" data-mimi-sources-open="true" data-session-id="${esc(options.session_id || '')}" data-message-id="${esc(options.message_id || '')}"${sourceUrl ? ` data-source-url="${esc(sourceUrl)}"` : ''}>${esc(label)}</button>`;
  }

  // Inline image ref token
  const props = {
    ref: resolved?.ref || token.ref,
    src: verified ? safeMediaUrl(resolved.image_url || resolved.src || '') : '',
    thumb: verified ? safeMediaUrl(resolved.thumbnail_url || resolved.thumb || '') : '',
    alt: token.label || resolved?.alt || resolved?.title || resolved?.caption || '图片',
    caption: resolved?.caption || '',
    title: resolved?.title || '',
    source_ref: resolved?.source_ref || '',
    source_url: safeHref(resolved?.source_url || ''),
    width: Number.isFinite(Number(resolved?.width)) ? Number(resolved.width) : undefined,
    height: Number.isFinite(Number(resolved?.height)) ? Number(resolved.height) : undefined,
    align: 'inline',
    status: verified ? (resolved.status || 'active') : 'unverified',
    resolved: verified ? resolved : null,
  };

  const leaf = options.leaves?.media?.renderImage;
  if (typeof leaf === 'function') {
    try {
      const out = leaf(props, leafCtx);
      if (typeof out === 'string' && out.trim()) {
        const keyed = ensureKeyOnHtml(out, renderKey, 'gu-inline-media');
        if (/data-media-slot=/.test(keyed)) return keyed;
        return `<span class="gu-inline-media" data-render-key="${esc(renderKey)}" data-media-slot="true" data-ref="${esc(props.ref)}">${keyed}</span>`;
      }
    } catch {
      // Degrade cleanly if leaf fails.
    }
  }

  if (!verified) {
    return `<span class="gu-img-slot gu-img-unverified" data-render-key="${esc(renderKey)}" data-media-slot="true" data-ref="${esc(token.ref)}" data-ref-status="unverified" data-media-state="unverified"><span class="gu-img-fallback">${esc(token.label || '未核实图片引用')} (${esc(token.ref)})</span></span>`;
  }

  const displaySrc = props.thumb || props.src;
  if (props.status === 'remote_unavailable' || !displaySrc) {
    const cap = props.caption || props.title || props.alt;
    const srcLink = props.source_url
      ? ` <a class="md-link" href="${esc(props.source_url)}" target="_blank" rel="noopener noreferrer">查看原出处</a>`
      : '';
    return `<span class="gu-img-slot gu-img-unavailable" data-render-key="${esc(renderKey)}" data-media-slot="true" data-ref="${esc(props.ref)}" data-ref-status="remote_unavailable" data-media-state="error"><span class="gu-img-fallback">${esc(cap)}（原图暂不可访问）</span>${srcLink}</span>`;
  }

  const dimAttrs = (props.width > 0 && props.height > 0)
    ? ` width="${Math.round(props.width)}" height="${Math.round(props.height)}" style="aspect-ratio:${Math.round(props.width)}/${Math.round(props.height)}"`
    : '';
  return `<span class="gu-img-slot" data-render-key="${esc(renderKey)}" data-media-slot="true" data-ref="${esc(props.ref)}" data-ref-status="verified" data-media-state="loading" data-session-id="${esc(options.session_id || '')}" data-message-id="${esc(options.message_id || '')}"><button type="button" class="gu-img-trigger" data-mimi-media-open="true" data-ref="${esc(props.ref)}" data-src="${esc(props.src || displaySrc)}" data-thumb="${esc(props.thumb)}" data-alt="${esc(props.alt)}" data-caption="${esc(props.caption)}" data-title="${esc(props.title)}" data-source-ref="${esc(props.source_ref)}" data-source-url="${esc(props.source_url)}" data-session-id="${esc(options.session_id || '')}" data-message-id="${esc(options.message_id || '')}"><img class="gu-img-el" data-gu-media-img="true" loading="lazy" decoding="async" referrerpolicy="no-referrer" src="${esc(displaySrc)}" alt="${esc(props.alt)}"${dimAttrs}></button>${props.caption ? `<span class="gu-img-cap">${esc(props.caption)}</span>` : ''}<span class="gu-img-err-msg" hidden>图片加载失败${props.source_url ? ` · <a class="md-link" href="${esc(props.source_url)}" target="_blank" rel="noopener noreferrer">原出处</a>` : ''}</span></span>`;
}

function escapeWithMentions(text) {
  return esc(text).replace(/(^|[\s(（[【,，。:：;；!！?？])@([一-龥A-Za-z]+)/g, '$1<span class="mention">@$2</span>');
}

function renderInline(src, options, refCounter, refsOut) {
  let out = '';
  let plain = '';
  let i = 0;

  const flushPlain = () => {
    if (!plain) return;
    out += escapeWithMentions(plain);
    plain = '';
  };

  while (i < src.length) {
    const ch = src[i];

    // Hard/soft newline inside paragraph
    if (ch === '\n') {
      flushPlain();
      out += '<br>';
      i++;
      continue;
    }

    // Backslash escape for punctuation
    if (ch === '\\' && i + 1 < src.length && /[\\`*_{}[\]()#+\-.!|>~]/.test(src[i + 1])) {
      plain += src[i + 1];
      i += 2;
      continue;
    }

    // Inline code span: `...` or ``...``
    if (ch === '`') {
      let ticks = 0;
      while (i + ticks < src.length && src[i + ticks] === '`') ticks++;
      const delim = '`'.repeat(ticks);
      const close = src.indexOf(delim, i + ticks);
      if (close >= 0) {
        flushPlain();
        let code = src.slice(i + ticks, close);
        if (code.length >= 2 && code.startsWith(' ') && code.endsWith(' ') && /[^ ]/.test(code)) {
          code = code.slice(1, -1);
        }
        out += `<code class="md-inline-code">${esc(code)}</code>`;
        i = close + ticks;
        continue;
      }
      plain += delim;
      i += ticks;
      continue;
    }

    // Inline ref tokens: [cite:...], [img:...], [ref:...]
    if (ch === '[') {
      const slice = src.slice(i);
      const refMatch = slice.match(REF_TOKEN_RE);
      if (refMatch) {
        const token = normalizeRefToken(refMatch[1], refMatch[2], refMatch[3]);
        if (token) {
          flushPlain();
          const idx = refCounter.value++;
          refsOut.push(token);
          out += renderInlineRef(token, idx, options);
          i += refMatch[0].length;
          continue;
        }
      }
      // Markdown link: [label](url)
      const linkEnd = findBracketClose(src, i);
      if (linkEnd > i && src[linkEnd + 1] === '(') {
        const parenEnd = findParenClose(src, linkEnd + 1);
        if (parenEnd > linkEnd + 1) {
          const labelRaw = src.slice(i + 1, linkEnd);
          const urlRaw = src.slice(linkEnd + 2, parenEnd).trim().replace(/^<(.+)>$/, '$1').split(/\s+/)[0] || '';
          const safe = safeHref(urlRaw);
          flushPlain();
          if (safe) {
            out += `<a class="md-link" href="${esc(safe)}" target="_blank" rel="noopener noreferrer">${renderInline(labelRaw, options, refCounter, refsOut)}</a>`;
          } else {
            // Unsafe URL (e.g. javascript:, data:) degrades strictly to escaped text.
            out += renderInline(labelRaw, options, refCounter, refsOut);
          }
          i = parenEnd + 1;
          continue;
        }
      }
    }

    // Markdown image syntax: ![alt](target)
    if (ch === '!' && src[i + 1] === '[') {
      const altEnd = findBracketClose(src, i + 1);
      if (altEnd > i + 1 && src[altEnd + 1] === '(') {
        const parenEnd = findParenClose(src, altEnd + 1);
        if (parenEnd > altEnd + 1) {
          const altRaw = src.slice(i + 2, altEnd);
          const targetRaw = src.slice(altEnd + 2, parenEnd).trim().replace(/^<(.+)>$/, '$1').split(/\s+/)[0] || '';
          flushPlain();
          if (/^(?:ref:)?img:[A-Za-z0-9:_-]+$/.test(targetRaw)) {
            const cleanRef = targetRaw.replace(/^ref:/, '');
            const token = { kind: 'img', ref: cleanRef, canonicalRef: cleanRef, label: altRaw };
            const idx = refCounter.value++;
            refsOut.push(token);
            out += renderInlineRef(token, idx, options);
          } else {
            // Never auto-fetch arbitrary model-authored URLs as verified images.
            const safe = safeHref(targetRaw);
            out += safe
              ? `<a class="md-link md-img-link" href="${esc(safe)}" target="_blank" rel="noopener noreferrer">${esc(altRaw || safe)}</a>`
              : esc(altRaw || src.slice(i, parenEnd + 1));
          }
          i = parenEnd + 1;
          continue;
        }
      }
    }

    // Bold + Italic: ***...***
    if (src.startsWith('***', i)) {
      const close = src.indexOf('***', i + 3);
      if (close > i + 3) {
        flushPlain();
        out += `<strong><em>${renderInline(src.slice(i + 3, close), options, refCounter, refsOut)}</em></strong>`;
        i = close + 3;
        continue;
      }
    }

    // Bold: **...** or __...__
    if (src.startsWith('**', i)) {
      const close = src.indexOf('**', i + 2);
      if (close > i + 2) {
        flushPlain();
        out += `<strong>${renderInline(src.slice(i + 2, close), options, refCounter, refsOut)}</strong>`;
        i = close + 2;
        continue;
      }
    }
    if (src.startsWith('__', i) && (i === 0 || !/\w/.test(src[i - 1]))) {
      const close = findDelimClose(src, '__', i + 2, true);
      if (close > i + 2) {
        flushPlain();
        out += `<strong>${renderInline(src.slice(i + 2, close), options, refCounter, refsOut)}</strong>`;
        i = close + 2;
        continue;
      }
    }

    // Strikethrough: ~~...~~
    if (src.startsWith('~~', i)) {
      const close = src.indexOf('~~', i + 2);
      if (close > i + 2) {
        flushPlain();
        out += `<del>${renderInline(src.slice(i + 2, close), options, refCounter, refsOut)}</del>`;
        i = close + 2;
        continue;
      }
    }

    // Italic: *...*
    if (ch === '*' && src[i + 1] !== '*' && src[i + 1] !== ' ') {
      const close = findSingleItalicClose(src, '*', i + 1);
      if (close > i + 1) {
        flushPlain();
        out += `<em>${renderInline(src.slice(i + 1, close), options, refCounter, refsOut)}</em>`;
        i = close + 1;
        continue;
      }
    }

    // Italic: _..._ (respect word boundaries so foo_bar_baz stays intact)
    if (ch === '_' && src[i + 1] !== '_' && src[i + 1] !== ' ' && (i === 0 || !/\w/.test(src[i - 1]))) {
      const close = findSingleItalicClose(src, '_', i + 1, true);
      if (close > i + 1) {
        flushPlain();
        out += `<em>${renderInline(src.slice(i + 1, close), options, refCounter, refsOut)}</em>`;
        i = close + 1;
        continue;
      }
    }

    plain += ch;
    i++;
  }

  flushPlain();
  return out;
}

function findBracketClose(src, start) {
  let depth = 0;
  for (let i = start; i < src.length; i++) {
    if (src[i] === '\\') { i++; continue; }
    if (src[i] === '[') depth++;
    else if (src[i] === ']') {
      depth--;
      if (depth === 0) return i;
    } else if (src[i] === '\n') return -1;
  }
  return -1;
}

function findParenClose(src, start) {
  let depth = 0;
  for (let i = start; i < src.length; i++) {
    if (src[i] === '\\') { i++; continue; }
    if (src[i] === '(') depth++;
    else if (src[i] === ')') {
      depth--;
      if (depth === 0) return i;
    } else if (src[i] === '\n') return -1;
  }
  return -1;
}

function findDelimClose(src, delim, from, wordBoundary = false) {
  let pos = from;
  while (pos < src.length) {
    const idx = src.indexOf(delim, pos);
    if (idx < 0) return -1;
    const after = src[idx + delim.length] || '';
    if (!wordBoundary || !/\w/.test(after)) return idx;
    pos = idx + delim.length;
  }
  return -1;
}

function findSingleItalicClose(src, ch, from, wordBoundary = false) {
  for (let i = from; i < src.length; i++) {
    if (src[i] === '\\') { i++; continue; }
    if (src[i] === '`') {
      const end = src.indexOf('`', i + 1);
      if (end > i) { i = end; continue; }
    }
    if (src[i] === ch) {
      if (src[i + 1] === ch) { i++; continue; }
      if (src[i - 1] === ' ') continue;
      if (wordBoundary && /\w/.test(src[i + 1] || '')) continue;
      return i;
    }
  }
  return -1;
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
  if (trimmed.endsWith('|') && !trimmed.endsWith('\\|')) trimmed = trimmed.slice(0, -1);
  const cells = [];
  let cur = '';
  for (let i = 0; i < trimmed.length; i++) {
    if (trimmed[i] === '\\' && trimmed[i + 1] === '|') {
      cur += '|';
      i++;
    } else if (trimmed[i] === '|') {
      cells.push(cur.trim());
      cur = '';
    } else {
      cur += trimmed[i];
    }
  }
  cells.push(cur.trim());
  return cells;
}

function parseTableSeparator(line) {
  if (!line || !line.includes('|') && !/^\s*:?-{3,}:?\s*$/.test(line)) return null;
  const cells = splitTableRow(line);
  if (!cells.length) return null;
  const aligns = [];
  for (const cell of cells) {
    if (!/^:?-{3,}:?$/.test(cell)) return null;
    if (cell.startsWith(':') && cell.endsWith(':')) aligns.push('center');
    else if (cell.endsWith(':')) aligns.push('right');
    else if (cell.startsWith(':')) aligns.push('left');
    else aligns.push('');
  }
  return aligns;
}

const FENCE_RE = /^ {0,3}(`{3,}|~{3,})([^\n]*)$/;
const HEADING_RE = /^ {0,3}(#{1,6})(?:\s+(.*?))?\s*#*\s*$/;
const HR_RE = /^ {0,3}(?:(\*\s*){3,}|(-\s*){3,}|(_\s*){3,})$/;
const UL_RE = /^(\s*)([-*+])\s+(.*)$/;
const OL_RE = /^(\s*)(\d+)\.\s+(.*)$/;
const BQ_RE = /^ {0,3}>\s?(.*)$/;

function isBlockStart(lines, idx) {
  const line = lines[idx];
  if (!line || !line.trim()) return true;
  if (FENCE_RE.test(line) || HEADING_RE.test(line) || HR_RE.test(line) || BQ_RE.test(line) || UL_RE.test(line) || OL_RE.test(line)) {
    return true;
  }
  if (idx + 1 < lines.length && line.includes('|') && parseTableSeparator(lines[idx + 1])) {
    return true;
  }
  return false;
}

export function parseMarkdownBlocks(src) {
  if (typeof src !== 'string' || !src) return [];
  const normalized = src.replace(/\r\n?/g, '\n');
  const lines = normalized.split('\n');
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }

    // Fenced code block (handles unclosed streaming fences gracefully)
    const fenceMatch = line.match(FENCE_RE);
    if (fenceMatch) {
      const char = fenceMatch[1][0];
      const size = fenceMatch[1].length;
      const lang = fenceMatch[2].trim().split(/\s+/)[0] || '';
      const startLine = i;
      i++;
      const codeLines = [];
      let closed = false;
      while (i < lines.length) {
        const closeMatch = lines[i].match(FENCE_RE);
        if (closeMatch && closeMatch[1][0] === char && closeMatch[1].length >= size && !closeMatch[2].trim()) {
          closed = true;
          i++;
          break;
        }
        codeLines.push(lines[i]);
        i++;
      }
      blocks.push({ type: 'code', lang, text: codeLines.join('\n'), closed, line: startLine });
      continue;
    }

    // ATX Heading
    const headingMatch = line.match(HEADING_RE);
    if (headingMatch) {
      blocks.push({ type: 'heading', depth: headingMatch[1].length, text: headingMatch[2] || '', line: i });
      i++;
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(line)) {
      blocks.push({ type: 'hr', line: i });
      i++;
      continue;
    }

    // Blockquote
    if (BQ_RE.test(line)) {
      const startLine = i;
      const quoteLines = [];
      while (i < lines.length && BQ_RE.test(lines[i])) {
        quoteLines.push(lines[i].match(BQ_RE)[1]);
        i++;
      }
      blocks.push({ type: 'blockquote', text: quoteLines.join('\n'), line: startLine });
      continue;
    }

    // GFM Pipe Table
    if (i + 1 < lines.length && line.includes('|')) {
      const aligns = parseTableSeparator(lines[i + 1]);
      if (aligns) {
        const startLine = i;
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|') && !FENCE_RE.test(lines[i]) && !HEADING_RE.test(lines[i])) {
          rows.push(splitTableRow(lines[i]));
          i++;
        }
        blocks.push({ type: 'table', headers, aligns, rows, line: startLine });
        continue;
      }
    }

    // Unordered or Ordered List
    const ulMatch = line.match(UL_RE);
    const olMatch = !ulMatch ? line.match(OL_RE) : null;
    if (ulMatch || olMatch) {
      const ordered = Boolean(olMatch);
      const startLine = i;
      const startNumber = ordered ? Number(olMatch[2]) : 1;
      const items = [];
      while (i < lines.length) {
        const m = ordered ? lines[i].match(OL_RE) : lines[i].match(UL_RE);
        if (!m) break;
        const rawText = m[3];
        const taskMatch = !ordered ? rawText.match(/^\[( |x|X)\]\s+(.*)$/) : null;
        items.push({
          text: taskMatch ? taskMatch[2] : rawText,
          checked: taskMatch ? taskMatch[1].toLowerCase() === 'x' : null,
          indent: m[1].length,
        });
        i++;
      }
      blocks.push({ type: 'list', ordered, start: startNumber, items, line: startLine });
      continue;
    }

    // Paragraph
    const startLine = i;
    const paraLines = [line];
    i++;
    while (i < lines.length && !isBlockStart(lines, i)) {
      paraLines.push(lines[i]);
      i++;
    }
    blocks.push({ type: 'paragraph', text: paraLines.join('\n'), line: startLine });
  }

  return blocks;
}

function renderBlock(block, idx, isLast, options, refCounter, refsOut) {
  const prefix = options.renderPrefix || 'md';
  const renderKey = `${prefix}:b:${idx}`;
  const mutable = Boolean(options.streaming && isLast);
  const stampAttr = html => mutable ? '' : ` data-render-stamp="${hashString(renderKey + ':' + html)}"`;

  switch (block.type) {
    case 'heading': {
      const tag = `h${block.depth}`;
      const inner = renderInline(block.text, options, refCounter, refsOut);
      return `<${tag} class="md-h md-h${block.depth}" data-render-key="${esc(renderKey)}"${stampAttr(inner)}>${inner}</${tag}>`;
    }
    case 'code': {
      const escaped = esc(block.text);
      const langAttr = block.lang ? ` data-lang="${esc(block.lang)}"` : '';
      const streamAttr = block.closed ? '' : ' data-streaming="true"';
      return `<pre class="md-code" data-render-key="${esc(renderKey)}"${langAttr}${streamAttr}${stampAttr(block.lang + ':' + block.closed + ':' + escaped)}><code>${escaped}</code></pre>`;
    }
    case 'hr':
      return `<hr class="md-hr" data-render-key="${esc(renderKey)}"${stampAttr('hr')}>`;
    case 'blockquote': {
      const nested = renderMarkdown(block.text, {
        ...options,
        renderPrefix: `${renderKey}:q`,
        streaming: mutable,
      });
      for (const r of nested.refs) refsOut.push(r);
      return `<blockquote class="md-quote" data-render-key="${esc(renderKey)}"${stampAttr(nested.html)}>${nested.html}</blockquote>`;
    }
    case 'table': {
      const thead = `<thead><tr>${block.headers.map((h, ci) => {
        const align = block.aligns[ci];
        const alignAttr = align ? ` style="text-align:${align}"` : '';
        return `<th${alignAttr}>${renderInline(h, options, refCounter, refsOut)}</th>`;
      }).join('')}</tr></thead>`;
      const tbody = `<tbody>${block.rows.map((row, ri) => `<tr data-render-key="${esc(renderKey)}:r:${ri}">${block.headers.map((_, ci) => {
        const align = block.aligns[ci];
        const alignAttr = align ? ` style="text-align:${align}"` : '';
        return `<td${alignAttr}>${renderInline(row[ci] ?? '', options, refCounter, refsOut)}</td>`;
      }).join('')}</tr>`).join('')}</tbody>`;
      const inner = `<table class="md-table">${thead}${tbody}</table>`;
      return `<div class="md-table-wrap" data-render-key="${esc(renderKey)}"${stampAttr(inner)}>${inner}</div>`;
    }
    case 'list': {
      const tag = block.ordered ? 'ol' : 'ul';
      const startAttr = block.ordered && block.start !== 1 ? ` start="${block.start}"` : '';
      const itemsHtml = block.items.map((item, li) => {
        const inner = renderInline(item.text, options, refCounter, refsOut);
        if (item.checked !== null) {
          return `<li class="md-task" data-checked="${item.checked}" data-render-key="${esc(renderKey)}:i:${li}"><span class="md-task-box" aria-hidden="true">${item.checked ? '☑' : '☐'}</span><span>${inner}</span></li>`;
        }
        return `<li data-render-key="${esc(renderKey)}:i:${li}">${inner}</li>`;
      }).join('');
      return `<${tag} class="md-list" data-render-key="${esc(renderKey)}"${startAttr}${stampAttr(itemsHtml)}>${itemsHtml}</${tag}>`;
    }
    case 'paragraph':
    default: {
      const inner = renderInline(block.text, options, refCounter, refsOut);
      return `<p class="md-p" data-render-key="${esc(renderKey)}"${stampAttr(inner)}>${inner}</p>`;
    }
  }
}

export function renderMarkdown(src, options = {}) {
  if (typeof src !== 'string' || !src) {
    return { html: '', blocks: [], refs: [] };
  }
  const blocks = parseMarkdownBlocks(src);
  const refs = [];
  const refCounter = { value: 0 };
  const html = blocks
    .map((block, idx) => renderBlock(block, idx, idx === blocks.length - 1, options, refCounter, refs))
    .join('');
  return { html, blocks, refs };
}

export function markdownToHTML(src, options = {}) {
  return renderMarkdown(src, options).html;
}

export function markdownToPlainText(src) {
  if (typeof src !== 'string') return '';
  return src;
}
