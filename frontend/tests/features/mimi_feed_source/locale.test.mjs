import test from 'node:test';
import assert from 'node:assert/strict';
import {listHTML,detailHTML} from '../../../web/features/mimi_feed_source/view.js';
const item={provider:'ai_daily',content_id:'feed:ai_daily:test',title:'未读',author:'作者未知',url:'https://example.test/item',points:['要点'],summary:'原文',freshness:'stale',published_at:'2026-11-05',unread:true};
test('feed translations affect fixed copy only and retain source data',()=>{
 globalThis.document={documentElement:{lang:'en'}};
 try {
  const list=listHTML([item],[]), detail=detailHTML(item,{pending:true,error:'diagnostic 原文'});
  assert.match(list,/aria-label="Unread"/);assert.match(list,/<b>未读<\/b>/);assert.match(list,/作者未知/);
  assert.match(detail,/Key points/);assert.match(detail,/>要点<\/span>/);assert.match(detail,/2026-11-05/);assert.match(detail,/Sending…/);assert.match(detail,/diagnostic 原文/);
  globalThis.document.documentElement.lang='zh-CN';assert.match(listHTML([item]),/aria-label="未读"/);assert.match(detailHTML(item),/发到对话/);
 } finally {delete globalThis.document;}
});
