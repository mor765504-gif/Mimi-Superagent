import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveIcon } from '../web/shared/icons/resolve.js';
import { normalizeSourceItem } from '../web/shared/activity/sanitize.js';
import {readFileSync} from 'node:fs';
const site=(url,extra={})=>resolveIcon({kind:'source',id:'claude',url,...extra});
test('exact source hostname mapping, no lookalike match',()=>{
 assert.equal(site('https://github.com/a/b').src,'/web/assets/icons/brand/github.svg');
 assert.equal(site('https://www.youtube.com/watch').src,'/web/assets/icons/brand/youtube.svg');
 for(const url of ['https://github.com.attacker.example/','https://claude.fake.example/','https://github.com@attacker.example/','javascript:alert(1)'])assert.equal(site(url).brandHit,false);
});
test('favicon must bind exact hostname and never use remote URL',()=>{
 const png='data:image/png;base64,iVBORw0KGgo=';
 assert.equal(site('https://arxiv.org/abs/a',{cached_favicon_url:png,favicon_host:'arxiv.org'}).source,'cached_favicon');
 assert.equal(site('https://arxiv.org/abs/a',{cached_favicon_url:png,favicon_host:'example.org'}).source,'brand_local');
 assert.equal(site('https://arxiv.org/abs/a',{cached_favicon_url:'https://other.example/icon.png',favicon_host:'arxiv.org'}).source,'brand_local');
 assert.equal(site('https://unbranded.example/abs/a',{cached_favicon_url:png,favicon_host:'unbranded.example'}).source,'cached_favicon');
 assert.equal(site('https://unbranded.example/abs/a',{cached_favicon_url:png,favicon_host:'example.org'}).source,'system_fallback');
 assert.equal(site('https://unbranded.example/abs/a',{cached_favicon_url:'https://other.example/icon.png',favicon_host:'unbranded.example'}).source,'system_fallback');
 const normalized=normalizeSourceItem({source_url:'https://arxiv.org/abs/a',cached_favicon_url:png,favicon_host:'arxiv.org'});
 assert.equal(normalized.cached_favicon_url,png);assert.equal(normalized.favicon_host,'arxiv.org');
});
test('MCP explicit identity mapping and 277 inventory records',()=>{
 assert.equal(resolveIcon({service_id:'hugging_face',kind:'service'}).src,'/web/assets/icons/brand/huggingface.svg');
 assert.equal(resolveIcon({service_id:'google_drive',name:'Google Drive',kind:'service'}).brand_scope,'vendor');
 const inventory=JSON.parse(readFileSync(new URL('../web/assets/icons/mcp-service-icon-inventory.json',import.meta.url),'utf8'));
 assert.equal(inventory.rows.length,277); assert.equal(new Set(inventory.rows.map(r=>r.service_id)).size,277);
 assert.equal(Object.values(inventory.counts).reduce((a,b)=>a+b,0),277);
});
