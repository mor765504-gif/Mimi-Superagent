// Producer/consumer contract checks only. These do not claim real model/next-turn delivery.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createBlockStore } from '../../../web/shared/genui-state.js';
import { GU_CAT, CATALOG_VERSION } from '../../../web/shared/genui/catalog.js';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
const actionsURL=process.env.UI26_U14_ROOT?pathToFileURL(resolve(process.env.UI26_U14_ROOT,'web/features/gu_actions/actions.js')):new URL('../../../web/features/gu_actions/actions.js',import.meta.url);
const exporterURL=process.env.UI26_U26_ROOT?pathToFileURL(resolve(process.env.UI26_U26_ROOT,'tools/export-genui-catalog.mjs')):new URL('../../../tools/export-genui-catalog.mjs',import.meta.url);
const {createActionController}=await import(actionsURL.href);
const {exportCatalog}=await import(exporterURL.href);

test('actual U26 exporter consumes actual U13 catalog/parser and validates its examples',async()=>{
 const {bundle}=await exportCatalog(new URL('../../../web/shared/genui/catalog.js',import.meta.url).pathname,actionsURL.pathname);
 assert.equal(bundle.catalog_version,CATALOG_VERSION);assert.deepEqual(bundle.components,Object.keys(GU_CAT).sort());assert.ok(bundle.examples.length);
});
test('actual U14 controller consumes U13 gate/action identity and persisted state revision',async()=>{
 const store=createBlockStore(),content='```mimi-ui\n<Card><Slider name="h" value="2"/><Actions><Button turn="Use {h}">go</Button><Button copy="Copy {h}">copy</Button></Actions></Card>\n```';let seq=0;
 const emit=name=>store.consume({name,payload:{session_id:'s1',message_id:'m1',native_message_id:'m1',native_identity:'verified',run_id:'r1',content,seq:++seq}});
 emit('assistant.completed');
 let submits=0,copies=[];
 const controller=createActionController({getBlock:()=>store.snapshot('s1','m1').blocks[0],authorize:s=>s==='s1',submit:async envelope=>{submits++;return{status:'fixture-captured',envelope}},lookup:async()=>({status:'unknown'}),writeText:async t=>copies.push(t)});
 const d={sessionId:'s1',messageId:'m1',blockId:'ui_0',k:'k.0.1.0',stateRevision:'0'};
 await assert.rejects(controller.click({dataset:d}),/尚未成功完成/);assert.equal(submits,0);
 emit('run.completed');store.setControl('s1','m1','ui_0','h',3,0);
 await assert.rejects(controller.click({dataset:d}),/状态已更新/);
 const receipt=await controller.click({dataset:{...d,stateRevision:'1'}});
 assert.equal(receipt.envelope.state_revision,1);assert.equal(receipt.envelope.kind,'turn');assert.equal(submits,1);
 assert.equal(store.snapshot('s1','m1').blocks[0].actions[d.k].turn,'Use 3');
 await controller.click({dataset:{...d,k:'k.0.1.1',stateRevision:'1'}});assert.deepEqual(copies,['Copy 3']);assert.equal(submits,1);
});
