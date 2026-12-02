import { CATALOG_VERSION, GENUI_BUDGETS } from './catalog.js';
import { guBuild, guHTML, guPlainText, guEval, guScope, guV, guN, guPrepareSyntax, guPrepareRender, guPreparePlain, guCountWork, guDependencyValues, esc, parseDataListProp, extractChartData } from './renderer.js';
import { projectBlockPlainText } from './plain-projector.js';
import { actionKind } from '../../features/gu_actions/actions.js';
import { canonicalCommercePayload, hasCommercePaymentTags, hmacSha256Hex, renderCommercePaymentBlock } from './templates/commerce-payment.js';
import { extractLifeAppleCloudBlocksFromMarkup, hasLifeAppleCloudTags, LIFE_APPLE_CLOUD_TAGS, renderLifeAppleCloudBlock } from './templates/life-apple-cloud.js';

export const SIGNED_LIFE_TAGS = Object.freeze(['TransactionApproval', 'PaymentHandoff', 'Cancellation', 'RefundStatus']);
const signedLifeCardHTML = new RegExp(`data-lac-tag="(?:${SIGNED_LIFE_TAGS.join('|')})"`);
const isLifeTag = tag => Object.hasOwn(LIFE_APPLE_CLOUD_TAGS, tag);

export function isLifeAppleCloudBlock(block) {
 return Boolean(block && (block.kind === 'life_apple_cloud' || block.life_apple_cloud_block ||
  isLifeTag(block.type || block.tag) || hasLifeAppleCloudTags(block.raw_markup) ||
  (Array.isArray(block.blocks) && block.blocks.some(isLifeAppleCloudBlock))));
}

function lifeSignatureErrors(block, options) {
 if (typeof block.raw_markup === 'string' && !block.type && !block.tag && !Array.isArray(block.blocks)) {
  return extractLifeAppleCloudBlocksFromMarkup(block.raw_markup).blocks.flatMap(node => lifeSignatureErrors(node, options));
 }
 if (Array.isArray(block.blocks)) return block.blocks.flatMap(node => node ? lifeSignatureErrors(node, options) : []);
 const tag = block.type || block.tag;
 if (!SIGNED_LIFE_TAGS.includes(tag)) return [];
 const { host_signature: signature, signature_alg: algorithm } = block;
 if (typeof signature !== 'string' || !/^[0-9a-f]{64}$/.test(signature) || (algorithm && algorithm !== 'hmac-sha256')) {
  return [`life_signature_required:${tag}`];
 }
 try {
  if (typeof options.verifySignature === 'function') {
   if (options.verifySignature(block) === true) return [];
  } else if (typeof options.secretKey === 'string' && options.secretKey) {
   const expected = hmacSha256Hex(options.secretKey, canonicalCommercePayload(block));
   let diff = 0;
   for (let i = 0; i < expected.length; i++) diff |= expected.charCodeAt(i) ^ signature.charCodeAt(i);
   if (diff === 0) return [];
  } else {
   return [`life_signature_verifier_missing_fail_closed:${tag}`];
  }
 } catch {
  // A verifier error leaves the card untrusted.
 }
 return [`life_signature_invalid:${tag}`];
}

function rejectedLifeCard(diagnostics) {
 return {
  valid: false,
  actions_enabled: false,
  diagnostics,
  blocks: [],
  html: '<div class="gu-err gu-lac-rejected" role="alert" data-lac-valid="false">组件未通过宿主签名核验</div>',
  plain_text: '组件未通过宿主签名核验',
 };
}

const CONTROL_TAGS = new Set(['Slider', 'Choice', 'Checklist', 'TextInput', 'NumberInput', 'Tabs', 'Fold']);
const RAW_DATA_ATTRS = Object.freeze({
 ToolCard: new Set(['data']),
 DataList: new Set(['items']),
 Chart: new Set(['data', 'points', 'series']),
});

