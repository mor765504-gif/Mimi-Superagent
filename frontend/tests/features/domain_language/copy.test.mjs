import test from 'node:test';
import assert from 'node:assert/strict';
import {answersHTML} from '../../../web/features/enterprise_finance/answers.js';
import {acceptanceHTML} from '../../../web/features/workshop_accept/feature.js';
const doc=lang=>({documentElement:{lang}});
test('finance preserves data while localizing fixed copy and unverified citations',()=>{
 const state={revision:'r1',status:'waiting',message:'',answer:{answer:'模型内容',citations:[{document_id:'d',revision:'r1',page:2,table:1,row:3,column:4,text:'数据',verification_status:'unverified'}]}};
 const zh=answersHTML(state,doc('zh')),en=answersHTML(state,doc('en'));
 assert.match(zh,/处理中/);assert.match(en,/Processing/);assert.match(zh,/未核验/);assert.match(en,/Unverified/);
 for(const value of ['模型内容','数据','r1']){assert.ok(zh.includes(value));assert.ok(en.includes(value));}
 assert.match(en,/Open source/);assert.match(zh,/打开原文/);
});
test('acceptance distinguishes unknown, running, rejection and verified acceptance in both languages',()=>{
 for(const [view,zh,en] of [[{state:'UNKNOWN'},'验收状态未知','Acceptance status unknown'],[{state:'RUNNING'},'正在执行只读验收','Read-only acceptance running'],[{state:'REJECTED'},'验收被拒绝','Acceptance rejected'],[{state:'ACCEPTED',accepted:true},'验收通过','Acceptance passed']]){
  assert.ok(acceptanceHTML(view,'t',doc('zh')).includes(zh));assert.ok(acceptanceHTML(view,'t',doc('en')).includes(en));
 }
 assert.doesNotMatch(acceptanceHTML({state:'ACCEPTED',accepted:false},'t',doc('en')),/Acceptance passed/);
});
