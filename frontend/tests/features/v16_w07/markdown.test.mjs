import test from 'node:test';
import assert from 'node:assert/strict';
import {
  renderMarkdown,
  markdownToHTML,
  parseMarkdownBlocks,
  parseInlineRefs,
  safeHref,
  safeMediaUrl,
} from '../../../web/shared/genui/markdown.js';

test('renders headings, paragraphs, emphasis, inline code, lists, tables, blockquotes and hr', () => {
  const md = [
    '# Title One',
    '',
    'Hello **bold**, *italic*, ***both***, ~~strike~~, `inline <code/>`, and snake_case_var.',
    '',
    '> Quoted **line**',
    '> second line',
    '',
    '- alpha',
    '- [x] done item',
    '- [ ] todo item',
    '',
    '3. third',
    '4. fourth',
    '',
    '| Name | Count | Align |',
    '| :--- | :---: | ---: |',
    '| A\\|1 | 10 | right |',
    '',
    '---',
    '',
    '```js',
    'const x = "<script>alert(1)</script>";',
    '```',
  ].join('\n');

  const { html, blocks } = renderMarkdown(md, { renderPrefix: 'm1:t0' });
  assert.ok(blocks.length >= 7);
  assert.match(html, /<h1 class="md-h md-h1" data-render-key="m1:t0:b:0"[^>]*>Title One<\/h1>/);
  assert.match(html, /<strong>bold<\/strong>/);
  assert.match(html, /<em>italic<\/em>/);
  assert.match(html, /<strong><em>both<\/em><\/strong>/);
  assert.match(html, /<del>strike<\/del>/);
  assert.match(html, /<code class="md-inline-code">inline &lt;code\/&gt;<\/code>/);
  assert.match(html, /snake_case_var/, 'word underscores must not become italic');
  assert.match(html, /<blockquote class="md-quote"/);
  assert.match(html, /<ul class="md-list"/);
  assert.match(html, /data-checked="true"/);
  assert.match(html, /data-checked="false"/);
  assert.match(html, /<ol class="md-list"[^>]* start="3"/);
  assert.match(html, /<table class="md-table">/);
  assert.match(html, /style="text-align:center"/);
  assert.match(html, /style="text-align:right"/);
  assert.match(html, /<td style="text-align:left">A\|1<\/td>/);
  assert.match(html, /<hr class="md-hr"/);
  assert.match(html, /<pre class="md-code"[^>]* data-lang="js"[^>]*><code>const x = &quot;&lt;script&gt;alert\(1\)&lt;\/script&gt;&quot;;<\/code><\/pre>/);
});

