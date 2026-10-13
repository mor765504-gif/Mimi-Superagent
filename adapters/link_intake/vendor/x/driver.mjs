// Fixed JSON-only boundary: no network, eval, dynamic imports or artifact code.
import { readSync } from 'node:fs';
import { renderArticleToHtml } from './article.mjs';
const MAX_INPUT = 2 * 1024 * 1024;
const MAX_OUTPUT = 4 * 1024 * 1024;
const chunks = []; let total = 0;
const buffer = Buffer.alloc(65536);
for (;;) {
  const count = readSync(0, buffer, 0, Math.min(buffer.length, MAX_INPUT - total + 1), null);
  if (!count) break;
  total += count;
  if (total > MAX_INPUT) throw new Error('article_input_limit');
  chunks.push(Buffer.from(buffer.subarray(0, count)));
}
const input = Buffer.concat(chunks);
const data = JSON.parse(input.toString('utf8'));
// Upstream permits generated inline HTML in styled segments. Shield source text
// with unused one-UTF16-unit markers so offsets remain exact and user HTML stays
// literal even beside generated MEDIA/MARKDOWN entities. Restore as HTML entities
// only after the trusted renderer has finished.
const present = JSON.stringify(data);
const usedMarkers = new Set();
for (let index = 0; index < present.length; index++) {
  const code = present.charCodeAt(index);
  if (code >= 0xe000 && code <= 0xf8ff) usedMarkers.add(code);
}
const markers = [];
for (let code = 0xe000; code <= 0xf8ff && markers.length < 3; code++) {
  const char = String.fromCharCode(code);
  if (!usedMarkers.has(code)) markers.push(char);
}
if (markers.length !== 3) throw new Error('article_text_marker_limit');
const shield = text => text.replace(/&/g, markers[0]).replace(/</g, markers[1]).replace(/>/g, markers[2]);
for (const block of data.content.blocks) block.text = shield(block.text);
for (const entity of data.content.entityMap) {
  if (typeof entity?.value?.data?.markdown === 'string') entity.value.data.markdown = shield(entity.value.data.markdown);
}
const output = renderArticleToHtml(data.content, {
  fullRenderer: true,
  mediaEntities: data.media_entities,
  photoUrlTransform: url => Object.hasOwn(data.photo_map, url) ? data.photo_map[url] : 'missing-media'
});
output.html = output.html.replaceAll(markers[0], '&amp;').replaceAll(markers[1], '&lt;').replaceAll(markers[2], '&gt;');
const encoded = JSON.stringify(output);
if (Buffer.byteLength(encoded) > MAX_OUTPUT) throw new Error('article_output_limit');
process.stdout.write(encoded);
