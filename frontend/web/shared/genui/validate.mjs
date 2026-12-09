// Canonical native parser/evaluator used by the backend, not a second handwritten catalog.
import { createBlockStore } from '../genui-state.js';
import { GU_CAT, CATALOG_VERSION } from './catalog.js';
let raw=''; for await(const chunk of process.stdin) raw+=chunk;
try {
 const req=JSON.parse(raw||'{}');
 if(req.operation==='catalog') console.log(JSON.stringify({catalog_version:CATALOG_VERSION,tags:GU_CAT,validator_version:'genui-v1.1-absolute-1',capabilities:{absoluteChecklist:true}}));
 else {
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
