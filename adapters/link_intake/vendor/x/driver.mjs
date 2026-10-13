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
const idPattern = /^[A-Za-z0-9_-]{1,128}$/;
const allowedIds = new Set(data.allowed_asset_ids);
if ([...allowedIds].some(id => typeof id !== 'string' || !idPattern.test(id))) throw new Error('article_asset_id_invalid');
for (const row of data.media_entities) {
  const id = data.media_map?.[row.media_id];
  if (typeof id !== 'string' || !allowedIds.has(id)) throw new Error('article_media_mapping_invalid');
  if (row.media_info.__typename === 'ApiImage') {
    row.media_info = {__typename: 'ApiImage', original_img_url: id};
  } else if (row.media_info.__typename === 'ApiVideo') {
    // Never interpolate source URLs into upstream HTML templates, including
    // variants, video_info, fallback URL and additional opaque metadata fields.
    row.media_info = {__typename: 'ApiVideo', variants: [{url: id}], media_url_https: id};
  } else throw new Error('article_media_type_invalid');
}
for (const entity of data.content.entityMap) {
  if (!['MEDIA','MARKDOWN','TWEET'].includes(entity?.value?.type)) throw new Error('article_entity_unsupported');
  if (entity.value.type === 'TWEET' && (typeof entity.value.data.tweetId !== 'string' || !/^[1-9][0-9]{0,19}$/.test(entity.value.data.tweetId))) throw new Error('article_tweet_reference_invalid');
}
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
  photoUrlTransform: id => allowedIds.has(id) ? id : 'unresolved-media'
});
output.html = output.html.replaceAll(markers[0], '&amp;').replaceAll(markers[1], '&lt;').replaceAll(markers[2], '&gt;');
const encoded = JSON.stringify(output);
if (Buffer.byteLength(encoded) > MAX_OUTPUT) throw new Error('article_output_limit');
process.stdout.write(encoded);