// UTF-16 offsets match JavaScript strings, including split surrogate pairs.
export function createIncrementalParser(){
 let content='',cursor=0,lineScan=0,fence=null,ordinal=0,last=0;
 let blocks=[],segments=[];
 const marker=line=>line.match(/^ {0,3}(`{3,}|~{3,})([^\n]*)$/);
 function line(value,start,end,commit){
  const mark=marker(value);
  if(!fence){
   if(mark){
    const next={char:mark[1][0],size:mark[1].length,ui:mark[2].trim()==='mimi-ui',offset:start,start:end};
    if(commit){fence=next;if(next.ui&&start>last)segments.push({kind:'text',start:last,end:start});}
    return next;
   }
  }else if(mark&&mark[1][0]===fence.char&&mark[1].length>=fence.size&&!mark[2].trim()){
   if(commit){
    if(fence.ui){const block_id=`ui_${ordinal++}`;blocks.push({block_id,raw_markup:content.slice(fence.start,start),closed:true,start:fence.offset,end});segments.push({kind:'ui',start:fence.offset,end,block_id});last=end;}
    fence=null;
   }
   return false;
  }
  return fence;
 }
 function append(delta){
  content+=delta;
  let newline;
  while((newline=content.indexOf('\n',lineScan))>=0){line(content.slice(cursor,newline),cursor,newline+1,true);cursor=newline+1;lineScan=cursor;}lineScan=content.length;
  const out=[...blocks],ordered=[...segments];let active=fence,tailStart=last;
  if(cursor<content.length){
   const preview=line(content.slice(cursor),cursor,content.length,false);
   if(!active&&preview){active=preview;if(active.ui&&active.offset>last)ordered.push({kind:'text',start:last,end:active.offset});}
   else if(active&&preview===false){
    if(active.ui){const block_id=`ui_${ordinal}`;out.push({block_id,raw_markup:content.slice(active.start,cursor),closed:true,start:active.offset,end:content.length});ordered.push({kind:'ui',start:active.offset,end:content.length,block_id});tailStart=content.length;}
    active=null;
   }
  }
  if(active?.ui){const block_id=`ui_${ordinal}`;out.push({block_id,raw_markup:content.slice(active.start),closed:false,start:active.offset,end:content.length});ordered.push({kind:'ui',start:active.offset,end:content.length,block_id});tailStart=content.length;}
  if(tailStart<content.length&&!active?.ui)ordered.push({kind:'text',start:tailStart,end:content.length});
  return {text:ordered.filter(s=>s.kind==='text').map(s=>content.slice(s.start,s.end)).join(''),blocks:out,segments:ordered,diagnostics:[]};
 }
 return {append,full(value){content='';cursor=0;lineScan=0;fence=null;ordinal=0;last=0;blocks=[];segments=[];return append(value);}};
}
export function extractBlocks(content){return createIncrementalParser().full(content);}

const inspectionCache=new WeakMap(),controlTreeCache=new WeakMap(),openControlCache=new WeakMap(),openInspection=new WeakMap();
export function compileBlock(block,parsed,options){const work=compileBlockWork(block,parsed,options);let step;do{step=work.next();}while(!step.done);return step.value;}
export function* compileBlockWork(block, parsed, options = {}) {
  const isLife = isLifeAppleCloudBlock(block);
  if (!isLife && block && (block.kind === 'commerce_payment' || block.commerce_block || block.type && ['ProductCard','CheckoutSummary','UserTakeoverGate','PaymentReceipt','PriceChangeAlert','PaymentUnknownReconcile'].includes(block.type) || Array.isArray(block.blocks) || hasCommercePaymentTags(block.raw_markup))) {
    const state = structuredClone(block.state || { __cl: {} });
    state.__cl ||= {};
    const {
      leaves: _l, resolveRef: _r, catalog: _c, emit: _e,
      verifySignature: _vs, secretKey: _sk, secret_key: _sk2,
      hostOrders: _ho, host_orders: _ho2, ...cleanBlock
    } = block;
    const isStructured = Boolean(block.commerce_block || block.type || Array.isArray(block.blocks)) && typeof block.raw_markup !== 'string';
    const rawTarget = block.commerce_block && typeof block.commerce_block === 'object'
      ? (() => {
          const {
            secretKey: _ts, secret_key: _ts2, verifySignature: _tv,
            resolveRef: _tr, hostOrders: _th, host_orders: _th2, ...rest
          } = block.commerce_block;
          return rest;
        })()
      : cleanBlock;
    const rendered = renderCommercePaymentBlock(rawTarget, {
      secretKey: options?.secretKey,
      verifySignature: options?.verifySignature,
      resolveRef: options?.resolveRef,
      hostOrders: options?.hostOrders,
      trustedHandoff: Boolean(options?.trustedHandoff),
    });
    const diagnostics = [...(rendered.diagnostics || [])];
    if (!isStructured) {
      if (cleanBlock.closed === false) diagnostics.push('mimi-ui 围栏尚未闭合');
      if (cleanBlock.catalog_version !== CATALOG_VERSION) diagnostics.push('目录版本不匹配');
    }
    const valid = diagnostics.length === 0 && rendered.valid;
    const identityReady = cleanBlock.native_identity === undefined || (cleanBlock.native_identity === 'verified' && cleanBlock.message_id != null);
    const statusVal = cleanBlock.status || (isStructured ? 'complete' : 'incomplete');
    const enabled = valid && rendered.actions_enabled && statusVal === 'complete' && identityReady && cleanBlock.core_confirmed !== false;
    return {
      ...cleanBlock,
      state,
      valid,
      render_ready: rendered.blocks.length > 0,
      local_interactive: false,
      action_ready: enabled,
      controls: {},
      actions_enabled: enabled,
      diagnostics,
      html: rendered.html,
      plain_text: rendered.plain_text,
      actions: {},
      commerce_blocks: rendered.blocks,
    };
  }
  if (isLife) {
    const state = structuredClone(block.state || { __cl: {} });
    state.__cl ||= {};
    const {
      leaves: _l, resolveRef: _r, catalog: _c, emit: _e,
      verifySignature: _vs, secretKey: _sk, secret_key: _sk2, ...cleanBlock
    } = block;
    const isStructured = Boolean(block.life_apple_cloud_block || block.type || block.tag || Array.isArray(block.blocks)) && typeof block.raw_markup !== 'string';
    const rawTarget = block.life_apple_cloud_block && typeof block.life_apple_cloud_block === 'object'
      ? block.life_apple_cloud_block
      : cleanBlock;
    const signatureErrors = lifeSignatureErrors(rawTarget, options);
    const rendered = signatureErrors.length
      ? rejectedLifeCard([...new Set(signatureErrors)])
      : renderLifeAppleCloudBlock(rawTarget, { resolveRef: options?.resolveRef, lang: options?.lang });
    const diagnostics = [...(rendered.diagnostics || [])];
    if (!isStructured) {
      if (cleanBlock.closed === false) diagnostics.push('mimi-ui 围栏尚未闭合');
      if (cleanBlock.catalog_version !== CATALOG_VERSION) diagnostics.push('目录版本不匹配');
    }
    const valid = diagnostics.length === 0 && rendered.valid;
    const identityReady = cleanBlock.native_identity === undefined || (cleanBlock.native_identity === 'verified' && cleanBlock.message_id != null);
    const statusVal = cleanBlock.status || (isStructured ? 'complete' : 'incomplete');
    const enabled = valid && rendered.actions_enabled && statusVal === 'complete' && identityReady && cleanBlock.core_confirmed !== false;
    return {
      ...cleanBlock,
      state,
      valid,
      render_ready: rendered.blocks.length > 0,
      local_interactive: false,
      action_ready: enabled,
      controls: {},
      actions_enabled: enabled,
      diagnostics,
      html: enabled ? rendered.html : rendered.html.replaceAll('<button type="button" class="gu-lac-btn', '<button type="button" disabled class="gu-lac-btn'),
      plain_text: rendered.plain_text,
      actions: {},
      life_apple_cloud_blocks: rendered.blocks,
      life_host_attested: valid && rendered.blocks.some(node => SIGNED_LIFE_TAGS.includes(node?.type || node?.tag)),
    };
  }
  const catalog = options?.catalog ?? block.catalog;
  const leaves = options?.leaves ?? block.leaves;
  const resolveRef = options?.resolveRef ?? block.resolveRef;
  const refVersion = options?.refVersion ?? block.ref_version ?? 0;
  const emit = options?.emit ?? block.emit;
  if(parsed)yield* guPrepareSyntax(parsed.root,'k',catalog);
  const state=structuredClone(block.state||{__cl:{}}); state.__cl ||= {};
  // Strip non-cloneable runtime hooks from the persisted/returned block record.
  const { leaves:_l, resolveRef:_r, catalog:_c, emit:_e, ...cleanBlock } = block;
  const m={id:JSON.stringify([cleanBlock.presentation_key||[cleanBlock.session_id,cleanBlock.message_id],cleanBlock.block_id]), ...cleanBlock,
    text:'', ui:{src:cleanBlock.raw_markup,S:state,done:false,parsed,leaves,resolveRef,catalog,refVersion,emit}};
  const {D,root}=guBuild(m);
  const scope=guScope(state),controls=Object.create(null),names=new Map();
  function* controlNodes(n){
    const stable=!n.open&&n.t!=='#root'&&n.t!=='#text',cached=stable&&controlTreeCache.get(n);if(cached){for(const control of cached)yield control;return;}
    guCountWork('control_nodes');const found=[];
    if(CONTROL_TAGS.has(n.t)&&n.a?.name)found.push(n);
    const prior=!stable&&openControlCache.get(n),start=prior?Math.max(0,prior.count-(prior.mutable?1:0)):0;
    const children=prior?prior.children.slice(0,start):[];
    for(let i=start;i<(n.k||[]).length;i++)children[i]=[...controlNodes(n.k[i])];
    for(const controls of children)found.push(...controls);
    if(!stable)openControlCache.set(n,{count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text',children});
    if(stable)controlTreeCache.set(n,found);for(const control of found)yield control;
  }
  function controlsOf(n){
    if(CONTROL_TAGS.has(n.t)&&n.a?.name){
      const name=n.a.name;
      const describe=n=>({type:n.t,attributes:n.a,text:n.v,raw:n.raw,children:(n.k||[]).map(describe)});
      const descriptor=JSON.stringify(describe(n));
      const {X}=guBuild(m);
      let local_interactive=!n.open&&!n.invalid, conflict=false;
      try{
        for(const [k,value] of Object.entries(n.a)){
          if(RAW_DATA_ATTRS[n.t]?.has(k))continue;
          if(value&&typeof value==='object')guEval(value.x,scope);
          else if(typeof value==='string')for(const x of value.matchAll(/\{([^{}]*)\}/g))guEval(x[1],scope);
        }
        if(n.t==='Slider')local_interactive&&=guN(n.a.step,X,1)>0&&guN(n.a.max,X,10)>=guN(n.a.min,X,0);
        if(n.t==='Choice')local_interactive&&=String(guV(n.a.options,X)).split('|').some(x=>x.trim());
        if(n.t==='Checklist')local_interactive&&=n.k.every(x=>!x.open);
        if(n.t==='TextInput')local_interactive&&=(n.a.max_length==null||guN(n.a.max_length,X,GENUI_BUDGETS.maxTextInputLength)>0);
        if(n.t==='NumberInput')local_interactive&&=(n.a.step==null||guN(n.a.step,X,1)>0)&&(n.a.min==null||n.a.max==null||guN(n.a.max,X,0)>=guN(n.a.min,X,0));
        if(n.t==='Tabs')local_interactive&&=n.k.some(x=>x.t==='Tab'||x.t==='TabPanel');
      }catch{local_interactive=false;}
      if(names.has(name)){conflict=true;controls[name].conflict=true;controls[name].local_interactive=false;D.push(`重复控件 ${name}`);}
      names.set(name,n);
      controls[name]={type:n.t,closed:!n.open,descriptor,conflict,local_interactive:local_interactive&&!conflict};
    }

  }
  for(const node of controlNodes(root)){yield;controlsOf(node);}
  m.ui.controls=cleanBlock.local_preview?controls:{};
  function* inspect(n) {
    const stable=!n.open&&n.t!=='#root'&&n.t!=='#text',signature=JSON.stringify(guDependencyValues(n,scope)),cached=stable&&inspectionCache.get(n);
    if(cached?.signature===signature){D.push(...cached.diagnostics);return cached.metrics;}
    guCountWork('inspect_nodes');yield;const start=D.length;
    if(n.open) D.push('元素尚未闭合');
    const expressions=[];
    const checkBraces=v=>{if(typeof v==='string'&&/[{}]/.test(v.replace(/\{[^{}]*\}/g,'')))D.push('表达式尚未写完')};
    if(n.t==='#text')checkBraces(n.v);
    for(const [key,v] of Object.entries(n.a||{})) {
      if(RAW_DATA_ATTRS[n.t]?.has(key))continue;
      if(!(n.t==='If'&&key==='test'))checkBraces(v);
      if(v && typeof v==='object') expressions.push(v.x);
      else if(n.t==='If'&&key==='test') expressions.push(v);
      else if(typeof v==='string') for(const x of v.matchAll(/\{([^{}]*)\}/g)) expressions.push(x[1]);
    }
    if(n.t==='#text') for(const x of n.v.matchAll(/\{([^{}]*)\}/g)) expressions.push(x[1]);
    for(const x of expressions) {
      if(String(x).length>GENUI_BUDGETS.maxExprLength) { D.push(`表达式过长 {${String(x).slice(0,24)}…}`); continue; }
      try { guEval(x,scope); } catch { D.push(`算不出 {${x}}`); }
    }
    if(n.t==='Tabs'){
      const tabCount=(n.k||[]).filter(x=>x.t==='Tab'||x.t==='TabPanel').length;
      if(tabCount>GENUI_BUDGETS.maxTabs) D.push(`标签页数量超出上限 (${tabCount}>${GENUI_BUDGETS.maxTabs})`);
    }
    if(n.t==='DataList'){
      const rawItems=typeof n.a?.items==='string'?n.a.items:'';
      const parsedItems=parseDataListProp(rawItems);
      const itemCount=parsedItems.count+(n.k||[]).filter(x=>x.t==='DataItem'||x.t==='Item').length;
      if(itemCount>GENUI_BUDGETS.maxDataListItems) D.push(`数据列表项数量超出上限 (${itemCount}>${GENUI_BUDGETS.maxDataListItems})`);
    }
    if(n.t==='Chart'){
      const {X}=guBuild(m);
      const {points}=extractChartData(n,X);
      if(points.length>GENUI_BUDGETS.maxChartPoints) D.push(`图表数据点数量超出上限 (${points.length}>${GENUI_BUDGETS.maxChartPoints})`);
    }
    const prior=!stable&&openInspection.get(n),stateKey=JSON.stringify(scope);
    const first=prior?.stateKey===stateKey?Math.max(0,prior.count-(prior.mutable?1:0)):0;
    const childDiagnostics=prior?.stateKey===stateKey?prior.children.slice(0,first):[];
    const childMetrics=prior?.stateKey===stateKey?prior.childMetrics.slice(0,first):[];
    for(let i=first;i<(n.k||[]).length;i++){const at=D.length;childMetrics[i]=yield* inspect(n.k[i]);childDiagnostics[i]=D.splice(at);}
    for(const diagnostics of childDiagnostics)D.push(...diagnostics);
    const ownNode=n.t==='#root'?0:1;
    let nodes=ownNode,maxChildDepth=0,exprCount=expressions.length;
    for(const cm of childMetrics){if(!cm)continue;nodes+=cm.nodes;if(cm.depth>maxChildDepth)maxChildDepth=cm.depth;exprCount+=cm.expressions;}
    const metrics={nodes,depth:ownNode+maxChildDepth,expressions:exprCount};
    if(!stable)openInspection.set(n,{stateKey,count:n.k?.length||0,mutable:n.k?.at(-1)?.open||n.k?.at(-1)?.t==='#text',children:childDiagnostics,childMetrics});
    if(stable)inspectionCache.set(n,{signature,diagnostics:D.slice(start),metrics});
    return metrics;
  }
  const metrics=yield* inspect(root);
  if(metrics){
    if(metrics.nodes>GENUI_BUDGETS.maxNodes) D.push(`组件节点数量超出上限 (${metrics.nodes}>${GENUI_BUDGETS.maxNodes})`);
    if(metrics.depth>GENUI_BUDGETS.maxDepth) D.push(`组件嵌套层级超出上限 (${metrics.depth}>${GENUI_BUDGETS.maxDepth})`);
    if(metrics.expressions>GENUI_BUDGETS.maxExpressions) D.push(`表达式数量超出上限 (${metrics.expressions}>${GENUI_BUDGETS.maxExpressions})`);
  }
  // Generate first in inert mode to collect all native expression/render diagnostics.
  yield* guPrepareRender(root,guBuild(m).X);
  const previewHTML=guHTML(m);
  // U14 owns action semantics; check the actual evaluated declarations before enabling UI.
  for(const [key,action] of Object.entries(m.ui.acts)) {
    try { actionKind(action); } catch(error) { D.push(`动作 ${key}：${error.message}`); }
  }
  const diagnostics=[...new Set([...D,...m.ui.diag])];
  if(!root.k.length) diagnostics.push('没有可渲染的目录内容');
  if(!cleanBlock.closed) diagnostics.push('mimi-ui 围栏尚未闭合');
  if(cleanBlock.catalog_version!==CATALOG_VERSION) diagnostics.push('目录版本不匹配');
  // Generic ToolCard can render Life cards from JSON or evaluated props. Signed
  // cards must enter through the attested Life block path above.
  if(signedLifeCardHTML.test(previewHTML)) {
    return {...cleanBlock,state,...rejectedLifeCard(['life_signature_required:ToolCard']),render_ready:false,local_interactive:false,action_ready:false,controls:{},actions:{}};
  }
  const valid=diagnostics.length===0;
  // compileBlock also serves U26's pure syntax exporter (no identity metadata).
  // Runtime stores always supply native_identity, including explicit pending.
  const identityReady=cleanBlock.native_identity===undefined || (cleanBlock.native_identity==='verified' && cleanBlock.message_id!=null);
  const enabled=valid && cleanBlock.status==='complete' && identityReady && cleanBlock.core_confirmed!==false;
  m.ui.done=enabled;
  for(const control of Object.values(controls)) {
    control.local_interactive=Boolean(control.local_interactive&&(enabled||cleanBlock.local_preview)&&!['failed','cancelled','interrupted'].includes(cleanBlock.status));
  }
  yield* guPrepareRender(root,guBuild(m).X);
  const html=guHTML(m);
  yield* guPreparePlain(root,guBuild(m).X);
  const labels={failed:'本轮生成失败，动作未启用',cancelled:'本轮已取消，动作未启用',interrupted:'消息流已中断，动作未启用',incomplete:'标记未完成，动作未启用'};
  const label=labels[cleanBlock.status]||(!identityReady?'原生消息身份待核验，动作未启用':'');
  const status=label?`<div class="gu-err" role="status">${label}</div>`:'';
  const fallback=diagnostics.length && (cleanBlock.closed||diagnostics.some(d=>!d.includes('尚未')&&!d.includes('没有可渲染')))? `<div class="gu-err" role="status">纯文本降级：${esc(diagnostics.join('；'))}</div><pre class="gu-text">${esc(cleanBlock.raw_markup)}</pre>` : '';
  const plain_text=diagnostics.length
    ? cleanBlock.raw_markup
    : projectBlockPlainText(
        {...cleanBlock,state,valid,actions_enabled:enabled,actions:enabled?m.ui.acts:{},plain_text:guPlainText(m)},
        {resolveRef,includeActions:false,state,identity:cleanBlock},
      );
  return {...cleanBlock,state,valid,render_ready:root.k.length>0,local_interactive:Object.values(controls).some(c=>c.local_interactive),action_ready:enabled,controls,actions_enabled:enabled,diagnostics,
    html:status+html+fallback, plain_text,
    actions:enabled?m.ui.acts:{}};
}
