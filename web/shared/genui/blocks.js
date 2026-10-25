import { CATALOG_VERSION } from './catalog.js';
import { guBuild, guHTML, guPlainText, guEval, guScope, esc } from './renderer.js';
import { actionKind } from '../../features/gu_actions/actions.js';

// The fence is this application's envelope, not a Hermes event type.
export function extractBlocks(content) {
  const blocks=[], text=[]; let fence=null, start=0, last=0, ordinal=0;
  const lines=content.matchAll(/(?:^|(?<=\n))([^\n]*)(?:\n|$)/g);
  for (const match of lines) {
    const line=match[1], marker=line.match(/^ {0,3}(`{3,}|~{3,})([^\n]*)$/);
    if (!fence) {
      if (!marker) continue;
      fence={char:marker[1][0],size:marker[1].length,ui:marker[2].trim()==='mimi-ui',offset:match.index};
      start=match.index+match[0].length;
      if(fence.ui) { text.push(content.slice(last,match.index)); last=start; }
    } else if(marker && marker[1][0]===fence.char && marker[1].length>=fence.size && !marker[2].trim()) {
      if(fence.ui) { blocks.push({block_id:`ui_${ordinal++}`,raw_markup:content.slice(start,match.index),closed:true}); last=match.index+match[0].length; }
      fence=null;
    }
  }
  if(fence?.ui) { blocks.push({block_id:`ui_${ordinal}`,raw_markup:content.slice(start),closed:false}); last=content.length; }
  text.push(content.slice(last));
  return {text:text.join(''),blocks};
}

export function compileBlock(block) {
  const state=structuredClone(block.state||{__cl:{}}); state.__cl ||= {};
  const m={id:JSON.stringify([block.presentation_key||[block.session_id,block.message_id],block.block_id]), ...block,
    text:'', ui:{src:block.raw_markup,S:state,done:false}};
  const {D,root}=guBuild(m);
  const scope=guScope(state);
  function inspect(n) {
    if(n.open) D.push('元素尚未闭合');
    const expressions=[];
    const checkBraces=v=>{if(typeof v==='string'&&/[{}]/.test(v.replace(/\{[^{}]*\}/g,'')))D.push('表达式尚未写完')};
    if(n.t==='#text')checkBraces(n.v);
    for(const [key,v] of Object.entries(n.a||{})) {
      if(!(n.t==='If'&&key==='test'))checkBraces(v);
      if(v && typeof v==='object') expressions.push(v.x);
      else if(n.t==='If'&&key==='test') expressions.push(v);
      else if(typeof v==='string') for(const x of v.matchAll(/\{([^{}]*)\}/g)) expressions.push(x[1]);
    }
    if(n.t==='#text') for(const x of n.v.matchAll(/\{([^{}]*)\}/g)) expressions.push(x[1]);
    for(const x of expressions) try { guEval(x,scope); } catch { D.push(`算不出 {${x}}`); }
    (n.k||[]).forEach(inspect);
  }
  inspect(root);
  // Generate first in inert mode to collect all native expression/render diagnostics.
  guHTML(m);
  // U14 owns action semantics; check the actual evaluated declarations before enabling UI.
  for(const [key,action] of Object.entries(m.ui.acts)) {
    try { actionKind(action); } catch(error) { D.push(`动作 ${key}：${error.message}`); }
  }
  const diagnostics=[...new Set([...D,...m.ui.diag])];
  if(!root.k.length) diagnostics.push('没有可渲染的目录内容');
  if(!block.closed) diagnostics.push('mimi-ui 围栏尚未闭合');
  if(block.catalog_version!==CATALOG_VERSION) diagnostics.push('目录版本不匹配');
  const valid=diagnostics.length===0;
  // compileBlock also serves U26's pure syntax exporter (no identity metadata).
  // Runtime stores always supply native_identity, including explicit pending.
  const identityReady=block.native_identity===undefined || (block.native_identity==='verified' && block.message_id!=null);
  const enabled=valid && block.status==='complete' && identityReady;
  m.ui.done=enabled;
  const html=guHTML(m);
  const labels={failed:'本轮生成失败，动作未启用',cancelled:'本轮已取消，动作未启用',interrupted:'消息流已中断，动作未启用',incomplete:'标记未完成，动作未启用'};
  const label=labels[block.status]||(!identityReady?'原生消息身份待核验，动作未启用':'');
  const status=label?`<div class="gu-err" role="status">${label}</div>`:'';
  const fallback=diagnostics.length ? `<div class="gu-err" role="status">纯文本降级：${esc(diagnostics.join('；'))}</div><pre class="gu-text">${esc(block.raw_markup)}</pre>` : '';
  return {...block,state,valid,actions_enabled:enabled,diagnostics,
    html:status+html+fallback, plain_text:diagnostics.length?block.raw_markup:guPlainText(m),
    actions:enabled?m.ui.acts:{}};
}
