import test from 'node:test';
import assert from 'node:assert/strict';
import {todayHTML,scheduleHTML,moveHTML} from '../../../web/features/mimi_today_brief/view.js';
const model={date:'2026-11-05',weekday:'周四',tasks:{status:'ok',today:[{task_id:'task:1',title:'等待回复',status:'waiting'}],upcoming_count:0,undated_count:0,snoozed_count:0},waiting:{status:'empty'},schedule:{status:'empty'},feed:{status:'empty',unread_count:0},goals:{status:'empty'},morning:{status:'unavailable',error:'diagnostic 原始'}};
test('Today and schedule translate fixed copy while preserving data and native IDs',()=>{
 globalThis.document={documentElement:{lang:'en'}};
 try{
  let h=todayHTML(model)+scheduleHTML({status:'empty',data:{}},null,null,'UTC')+moveHTML('task:1','2026-11-05');
  for(const text of ['Waiting for replies','Record commitment','Move daily plan','value="FIXED"','task:1','2026-11-05','Thursday','等待回复','diagnostic 原始'])assert.ok(h.includes(text),text);
  globalThis.document.documentElement.lang='zh-CN';h=todayHTML(model)+scheduleHTML({status:'empty',data:{}},null,null,'UTC');assert.ok(h.includes('等待回复'));assert.ok(h.includes('记录固定日程'));
 }finally{delete globalThis.document;}
});