test('always escapes raw HTML/scripts and blocks unsafe link/image protocols', () => {
  const payloads = [
    '<script>alert("xss")</script>',
    '<img src=x onerror=alert(1)>',
    '<svg onload="alert(1)"><a href="javascript:alert(1)">x</a></svg>',
    '<iframe src="https://evil.example"></iframe>',
    '[click](javascript:alert(1))',
    '[data](data:text/html,<script>alert(1)</script>)',
    '[vb](vbscript:msgbox(1))',
    '[proto](//evil.example/a)',
    '![untrusted](https://untrusted.example/pic.png)',
    '[ok](https://example.com/path?a=1&b=2)',
  ].join('\n\n');

  const html = markdownToHTML(payloads);
  assert.doesNotMatch(html, /<script/i);
  assert.doesNotMatch(html, /<iframe/i);
  assert.doesNotMatch(html, /<svg/i);
  assert.doesNotMatch(html, /<img\b/i, 'markdown image syntax must not emit unverified <img> tags');
  assert.doesNotMatch(html, /<[^>]*\bon(?:error|load|click)\s*=/i);
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
  assert.doesNotMatch(html, /href="javascript:/i);
  assert.doesNotMatch(html, /href="data:/i);
  assert.doesNotMatch(html, /href="vbscript:/i);
  assert.doesNotMatch(html, /href="\/\//i);
  assert.match(html, /&lt;script&gt;alert\(&quot;xss&quot;\)&lt;\/script&gt;/);
  assert.match(html, /<a class="md-link" href="https:\/\/example\.com\/path\?a=1&amp;b=2" target="_blank" rel="noopener noreferrer">ok<\/a>/);

  assert.equal(safeHref('https://example.com/a'), 'https://example.com/a');
  assert.equal(safeHref('http://example.com/a'), 'http://example.com/a');
  assert.equal(safeHref('javascript:alert(1)'), '');
  assert.equal(safeHref('data:text/html,hi'), '');
  assert.equal(safeHref('//evil.com'), '');
  assert.equal(safeMediaUrl('/api/materials/123/preview'), '/api/materials/123/preview');
  assert.equal(safeMediaUrl('/api/../secret'), '');
  assert.equal(safeMediaUrl('javascript:alert(1)'), '');
});

test('handles partial/unclosed fences and inline tokens gracefully during streaming', () => {
  const partial = 'Intro paragraph\n\n```python\ndef hello():\n  print("<hi>")';
  const res = renderMarkdown(partial, { renderPrefix: 'stream', streaming: true });
  assert.equal(res.blocks.length, 2);
  assert.equal(res.blocks[1].type, 'code');
  assert.equal(res.blocks[1].closed, false);
  assert.match(res.html, /data-render-stamp="/, 'completed preceding paragraph gets stable stamp');
  assert.match(res.html, /<pre class="md-code" data-render-key="stream:b:1" data-lang="python" data-streaming="true"><code>def hello\(\):\n  print\(&quot;&lt;hi&gt;&quot;\)<\/code><\/pre>/);

  const partialInline = 'Check **unfinished bold and [cite:src:abc';
  const inlineHtml = markdownToHTML(partialInline, { streaming: true });
  assert.match(inlineHtml, /Check \*\*unfinished bold and \[cite:src:abc/);
  assert.doesNotMatch(inlineHtml, /<button/);
});

test('renders inline cite/img refs via resolveRef and injectable leaves, degrading unverified refs safely', () => {
  const registry = {
    'src:a1b2c3d4e5f6': {
      ref: 'src:a1b2c3d4e5f6',
      title: 'Official Spec',
      source_url: 'https://docs.example.com/spec',
      read_depth: 'extracted',
      status: 'active',
    },
    'img:112233445566': {
      ref: 'img:112233445566',
      image_url: 'https://cdn.example.com/full.jpg',
      thumbnail_url: 'https://cdn.example.com/thumb.jpg',
      alt: 'Lobby photo',
      caption: 'Main lobby',
      source_ref: 'src:a1b2c3d4e5f6',
      source_url: 'https://docs.example.com/spec',
      width: 800,
      height: 600,
      status: 'active',
    },
    'img:deadbeef0000': {
      ref: 'img:deadbeef0000',
      caption: 'Broken exterior',
      source_url: 'https://docs.example.com/broken',
      status: 'remote_unavailable',
    },
  };
  const resolveRef = ref => registry[ref] || null;
  const text = 'Fact [cite:src:a1b2c3d4e5f6] and unverified [cite:src:unknown999] plus [img:img:112233445566] and [img:img:deadbeef0000] and [img:img:forged123]';

  const parsedRefs = parseInlineRefs(text);
  assert.equal(parsedRefs.length, 5);

  const degraded = renderMarkdown(text, { renderPrefix: 'r1', resolveRef, session_id: 's1', message_id: 'm1' });
  assert.match(degraded.html, /<button type="button" class="gu-cite"[^>]*data-ref="src:a1b2c3d4e5f6"[^>]*data-ref-status="verified"[^>]*>Official Spec<\/button>/);
  assert.match(degraded.html, /<span class="gu-cite gu-cite-unverified"[^>]*data-ref="src:unknown999" data-ref-status="unverified"/);
  assert.match(degraded.html, /data-media-slot="true" data-ref="img:112233445566" data-ref-status="verified" data-media-state="loading"/);
  assert.match(degraded.html, /src="https:\/\/cdn\.example\.com\/thumb\.jpg"/, 'thumbnail-first rendering');
  assert.match(degraded.html, /loading="lazy" decoding="async"/);
  assert.match(degraded.html, /data-ref="img:deadbeef0000" data-ref-status="remote_unavailable"/);
  assert.match(degraded.html, /Broken exterior/);
  assert.match(degraded.html, /data-ref="img:forged123" data-ref-status="unverified"/);
  assert.doesNotMatch(degraded.html, /forged123"><img/);

  // Injectable leaves override built-in degraded rendering.
  const leafCalls = [];
  const withLeaves = renderMarkdown('See [cite:src:a1b2c3d4e5f6] and [ref:img:112233445566]', {
    renderPrefix: 'r2',
    resolveRef,
    leaves: {
      research: {
        renderInlineCite(props) {
          leafCalls.push(['cite', props.ref]);
          return `<sup class="w11-cite" data-ref="${props.ref}">${props.label}</sup>`;
        },
      },
      media: {
        renderImage(props) {
          leafCalls.push(['img', props.ref]);
          return `<figure class="w08-img" data-media-slot="true" data-ref="${props.ref}">${props.alt}</figure>`;
        },
      },
    },
  });
  assert.deepEqual(leafCalls, [['cite', 'src:a1b2c3d4e5f6'], ['img', 'img:112233445566']]);
  assert.match(withLeaves.html, /class="w11-cite"/);
  assert.match(withLeaves.html, /class="w08-img"/);
  assert.match(withLeaves.html, /data-render-key="r2:ref:0:src:a1b2c3d4e5f6"/);
  assert.match(withLeaves.html, /data-render-key="r2:ref:1:img:112233445566"/);
});
