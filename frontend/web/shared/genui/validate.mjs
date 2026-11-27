// Canonical native parser/evaluator used by the backend, not a second handwritten catalog.
import { createBlockStore } from '../genui-state.js';
import { GU_CAT, CATALOG_VERSION, V17M_EXTENSION_VERSION, V17M_EXTENSION_TAGS, GENUI_BUDGETS } from './catalog.js';
import { compileBlock } from './blocks.js';

let raw=''; for await(const chunk of process.stdin) raw+=chunk;
try {
 const req=JSON.parse(raw||'{}');
 if(req.operation==='catalog') {
  console.log(JSON.stringify({
   catalog_version:CATALOG_VERSION,
   tags:GU_CAT,
   extension_version:V17M_EXTENSION_VERSION,
   extension_tags:V17M_EXTENSION_TAGS,
   budgets:GENUI_BUDGETS,
   validator_version:'genui-v1.1-absolute-1',
   capabilities:{absoluteChecklist:true,boundedV17m:true},
  }));
 } else if(req.operation==='validate') {
  const b=req.block||{};
  const compiled=compileBlock({
   raw_markup:String(b.raw_markup??''),
   closed:b.closed!==false,
   catalog_version:b.catalog_version||CATALOG_VERSION,
   status:b.status||'complete',
   session_id:b.session_id||'validate',
   message_id:b.message_id||'validate',
   block_id:b.block_id||'ui_0',
   state_revision:b.state_revision??0,
   state:b.state,
   native_identity:b.native_identity,
  });
  console.log(JSON.stringify({
   valid:compiled.valid,
   diagnostics:compiled.diagnostics,
   budgets:GENUI_BUDGETS,
   block:compiled,
  }));
 } else {
  const store=createBlockStore();
  if(req.record) store.restore(req.record,{provenance:'core'});
  if(req.operation==='event') {
   if(req.event.name==='chat:identity')store.bindIdentity(req.event.payload);
   else store.consume(req.event);
  }
  if(req.operation==='control') {
   const p=req.control;
   store.setControl(req.record.session_id,req.record.message_id,p.block_id,p.name,p.value,p.expected_version);
  }
  console.log(JSON.stringify(req.operation==='event'?store.all()[0]||null:store.snapshot(req.record.session_id,req.record.message_id)));
 }
} catch(error) { console.error(error.message); process.exitCode=1; }
