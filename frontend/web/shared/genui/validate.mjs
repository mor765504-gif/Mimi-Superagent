// Canonical native parser/evaluator used by the backend, not a second handwritten catalog.
import { createBlockStore } from '../genui-state.js';
import { GU_CAT, CATALOG_VERSION, V17M_EXTENSION_VERSION, V17M_EXTENSION_TAGS, V18_COMMERCE_EXTENSION_VERSION, V18_COMMERCE_TAGS, V18_LIFE_APPLE_CLOUD_EXTENSION_VERSION, V18_LIFE_APPLE_CLOUD_TAGS, GENUI_BUDGETS } from './catalog.js';
import { compileBlock } from './blocks.js';
import { validateCommercePaymentBlock, hasCommercePaymentTags } from './templates/commerce-payment.js';
import { hasLifeAppleCloudTags } from './templates/life-apple-cloud.js';

let raw=''; for await(const chunk of process.stdin) raw+=chunk;
try {
 const req=JSON.parse(raw||'{}');
 if(req.operation==='catalog') {
  console.log(JSON.stringify({
   catalog_version:CATALOG_VERSION,
   tags:GU_CAT,
   extension_version:V17M_EXTENSION_VERSION,
   extension_tags:V17M_EXTENSION_TAGS,
   commerce_extension_version:V18_COMMERCE_EXTENSION_VERSION,
   commerce_tags:V18_COMMERCE_TAGS,
   life_apple_cloud_extension_version:V18_LIFE_APPLE_CLOUD_EXTENSION_VERSION,
   life_apple_cloud_tags:V18_LIFE_APPLE_CLOUD_TAGS,
   budgets:GENUI_BUDGETS,
   validator_version:'genui-v1.1-absolute-1',
   capabilities:{absoluteChecklist:true,boundedV17m:true,commercePayment:true,lifeAppleCloud:true},
  }));
 } else if(req.operation==='validate_commerce') {
  const res=validateCommercePaymentBlock(req.commerce_block||req.block||{}, {
   secretKey:req.secret_key||req.secretKey,
   hostOrders:req.host_orders||req.hostOrders,
   allowStaticSchemaOnly: Boolean(req.allow_static_schema_only ?? req.allowStaticSchemaOnly),
  });
  console.log(JSON.stringify({
   valid:res.valid,
   diagnostics:res.diagnostics,
   budgets:GENUI_BUDGETS,
   block:res.redacted,
  }));
 } else if(req.operation==='validate') {
  const b=req.block||{};
  if(req.commerce_block || b.kind==='commerce_payment' || b.commerce_block || hasCommercePaymentTags(String(b.raw_markup??''))) {
   const target=req.commerce_block||b.commerce_block||{
    raw_markup:String(b.raw_markup??''),
    closed:b.closed!==false,
    catalog_version:b.catalog_version||CATALOG_VERSION,
    status:b.status||'complete',
    session_id:b.session_id||'validate',
    message_id:b.message_id||'validate',
    block_id:b.block_id||'ui_0',
    state_revision:b.state_revision??0,
    native_identity:b.native_identity,
    kind:'commerce_payment',
   };
   const compiled=compileBlock(target, undefined, {
    secretKey:req.secret_key||b.secret_key,
    hostOrders:req.host_orders||b.host_orders,
   });
   console.log(JSON.stringify({
    valid:compiled.valid,
    diagnostics:compiled.diagnostics,
    budgets:GENUI_BUDGETS,
    block:compiled,
   }));
  } else if(req.life_apple_cloud_block || b.kind==='life_apple_cloud' || b.life_apple_cloud_block || (b.type && Object.prototype.hasOwnProperty.call(V18_LIFE_APPLE_CLOUD_TAGS, b.type)) || hasLifeAppleCloudTags(String(b.raw_markup??''))) {
   const target=req.life_apple_cloud_block||b.life_apple_cloud_block||(b.type ? b : {
    raw_markup:String(b.raw_markup??''),
    closed:b.closed!==false,
    catalog_version:b.catalog_version||CATALOG_VERSION,
    status:b.status||'complete',
    session_id:b.session_id||'validate',
    message_id:b.message_id||'validate',
    block_id:b.block_id||'ui_0',
    state_revision:b.state_revision??0,
    native_identity:b.native_identity,
    kind:'life_apple_cloud',
   });
   const compiled=compileBlock(target);
   console.log(JSON.stringify({
    valid:compiled.valid,
    diagnostics:compiled.diagnostics,
    budgets:GENUI_BUDGETS,
    block:compiled,
   }));
  } else {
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
  }
 } else {
  const store=createBlockStore({
   ...(typeof req.secret_key==='string'&&req.secret_key?{secretKey:req.secret_key}:{}),
   ...(req.host_orders&&typeof req.host_orders==='object'?{hostOrders:req.host_orders}:{}),
   ...(req.trusted_handoff===true?{trustedHandoff:true}:{}),
  });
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
