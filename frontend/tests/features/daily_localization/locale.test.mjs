import test from 'node:test';
import assert from 'node:assert/strict';
import {translator,language} from '../../../web/shared/i18n.js';
import {renderTracking} from '../../../web/features/mimi_tasks/view.js';
import {createGoalsAdapter,advanceText} from '../../../web/features/mimi_goals/adapter.js';
test('one locale source follows document language and only explicit UI keys',()=>{
 const doc={documentElement:{lang:'en'}};
 const t=translator({label:['名字','Name']},doc);
 assert.equal(language(doc),'en');assert.equal(t('label'),'Name');assert.equal(t('名字'),'名字');
 doc.documentElement.lang='zh-CN';assert.equal(t('label'),'名字');
});
test('domain enum, action, IDs, user text and date strings stay outside translations',()=>{
 globalThis.document={documentElement:{lang:'en'}};
 const item={id:'waiting:名字',domain:'waiting',title:'名字',record:{status:'needs_more',since:'2026-11-04',expect_by:'2026-11-05'},done:false};
 const html=renderTracking({items:[item],isPending:()=>false},{detail:item.id,drafts:{},loaded:true});
 assert(html.includes('data-status="needs_more"'));assert(html.includes('data-id="waiting:名字"'));assert(html.includes('<b>名字</b>'));assert(html.includes('2026-11-05'));assert(html.includes('Needs more information'));
 delete globalThis.document;
});
test('goal mutation unknown retry retains body and key across locale switch; native prompt stays unchanged',async()=>{
 const bodies=[];let fail=true;
 const adapter=createGoalsAdapter({http:async(_,options)=>{bodies.push(options.body);if(fail){fail=false;throw Error('lost ack');}return {applied:true,reason:null};}});
 const args={goal_id:'goal:名字',title:'第一步',expected_version:7};
 globalThis.document={documentElement:{lang:'zh-CN'}};
 await assert.rejects(adapter.command('append_step',args));
 const prompt=advanceText({goal_id:'g',version:7,title:'名字',steps:[]});
 globalThis.document.documentElement.lang='en';await adapter.command('append_step',args);
 assert.deepEqual(bodies[0],bodies[1]);assert.equal(advanceText({goal_id:'g',version:7,title:'名字',steps:[]}),prompt);
 delete globalThis.document;
});
