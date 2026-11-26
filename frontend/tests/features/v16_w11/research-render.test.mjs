import { describe, expect, test } from 'bun:test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  READ_DEPTHS,
  RESEARCH_EVENTS,
  isValidScopedRef,
  renderInlineCite,
  renderPlainResearchSummary,
  renderSourcesPanel,
  resolveScopedRef,
} from '../../../web/shared/genui/research/index.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const RESEARCH_CSS_PATH = path.resolve(__dirname, '../../../web/shared/genui/research/research.css');

function makeRefRegistry(entries) {
  const map = new Map(entries.map(e => [e.ref, e]));
  return (ref) => map.get(ref) || null;
}

const SAMPLE_REFS = [
  {
    ref: 'src:1111111111aa',
    kind: 'source',
    read_depth: 'verified',
    title: 'CUHK Shenzhen Campus Handbook',
    source_url: 'https://www.cuhk.edu.cn/en/campus/handbook',
    caption: 'Official residence hall guide and dining hours.',
    entity: 'CUHK-Shenzhen',
    provider: 'parallel',
    engine: 'web',
    published_at: '2026-09-01',
    page: '14',
    license: 'CC-BY-4.0',
    cached_favicon_url: '/web/assets/icons/system/globe.svg',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'evd:2222222222bb',
    kind: 'evidence',
    read_depth: 'extracted',
    title: 'Architectural Spec Sheet',
    source_url: 'https://arch.example.org/specs/hall-a',
    excerpt: 'Extracted structural layout of Block A courtyard.',
    entity_hint: 'Block A Courtyard',
    provider: 'page_extract',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'img:3333333333cc',
    kind: 'image',
    read_depth: 'snippet',
    title: 'Library Exterior West Wing',
    source_url: 'https://commons.wikimedia.org/wiki/File:Library_West.jpg',
    image_url: 'https://upload.wikimedia.org/wikipedia/commons/library_west.jpg',
    thumbnail_url: 'https://upload.wikimedia.org/wikipedia/commons/thumb/library_west.jpg',
    caption: 'West entrance viewed from main plaza',
    alt: 'West entrance of the library',
    entity_hint: 'Main Library',
    provider: 'searxng_images',
    engine: 'wikimedia',
    source_ref: 'src:1111111111aa',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'src:4444444444dd',
    kind: 'source',
    read_depth: 'discovered',
    title: 'Unopened Search Result Candidate',
    source_url: 'https://candidate-only.example.net/list',
    provider: 'parallel',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'src:5555555555ee',
    kind: 'source',
    read_depth: 'verified',
    is_candidate: true,
    title: 'Process Candidate Explicitly Flagged',
    source_url: 'https://process-cand.example.net/raw',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'src:6666666666ff',
    kind: 'source',
    read_depth: 'verified',
    title: 'Other Session Secret Doc',
    source_url: 'https://private.example.org/secret',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-OTHER', message_id: 'msg-9' },
  },
  {
    ref: 'src:7777777777aa',
    kind: 'source',
    read_depth: 'extracted',
    title: 'Minimal Bare Record',
    source_url: 'https://bare.example.org/doc',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'src:8888888888bb',
    kind: 'source',
    read_depth: 'verified',
    title: 'Malicious Link Payload <script>alert(1)</script>',
    source_url: 'javascript:alert(document.cookie)',
    cached_favicon_url: 'javascript:evil()',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
  {
    ref: 'img:9999999999cc',
    kind: 'image',
    read_depth: 'verified',
    title: 'Unavailable Remote Photo',
    source_url: 'https://archive.example.org/photo/42',
    image_url: 'https://cdn.example.org/gone.jpg',
    caption: 'Original caption must survive remote failure',
    status: 'remote_unavailable',
    scope: { owner_ref: 'user:alice', profile_id: 'prof:1', session_id: 'sess-A', message_id: 'msg-1' },
  },
];

function makeCtx(overrides = {}) {
  return {
    locale: 'en-US',
    owner_ref: 'user:alice',
    profile_id: 'prof:1',
    session_id: 'sess-A',
    message_id: 'msg-1',
    resolveRef: makeRefRegistry(SAMPLE_REFS),
    ...overrides,
  };
}

describe('W11 · Scoped Ref Validation & Resolution', () => {
  test('validates canonical S2 scoped ref formats strictly', () => {
    expect(isValidScopedRef('src:1111111111aa')).toBe(true);
    expect(isValidScopedRef('evd:abcdef012345')).toBe(true);
    expect(isValidScopedRef('img:0000000000ff')).toBe(true);
    expect(isValidScopedRef('src:short')).toBe(false);
    expect(isValidScopedRef('url:1111111111aa')).toBe(false);
    expect(isValidScopedRef('javascript:alert(1)')).toBe(false);
    expect(isValidScopedRef('')).toBe(false);
  });

  test('enforces exact session_id and owner_ref scope match', () => {
    const ctx = makeCtx();
    const ok = resolveScopedRef('src:1111111111aa', ctx);
    expect(ok.resolved).toBe(true);
    expect(ok.read_depth).toBe('verified');
    expect(ok.verified).toBe(true);

    const crossSession = resolveScopedRef('src:6666666666ff', ctx);
    expect(crossSession.resolved).toBe(false);
    expect(crossSession.unverified).toBe(true);
    expect(crossSession.reason).toBe('scope_mismatch');

    const crossOwner = resolveScopedRef('src:1111111111aa', makeCtx({ owner_ref: 'user:bob' }));
    expect(crossOwner.resolved).toBe(false);
    expect(crossOwner.reason).toBe('scope_mismatch');
  });

  test('exports canonical READ_DEPTHS and RESEARCH_EVENTS constants', () => {
    expect(READ_DEPTHS).toEqual(['discovered', 'snippet', 'extracted', 'verified']);
    expect(RESEARCH_EVENTS.MEDIA_OPEN).toBe('mimi:media-open');
    expect(RESEARCH_EVENTS.SOURCES_OPEN).toBe('mimi:sources-open');
    expect(RESEARCH_EVENTS.EVIDENCE_FOLLOWUP).toBe('mimi:evidence-followup');
  });
});

describe('W11 · renderInlineCite', () => {
  test('resolves src:, evd:, and img: scoped refs into interactive badges', () => {
    const ctx = makeCtx();
    const srcHtml = renderInlineCite({ ref: 'src:1111111111aa', label: '1' }, ctx);
    expect(srcHtml).toContain('data-research-cite="resolved"');
    expect(srcHtml).toContain('data-ref="src:1111111111aa"');
    expect(srcHtml).toContain('data-ref-kind="source"');
    expect(srcHtml).toContain('data-read-depth="verified"');
    expect(srcHtml).toContain('data-cite-status="verified"');
    expect(srcHtml).toContain('>1<');

    const evdHtml = renderInlineCite({ ref: 'evd:2222222222bb' }, ctx);
    expect(evdHtml).toContain('data-ref-kind="evidence"');
    expect(evdHtml).toContain('data-read-depth="extracted"');

    const imgHtml = renderInlineCite({ ref: 'img:3333333333cc' }, ctx);
    expect(imgHtml).toContain('data-ref-kind="image"');
    expect(imgHtml).toContain('data-read-depth="snippet"');
  });

  test('downgrades unknown, malformed, and cross-session refs as unverified (never clickable verified)', () => {
    const ctx = makeCtx();
    const unknownHtml = renderInlineCite({ ref: 'src:deadbeef0000', scope: 'verified' }, ctx);
    expect(unknownHtml).toContain('data-research-cite="unverified"');
    expect(unknownHtml).toContain('data-cite-status="unverified"');
    expect(unknownHtml).toContain('<span ');
    expect(unknownHtml).not.toContain('data-read-depth="verified"');

    const crossSessionHtml = renderInlineCite({ ref: 'src:6666666666ff', scope: 'verified' }, ctx);
    expect(crossSessionHtml).toContain('data-research-cite="unverified"');
    expect(crossSessionHtml).toContain('data-unverified-reason="scope_mismatch"');
    expect(crossSessionHtml).not.toContain('Other Session Secret Doc');

    // Model props.scope="verified" must NEVER elevate a snippet ref to verified
    const forgedScopeHtml = renderInlineCite({ ref: 'img:3333333333cc', scope: 'verified' }, ctx);
    expect(forgedScopeHtml).toContain('data-read-depth="snippet"');
    expect(forgedScopeHtml).not.toContain('data-read-depth="verified"');
  });

  test('marks raw process candidates distinctly and escapes XSS payloads', () => {
    const ctx = makeCtx();
    const candHtml = renderInlineCite({ ref: 'src:4444444444dd' }, ctx);
    expect(candHtml).toContain('data-research-cite="candidate"');
    expect(candHtml).toContain('data-candidate-only="true"');
    expect(candHtml).toContain('data-read-depth="discovered"');

    const xssHtml = renderInlineCite({ ref: 'src:8888888888bb', label: '<img onerror=alert(1)>' }, ctx);
    expect(xssHtml).not.toContain('<script>');
    expect(xssHtml).not.toContain('<img onerror');
    expect(xssHtml).not.toContain('javascript:');
    expect(xssHtml).toContain('&lt;img onerror=alert(1)&gt;');
  });
});

describe('W11 · renderSourcesPanel (Provenance, Safety & Anti-Fabrication)', () => {
  test('renders verified/extracted/snippet citations separately from process candidates and unverified refs', () => {
    const ctx = makeCtx();
    const html = renderSourcesPanel(
      {
        title: 'Research Sources',
        refs: 'src:1111111111aa, evd:2222222222bb, img:3333333333cc, src:4444444444dd, src:5555555555ee, src:6666666666ff',
      },
      ctx,
    );

    expect(html).toContain('data-citation-count="3"');
    expect(html).toContain('data-candidate-count="2"');
    expect(html).toContain('data-unverified-count="1"');

    // Extract sections to guarantee zero mixing
    const citationsStart = html.indexOf('data-research-section="citations"');
    const suppStart = html.indexOf('data-research-section="supplementary"');
    const unverifiedStart = html.indexOf('data-research-section="unverified"');
    expect(citationsStart).toBeGreaterThan(-1);
    expect(suppStart).toBeGreaterThan(citationsStart);
    expect(unverifiedStart).toBeGreaterThan(suppStart);

    const headerPart = html.slice(0, citationsStart);
    const citationsPart = html.slice(citationsStart, suppStart);
    const suppPart = html.slice(suppStart, unverifiedStart);

    // Header domain pills must NEVER include raw process candidate domains
    expect(headerPart).toContain('cuhk.edu.cn');
    expect(headerPart).not.toContain('candidate-only.example.net');
    expect(headerPart).not.toContain('process-cand.example.net');

    // Conclusion citations section has verified, extracted, snippet ONLY
    expect(citationsPart).toContain('data-read-depth-badge="verified"');
    expect(citationsPart).toContain('data-read-depth-badge="extracted"');
    expect(citationsPart).toContain('data-read-depth-badge="snippet"');
    expect(citationsPart).not.toContain('Unopened Search Result Candidate');
    expect(citationsPart).not.toContain('Process Candidate Explicitly Flagged');
    expect(citationsPart).not.toContain('Other Session Secret Doc');

    // Supplementary candidates section holds discovered & process candidates with candidate-only markers
    expect(suppPart).toContain('data-candidate-only="true"');
    expect(suppPart).toContain('Unopened Search Result Candidate');
    expect(suppPart).toContain('Process Candidate Explicitly Flagged');
    expect(suppPart).toContain('data-read-depth-badge="discovered"');
  });

  test('NEVER fabricates favicons, summaries/excerpts, dates, or page numbers when absent', () => {
    const ctx = makeCtx();
    const html = renderSourcesPanel({ refs: 'src:7777777777aa', expanded: true }, ctx);

    expect(html).toContain('Minimal Bare Record');
    expect(html).toContain('href="https://bare.example.org/doc"');
    expect(html).toContain('target="_blank" rel="noopener noreferrer"');
    expect(html).toContain('data-read-depth-badge="extracted"');

    // Anti-fabrication checks:
    expect(html).toContain('data-icon-source="system_fallback"');
    expect(html).not.toContain('favicon.ico');
    expect(html).not.toContain('<img ');
    expect(html).not.toContain('data-research-excerpt');
    expect(html).not.toContain('data-meta-kind="date"');
    expect(html).not.toContain('<time ');
    expect(html).not.toContain('data-meta-kind="page"');
    expect(html).not.toContain('data-meta-kind="license"');
  });

  test('renders explicitly observed provenance fields when genuinely present', () => {
    const ctx = makeCtx();
    const html = renderSourcesPanel({ refs: 'src:1111111111aa', expanded: true }, ctx);

    expect(html).toContain('data-icon-source="cached_favicon"');
    expect(html).toContain('src="/web/assets/icons/system/globe.svg"');
    expect(html).toContain('Official residence hall guide and dining hours.');
    expect(html).toContain('2026-09-01');
    expect(html).toContain('Page 14');
    expect(html).toContain('CC-BY-4.0');
    expect(html).toContain('parallel · web');
    expect(html).toContain('CUHK-Shenzhen');
  });

  test('strips unsafe javascript: links/favicons and preserves remote_unavailable provenance', () => {
    const ctx = makeCtx();
    const html = renderSourcesPanel({ refs: 'src:8888888888bb, img:9999999999cc', expanded: true }, ctx);

    expect(html).not.toContain('javascript:');
    expect(html).not.toContain('<script>');
    expect(html).toContain('mimi-research-title--static');
    expect(html).toContain('Unavailable Remote Photo');
    expect(html).toContain('Original caption must survive remote failure');
    expect(html).toContain('Remote unavailable');
    expect(html).toContain('href="https://archive.example.org/photo/42"');
  });

  test('renders plain-text research summary excluding candidates and unverified refs', () => {
    const ctx = makeCtx();
    const text = renderPlainResearchSummary(
      { refs: 'src:1111111111aa, src:4444444444dd, src:6666666666ff' },
      ctx,
    );
    expect(text).toContain('[1] CUHK Shenzhen Campus Handbook [Verified] (https://www.cuhk.edu.cn/en/campus/handbook)');
    expect(text).not.toContain('Unopened Search Result Candidate');
    expect(text).not.toContain('Other Session Secret Doc');
  });
});

describe('W11 · research.css Contract', () => {
  test('includes dark mode, narrow viewport, focus-visible, and prefers-reduced-motion rules', () => {
    const css = fs.readFileSync(RESEARCH_CSS_PATH, 'utf8');
    expect(css).toContain('[data-theme="dark"]');
    expect(css).toContain('@media (max-width: 520px)');
    expect(css).toContain('@media (prefers-reduced-motion: reduce)');
    expect(css).toContain(':focus-visible');
    expect(css).toContain('.mimi-lightbox');
    expect(css).toContain('.mimi-cite');
    expect(css).toContain('.mimi-research-sources');
  });
});
