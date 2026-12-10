import {conversationTarget} from './conversations.js';
import {ChatSender} from '../../shared/chat/send.js';
import { createChatQueue } from '../../shared/chat/queue.js';
import {CHAT_BASE, chatError, terminalStatuses} from '../../shared/chat/session.js';
import {stripSecrets} from '../../shared/chat/mimi-ui-events.js';
import {createFeedbackTurnQueue} from '../../shared/chat/feedback-context.js';
import {
  buildTurnContext,
  chipIdFor,
  classifyTurnContextError,
  createComposerChip,
  extractObjectsFromFollowup,
  isTurnContextError,
  normalizeTurnMode,
  resolveControlPort,
  snapshotTurnContext,
} from '../../shared/chat/turn-context.js';
import {createDrafts} from './drafts.js';
import {COMPOSER_CONTROL_CSS, createComposerControl} from './composer-control.js';
import {createMaterialPresentation} from './material-presentation.js';
import {createActivityPanel, setActivityRenderer, getActivityPanel, FALLBACK_ACTIVITY_CSS} from './activity-panel.js';
import {mountPluginAppContainer, PLUGIN_APPS_STYLESHEET_PATH} from '../plugin_apps/index.js';
import {mountMultiAgentCard} from '../../shared/chat/multi-agent-card.js';
import {compileBlock} from '../../shared/genui/blocks.js';
import {markdownToHTML} from '../../shared/genui/markdown.js';
import {LIFE_TOOL_TEMPLATE_ID, mapToolResultToTemplate} from '../../shared/genui/templates/mappers.js';
import {MAP_ROUTE_TEMPLATE_ID, renderMapRouteBlock} from '../../shared/genui/templates/map-route.js';
export {setActivityRenderer, getActivityPanel};
const mounted = new WeakMap();
const mountKey = ctx => ctx?.runtimeKey ?? ctx?.root ?? ctx;
const state = ctx => (ctx ? (mounted.get(ctx) || mounted.get(mountKey(ctx))) : undefined);
export function pendingFeedbackForSession(ctx, sessionId) {
  return state(ctx)?.feedbackQueue?.pendingFor(sessionId) || [];
}
export function activeActivitiesForSession(ctx, sessionId) {
  return state(ctx)?.sender?.get(sessionId)?.activities || [];
}
export function queuedMessagesForSession(ctx, sessionId) {
  return state(ctx)?.queue?.pending(sessionId) || [];
}
export function steerCapabilityForSession(ctx, sessionId) {
  return state(ctx)?.sender?.steerCapability(sessionId) || 'unknown';
}
export function composerObjectsForSession(ctx, sessionId) {
  const s = state(ctx);
  if (!s || !sessionId) return [];
  return visibleComposerObjects(ctx, s, sessionId);
}
export function turnModeForSession(ctx, sessionId) {
  const s = state(ctx);
  return s && sessionId ? getTurnMode(s, sessionId) : 'normal';
}
export function turnErrorForSession(ctx, sessionId) {
  const s = state(ctx);
  return (s && sessionId ? s.turnErrors.get(sessionId) : null) || null;
}
export function unreadCountForSession(ctx, sessionId) {
  const s = state(ctx);
  return (s && sessionId ? s.unreadCounts.get(sessionId) : 0) || 0;
}
export function handoffsForSession(ctx, sessionId) {
  const s = state(ctx);
  return (s && sessionId ? s.handoffInbox.get(sessionId) : null) || [];
}
export function windowFlagsForSession(ctx, sessionId) {
  const s = state(ctx);
  return (s && sessionId ? s.windowFlags.get(sessionId) : null) || {muted:false,dnd:false,stop_forwarding:false};
}
export function parseMentions(text) {
  if (typeof text !== 'string' || !text) return [];
  const out = [];
  const seen = new Set();
  for (const m of text.matchAll(/(?<!\S)@([A-Za-z0-9._:/-]+)/g)) {
    if (m[1] && !seen.has(m[1])) { seen.add(m[1]); out.push(m[1]); }
  }
  return out;
}
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const english = () => globalThis.document?.documentElement?.lang?.startsWith('en');
const words = (zh, en) => english() ? en : zh;
const DIAGNOSTIC_SEAT_REASON_RE=/seat has|no trusted|trusted runtime|unassigned|missing/i;
function formatMentionReason(reason){
 const raw=String(reason ?? '').trim();
 if(!raw || DIAGNOSTIC_SEAT_REASON_RE.test(raw))return words('待配置角色','Unassigned');
 return raw;
}
function formatMentionMeta(target){
 if(target?.available){
  const model=String(target.model_id ?? '').trim();
  return model && !DIAGNOSTIC_SEAT_REASON_RE.test(model)?model:'';
 }
 return formatMentionReason(target?.reason);
}
const labelsEn = {idle:'Session connected',submitting:'Submitting',running:'Running',stopping:'Stopping',completed:'Completed',failed:'Failed',cancelled:'Cancelled',unknown:'Outcome unknown; read back',rejected:'Not dispatched'};
const statusLabel = status => (english() ? labelsEn : labels)[status] || status;
const labels = {idle:'会话已连接',submitting:'正在提交',running:'运行中',stopping:'正在停止',completed:'已完成',failed:'失败',cancelled:'已取消',unknown:'结果未知，请回读',rejected:'未派出'};
const getView = ctx => ctx.prototype.get('view');
const input = ctx => ctx.slots.input || ctx.prototype.get('input');
function activeSession(ctx){
 const s=state(ctx),binding=s.bindings.get(getView(ctx));
 if(!binding)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
 return s.sender.get(binding.session_id).session_id;
}
function activeBindingSessionId(ctx){
 const s=state(ctx);if(!s)return null;
 const b=s.bindings.get(getView(ctx));if(!b)return null;
 return s.sender.get(b.session_id).session_id;
}
function draftScopeKey(ctx, view, binding = null) {
 const s = state(ctx), b = binding || s.bindings.get(view);
 if (!b) return null;
 const sid = s.sender.get(b.session_id).session_id;
 if (b.seat_id && view !== 'mimi') {
  for (const [otherView, otherBinding] of s.bindings.entries()) {
   if (otherView !== view && otherBinding?.session_id && s.sender.get(otherBinding.session_id).session_id === sid) {
    return `${sid}::seat:${view}`;
   }
  }
 }
 return sid;
}
function clearDraftInComposer(ctx, s, session, draftSnapshot, submittedText, view) {
 if (!draftSnapshot) return;
 const dkey = draftSnapshot.draft_key || draftSnapshot.session_id;
 if (s.composerSession === dkey) {
  s.draftStore.sync(dkey, input(ctx).value);
 }
 const cleared = s.draftStore.accepted(
  dkey,
  draftSnapshot.draft_id,
  draftSnapshot.revision,
  submittedText,
 );
 const current = s.bindings.get(getView(ctx));
 if (cleared && view === getView(ctx) && current && s.sender.get(current.session_id) === session && input(ctx).value === submittedText) {
  input(ctx).value = '';
  ctx.prototype.call('grow');
 }
 s.composerControl?.sync(session);
}
function activateDraft(ctx,view){
 const s=state(ctx),b=s.bindings.get(view);if(!b)return;
 const sid=s.sender.get(b.session_id).session_id;
 const dkey=draftScopeKey(ctx,view,b);
 const row=s.draftStore.activate(dkey);input(ctx).value=row.text;s.composerSession=dkey;
 s.composerControl?.sync(s.sender.get(b.session_id));
 ctx.emit('chat:session',{view,session_id:sid});
}
function composerTarget(ctx,view){
 const s=state(ctx),b=s.bindings.get(view),selection=s.selected.get(view);
 const sid=selection?.seat_id || b?.seat_id,seat=s.targets.find(x=>x.seat_id===sid),el=input(ctx);
 if(sid){el.dataset.seatId=sid;el.placeholder=words(`发送给 ${seat?.name || sid} (${sid})`, `Message ${seat?.name || sid} (${sid})`);}
 else{delete el.dataset.seatId;el.placeholder=words('发消息','Message');}
}
function emptyComposer(ctx){
 const s=state(ctx),view=getView(ctx);if(!s || s.bindings.has(view) || view!=='mimi')return;
 const thread=ctx.slots.thread;if(!thread || thread.parentElement?.querySelector(':scope > [data-chat-toolbar]'))return;
 const toolbar=thread.ownerDocument.createElement('div');toolbar.className='stamp';toolbar.dataset.chatToolbar='';
 toolbar.innerHTML=`<span role="status">${words('请创建或选择会话','Create or select a session')}</span> <button data-act="chat:sessions">${words('会话','Sessions')}</button> <button data-act="chat:new">${words('新会话','New session')}</button>`;thread.parentElement.insertBefore(toolbar,thread);
}
// History may contain assistant tool-call rows with null content and separate
// tool result rows. Only use the actual call ID within this session.
export function displayableMessage(m) {
  const content=m.ui?.record?.text ?? m.content;
  const blocks=m.ui?.record?.blocks;
  const hasActivities=Array.isArray(m.activities) && m.activities.some(a=>a.type!=='generic' || a.status!=='completed');
  const hasInteractiveApp=m.role==='assistant' && Boolean(m.chat_app_interactive===true || extractInteractiveChatAppDescriptor(m));
  const hasCollab=m.role==='assistant' && Boolean((Array.isArray(m.collab_runs)&&m.collab_runs.length) || (Array.isArray(m.display_metadata?.mimi_collab_runs_v1)&&m.display_metadata.mimi_collab_runs_v1.length));
  return Boolean((m.role==='assistant' && m.chat_app_preview===true) || hasInteractiveApp || hasCollab || (typeof content==='string' ? content.trim() : content!=null && JSON.stringify(content)!=='[]') || (Array.isArray(blocks) && blocks.length) || (Array.isArray(m.tool_calls) && m.tool_calls.length) || hasActivities || structuredMapTemplate(m));
}
export function toolActivityParts(message,rows) {
  const calls=Array.isArray(message.tool_calls)?message.tool_calls:[];
  if(!calls.length)return [];
  const index=rows.findIndex(r=>r.presentation_key===message.presentation_key && r.session_id===message.session_id);
  const following=index<0?[]:rows.slice(index+1);
  const nextMessage=following.findIndex(r=>r.role==='assistant' || r.role==='user');
  const results=nextMessage<0?following:following.slice(0,nextMessage);
  return calls.map(call=>{const result=results.find(r=>r.role==='tool' && r.session_id===message.session_id && call.id!=null && r.tool_call_id===call.id);return {name:call.function?.name || call.name || '',args:call.function?.arguments ?? call.arguments,result:result?.content,call,record:result};});
}
function structuredMapTemplate(message) {
  if(message.role!=='assistant')return null;
  const payload=message.map_route ?? message.display_metadata?.mimi_map_route_v1;
  if(!payload||typeof payload!=='object'||Array.isArray(payload))return null;
  const mapped=mapToolResultToTemplate('',payload);
  return mapped?.template===MAP_ROUTE_TEMPLATE_ID ? mapped : null;
}

export function chatToolTemplates(message,rows) {
  if(message.role!=='assistant')return [];
  const templates=toolActivityParts(message,rows).flatMap(({name,result,call})=>{
    const mapped=mapToolResultToTemplate(name,result);
    return mapped && [MAP_ROUTE_TEMPLATE_ID,LIFE_TOOL_TEMPLATE_ID].includes(mapped.template)
      ? [{...mapped,block_id:`tool:${call.id}`}] : [];
  });
  if(!templates.some(template=>template.template===MAP_ROUTE_TEMPLATE_ID)){
    const mapped=structuredMapTemplate(message);
    if(mapped)templates.push({...mapped,block_id:'map:structured'});
  }
  return templates;
}

const toolCardHTMLByElement=new WeakMap();
function syncChatToolCards(node,message,rows) {
  let region=node.querySelector('[data-chat-tool-cards]');
  const templates=chatToolTemplates(message,rows);
  const lang=english()?'en':'zh';
  const opts={lang,session_id:message.session_id};
  const allowActions=message.native_identity==='verified' && message.message_id!=null
    && ['completed','unknown'].includes(message.status);
  const html=templates.map(mapped=>{
    if(mapped.template===MAP_ROUTE_TEMPLATE_ID){
      if(mapped.block_id==='map:structured' && node.querySelector('[data-genui-slot] .gu-map-card'))return '';
      return renderMapRouteBlock(mapped.data,opts);
    }
    const block=compileBlock({kind:'life_apple_cloud',blocks:mapped.data.blocks,core_confirmed:allowActions},undefined,{lang});
    return `<div data-lac-actions-enabled="${block.actions_enabled}" data-lac-block-id="${esc(mapped.block_id)}">${block.html}</div>`;
  }).join('');
  if(!html){region?.remove();return false;}
  if(!region){
    region=node.ownerDocument.createElement('div');
    region.dataset.chatToolCards='';
    const container=node.querySelector('.mbody')||node;
    const actions=container.querySelector(':scope > .macts');
    if(actions)container.insertBefore(region,actions);
    else container.append(region);
  }
  if(toolCardHTMLByElement.get(region)===html)return false;
  region.innerHTML=html;
  toolCardHTMLByElement.set(region,html);
  return templates.some(template=>template.template===MAP_ROUTE_TEMPLATE_ID);
}
function safeToolValue(value) {
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try { return JSON.stringify(stripSecrets(JSON.parse(trimmed))); } catch { return value; }
    }
    return value;
  }
  if (value && typeof value === 'object') return stripSecrets(value);
  return value;
}
export function extractResultCapsule(rawVal) {
  let parsed = rawVal;
  if (typeof rawVal === 'string') {
    const trimmed = rawVal.trim();
    if (!trimmed.startsWith('{')) return null;
    try { parsed = JSON.parse(trimmed); } catch { return null; }
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const safe = stripSecrets(parsed);
  const capsule = safe.result_capsule && typeof safe.result_capsule === 'object' && !Array.isArray(safe.result_capsule)
    ? safe.result_capsule
    : null;
  if (!capsule) return null;
  const status = typeof capsule.status === 'string' && capsule.status.trim()
    ? capsule.status.trim()
    : (typeof safe.status === 'string' && safe.status.trim() ? safe.status.trim() : 'UNKNOWN');
  const summary = typeof capsule.summary === 'string' && capsule.summary.trim() ? capsule.summary.trim() : '';
  const runtime = String(capsule.runtime || capsule.agent_id || safe.native_ref?.runtime || safe.agent_id || '').trim() || null;
  const executionId = String(capsule.execution_id || safe.native_ref?.execution_id || '').trim() || null;
  const artifacts = Array.isArray(capsule.artifacts)
    ? capsule.artifacts.map(a => typeof a === 'string' ? a : (a?.name || a?.path || a?.artifact_id || '')).filter(Boolean)
    : [];
  const checks = Array.isArray(capsule.checks)
    ? capsule.checks.map(c => typeof c === 'string' ? c : [c?.name || c?.command, c?.status || c?.outcome].filter(Boolean).join(': ')).filter(Boolean)
    : [];
  return { status, summary, runtime, execution_id: executionId, artifacts, checks };
}
function syncMessageTextContent(node, textEl, displayText, { isAssistant = false, isStreaming = false } = {}) {
  if (!textEl) return;
  if (!isAssistant) {
    if (node?.dataset) delete node.dataset.streaming;
    if (textEl.dataset) delete textEl.dataset.streaming;
    if (textEl.textContent !== displayText) textEl.textContent = displayText;
    return;
  }
  if (node?.dataset) node.dataset.streaming = isStreaming ? 'true' : 'false';
  if (textEl.dataset) textEl.dataset.streaming = isStreaming ? 'true' : 'false';
  const prev = textEl.__mimiRenderedState;
  if (prev && prev.text === displayText && prev.streaming === isStreaming) {
    return;
  }
  const doc = textEl.ownerDocument || node?.ownerDocument;
  if (!displayText) {
    textEl.replaceChildren?.();
    if (textEl.textContent) textEl.textContent = '';
    textEl.__mimiRenderedState = { text: '', streaming: isStreaming };
    return;
  }
  if (!doc?.createElement) {
    if (textEl.textContent !== displayText) textEl.textContent = displayText;
    textEl.__mimiRenderedState = { text: displayText, streaming: isStreaming };
    return;
  }
  const staging = doc.createElement('div');
  staging.innerHTML = markdownToHTML(displayText, { streaming: isStreaming });
  const nextChildren = [...staging.children];
  if (!nextChildren.length) {
    if (textEl.textContent !== displayText) textEl.textContent = displayText;
    textEl.__mimiRenderedState = { text: displayText, streaming: isStreaming };
    return;
  }
  const prevChildren = [...textEl.children];
  // Remove any trailing excess nodes
  for (let idx = prevChildren.length - 1; idx >= nextChildren.length; idx -= 1) {
    prevChildren[idx].remove();
  }
  for (let idx = 0; idx < nextChildren.length; idx += 1) {
    const nextNode = nextChildren[idx];
    const existing = textEl.children[idx];
    const isLastBlock = idx === nextChildren.length - 1;
    const shouldReveal = isStreaming && isLastBlock;
    if (existing && existing.tagName === nextNode.tagName && existing.innerHTML === nextNode.innerHTML) {
      existing.classList?.toggle?.('mimi-stream-reveal', shouldReveal);
      continue;
    }
    if (shouldReveal) nextNode.classList?.add?.('mimi-stream-reveal');
    if (existing) existing.replaceWith(nextNode);
    else textEl.append(nextNode);
  }
  textEl.__mimiRenderedState = { text: displayText, streaming: isStreaming };
}
function toolActivity(node,message,rows) {
  const calls=Array.isArray(message.tool_calls)?message.tool_calls:[];
  let detail=node.querySelector('[data-chat-tool-activity]');
  if(!calls.length){detail?.remove();return;}
  const parts=toolActivityParts(message,rows);
  const signature=JSON.stringify([english(),parts]);
  if(detail?.dataset.signature===signature)return;
  const opened=detail?.open || false;if(!detail){detail=node.ownerDocument.createElement('details');detail.dataset.chatToolActivity='';node.append(detail);}
  detail.dataset.signature=signature;detail.replaceChildren();detail.open=opened;
  const summary=node.ownerDocument.createElement('summary');summary.textContent=words('工具活动','Tool activity');detail.append(summary);
  for(const part of parts){
    const title=node.ownerDocument.createElement('b');title.textContent=part.name || words('工具调用','Tool call');detail.append(title);
    const capsule=extractResultCapsule(part.result);
    if(capsule){
      const box=node.ownerDocument.createElement('div');
      box.dataset.resultCapsule='';
      box.dataset.capsuleStatus=capsule.status;
      const head=node.ownerDocument.createElement('div');
      head.textContent=[words('结果胶囊','ResultCapsule'),capsule.status,capsule.runtime,capsule.execution_id].filter(Boolean).join(' · ');
      box.append(head);
      if(capsule.summary){const p=node.ownerDocument.createElement('p');p.dataset.capsuleSummary='';p.textContent=capsule.summary;box.append(p);}
      if(capsule.artifacts.length){const art=node.ownerDocument.createElement('div');art.dataset.capsuleArtifacts='';art.textContent=`${words('产物','Artifacts')}: ${capsule.artifacts.join(', ')}`;box.append(art);}
      if(capsule.checks.length){const chk=node.ownerDocument.createElement('div');chk.dataset.capsuleChecks='';chk.textContent=`${words('校验','Checks')}: ${capsule.checks.join(' · ')}`;box.append(chk);}
      detail.append(box);
    }
    for(const [label,rawVal] of [[words('输入','Input'),part.args],[words('返回','Output'),part.result]]){
      if(rawVal==null || rawVal==='')continue;
      const value=safeToolValue(rawVal);
      const pre=node.ownerDocument.createElement('pre');pre.textContent=label+': '+(typeof value==='string'?value:JSON.stringify(value));detail.append(pre);
    }
    const raw=node.ownerDocument.createElement('details'), rawTitle=node.ownerDocument.createElement('summary'), pre=node.ownerDocument.createElement('pre');
    rawTitle.textContent=words('原始工具记录','Raw tool records');pre.textContent=JSON.stringify(stripSecrets({call:part.call,...(part.record?{result:part.record}:{})}),null,2);raw.append(rawTitle,pre);detail.append(raw);
  }
}
const PASSIVE_APP_TAGS = new Set(('main section article header footer div span p h1 h2 h3 h4 strong em b i ul ol li dl dt dd table thead tbody tr th td pre code br hr').split(' '));
const escapePassive = value => value.replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));

export function passiveChatAppDocument(nodes) {
  if(!Array.isArray(nodes))throw new Error('Invalid passive app');
  let count=0, chars=0;
  const render=(item,depth)=>{
    if(!item || typeof item!=='object' || Array.isArray(item) || ++count>512 || depth>24)throw new Error('Invalid passive app');
    const keys=Object.keys(item);
    if(keys.length===1 && typeof item.text==='string'){
      chars+=item.text.length;if(chars>65536)throw new Error('Oversized passive app');
      return escapePassive(item.text);
    }
    if(keys.length!==2 || !PASSIVE_APP_TAGS.has(item.tag) || !Array.isArray(item.children))throw new Error('Invalid passive app element');
    if(item.tag==='br'||item.tag==='hr'){
      if(item.children.length)throw new Error('Invalid passive app element');
      return '<'+item.tag+'>';
    }
    return '<'+item.tag+'>'+item.children.map(child=>render(child,depth+1)).join('')+'</'+item.tag+'>';
  };
  return `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'"><meta name="referrer" content="no-referrer"><style>:root{color-scheme:light dark}body{font:14px/1.5 system-ui;margin:1rem;overflow-wrap:anywhere}table{border-collapse:collapse}td,th{border:1px solid currentColor;padding:.25rem}</style><body>`+nodes.map(item=>render(item,1)).join('')+'</body>';
}

function extractInteractiveChatAppDescriptor(message) {
  if (!message || message.role !== 'assistant') return null;
  const link = message.native_message_identity;
  if (
    link?.native_identity !== 'verified' ||
    link?.role !== 'assistant' ||
    link?.run_status !== 'completed' ||
    link.session_id !== message.session_id ||
    String(link.message_id) !== String(message.message_id) ||
    typeof link.origin_session_id !== 'string'
  ) {
    return null;
  }
  const receipts = message.display_metadata?.ui26_chat_app_receipts_v1;
  const receiptObj = Array.isArray(receipts)
    ? receipts.find(item => item && typeof item === 'object' && item.protocol === 'ext-apps/2.0')
    : null;
  const receiptTokenFromMeta = Array.isArray(receipts)
    ? (receipts.find(item => typeof item === 'string' && item.trim()) || receiptObj?.receipt || receiptObj?.token || null)
    : null;
  const explicitReceiptObj = message.chat_app_receipt && typeof message.chat_app_receipt === 'object' && message.chat_app_receipt.protocol === 'ext-apps/2.0'
    ? message.chat_app_receipt
    : null;
  const explicitReceiptToken = typeof message.chat_app_receipt === 'string' && message.chat_app_receipt.trim()
    ? message.chat_app_receipt.trim()
    : (explicitReceiptObj?.receipt || explicitReceiptObj?.token || null);
  const desc = (message.chat_app_interactive === true && message.chat_app_descriptor?.protocol === 'ext-apps/2.0')
    ? message.chat_app_descriptor
    : (message.chat_app_descriptor?.protocol === 'ext-apps/2.0'
      ? message.chat_app_descriptor
      : (receiptObj || explicitReceiptObj));
  if (!desc || desc.protocol !== 'ext-apps/2.0') return null;
  return {
    ...desc,
    receipt: explicitReceiptToken || receiptTokenFromMeta || desc.receipt || desc.token || null,
  };
}

function ensurePluginAppsStylesheetForChat(doc) {
  if (!doc?.head || !doc?.createElement || typeof doc.querySelector !== 'function') return;
  if (doc.querySelector(`link[href="${PLUGIN_APPS_STYLESHEET_PATH}"], link[data-plugin-apps-css]`)) return;
  const link = doc.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', PLUGIN_APPS_STYLESHEET_PATH);
  link.setAttribute('data-plugin-apps-css', 'true');
  doc.head.append?.(link);
}

function mountInteractiveChatApp(ctx, node, message, s, current) {
  let section = node.children
    ? [...node.children].find(c => c?.getAttribute?.('data-chat-interactive-app') === 'true' || c?.dataset?.chatInteractiveApp === 'true') || null
    : node.querySelector(':scope > [data-chat-interactive-app]');
  const desc = extractInteractiveChatAppDescriptor(message);
  if (!desc) {
    if (section) {
      const oldSel = section.getAttribute?.('data-selector') || section.dataset?.selector;
      if (oldSel && s?.interactiveChatApps?.has(oldSel)) {
        try { s.interactiveChatApps.get(oldSel)?.dispose?.('unmounted'); } catch {}
        s.interactiveChatApps.delete(oldSel);
      }
      section.remove?.();
    }
    return false;
  }
  const link = message.native_message_identity;
  const selector = JSON.stringify([link.origin_session_id, link.run_id, String(message.message_id), desc.plugin_id || '', desc.generation ?? '']);
  if ((section?.getAttribute?.('data-selector') || section?.dataset?.selector) === selector) return true;
  if (section) {
    const oldSel = section.getAttribute?.('data-selector') || section.dataset?.selector;
    if (oldSel && s?.interactiveChatApps?.has(oldSel)) {
      try { s.interactiveChatApps.get(oldSel)?.dispose?.('replaced'); } catch {}
      s.interactiveChatApps.delete(oldSel);
    }
    section.remove?.();
  }
  const doc = node.ownerDocument || ctx.root?.ownerDocument || globalThis.document;
  ensurePluginAppsStylesheetForChat(doc);
  section = doc.createElement('section');
  section.setAttribute?.('data-chat-interactive-app', 'true');
  section.setAttribute?.('data-selector', selector);
  if (section.dataset) {
    section.dataset.chatInteractiveApp = 'true';
    section.dataset.selector = selector;
  }
  const statusEl = doc.createElement('small');
  statusEl.setAttribute('role', 'status');
  statusEl.textContent = words('正在加载交互应用…', 'Loading interactive app…');
  section.append(statusEl);
  node.append(section);

  const receiptToken = desc.receipt || null;
  const mountFromData = data => {
    if (!current() || !section.isConnected || s?.disposed) return;
    statusEl.remove?.();
    const initialToolInput = data?.tool_input ?? desc.initialToolInput ?? desc.tool_input ?? {};
    const initialToolResult = data?.tool_result ?? desc.initialToolResult ?? desc.tool_result ?? null;
    const interactionReceipts = Array.isArray(data?.interaction_receipts)
      ? data.interaction_receipts
      : (Array.isArray(desc.interactionReceipts) ? desc.interactionReceipts : []);
    const pluginId = data?.plugin_id || desc.plugin_id || '';
    const generation = data?.generation ?? desc.generation ?? 1;
    const resource = data?.resource || desc.resource || {};
    const scopedCtx = {
      ...ctx,
      doc,
      initialToolInput,
      initialToolResult,
      interactionReceipts,
      mcpAppScope: {
        message_id: String(message.message_id),
        ...(receiptToken ? { chat_app_receipt: String(receiptToken) } : {}),
      },
    };
    const inst = mountPluginAppContainer(section, {
      descriptor: {
        protocol: 'ext-apps/2.0',
        name: desc.title || desc.name || desc.tool_name || pluginId || 'MCP App',
        title: desc.title || desc.name || desc.tool_name || pluginId || 'MCP App',
        resource,
      },
      scope: {
        session_id: link.session_id,
        run_id: link.run_id,
        plugin_id: pluginId,
        server_id: desc.server_id || pluginId,
        tool_name: desc.tool_name || '',
        generation,
        version: desc.version || '2.0.4',
        resource_uri: resource?.uri || desc.resource_uri || '',
        message_id: String(message.message_id),
        ...(receiptToken ? { chat_app_receipt: String(receiptToken) } : {}),
      },
      bridgeGranted: true,
      ctx: scopedCtx,
      toolInput: initialToolInput,
      toolResult: initialToolResult,
      extAppMeta: desc.ext_app_meta || null,
      createContentWindow: ctx?.createChatAppContentWindow || null,
    });
    s?.interactiveChatApps?.set(selector, inst);
  };

  if (desc.resource && typeof desc.resource === 'object' && typeof desc.resource.text === 'string' && desc.resource.text.trim()) {
    mountFromData(desc);
    return true;
  }

  void ctx.http('/api/features/plugins/chat-apps/read', {
    method: 'POST',
    body: {
      session_id: link.session_id,
      run_id: link.run_id,
      message_id: String(message.message_id),
      ...(receiptToken ? { receipt: receiptToken } : {}),
    },
  }).then(readResp => {
    mountFromData(readResp);
  }).catch(() => {
    if (current() && section.isConnected && !s?.disposed) {
      section.dataset.chatInteractiveAppStatus = 'unavailable';
      statusEl.textContent = words(
        '此交互应用当前不可用（请检查插件授权或运行状态）。',
        'This interactive app is currently unavailable (check plugin grant or runtime status).',
      );
    }
  });
  return true;
}

function mountChatAppPreview(ctx,node,message,current) {
  let section=node.querySelector(':scope > [data-chat-app-preview]');
  const link=message.native_message_identity;
  if(message.role!=='assistant'||message.chat_app_preview!==true||extractInteractiveChatAppDescriptor(message)||link?.native_identity!=='verified'||link?.role!=='assistant'||
     link?.run_status!=='completed'||link.session_id!==message.session_id||String(link.message_id)!==String(message.message_id)||
     typeof link.origin_session_id!=='string') {section?.remove();return;}
  const selector=JSON.stringify([link.origin_session_id,link.run_id,message.message_id]);
  if(section?.dataset.selector===selector)return;
  section?.remove();
  const doc=node.ownerDocument;
  section=doc.createElement('section');section.dataset.chatAppPreview='';section.dataset.selector=selector;
  const button=doc.createElement('button');button.type='button';button.className='gu-art-btn';
  button.textContent=words('打开只读预览','Open read-only preview');
  const status=doc.createElement('small');status.setAttribute('role','status');
  let frame=null;
  button.addEventListener('click',async()=>{
    if(!current()||button.disabled)return;
    if(frame){frame.remove();frame=null;button.textContent=words('打开只读预览','Open read-only preview');return;}
    button.disabled=true;status.textContent=words('正在打开预览…','Opening preview…');
    try {
      const data=await ctx.http(CHAT_BASE+'/sessions/'+encodeURIComponent(link.origin_session_id)+'/messages/'+encodeURIComponent(message.message_id)+'/app-preview',{method:'POST'});
      if(!current()||!section.isConnected)return;
      const safeDoc=passiveChatAppDocument(data?.nodes);
      frame=doc.createElement('iframe');frame.className='gu-app';frame.dataset.chatAppFrame='';
      frame.title=words('只读应用预览','Read-only app preview');
      frame.setAttribute('sandbox','');frame.setAttribute('referrerpolicy','no-referrer');
      frame.srcdoc=safeDoc;section.append(frame);
      status.textContent='';button.textContent=words('关闭只读预览','Close read-only preview');
    } catch {
      if(current()&&section.isConnected)status.textContent=words('此应用暂时不能以只读方式打开。','This app is unavailable as a read-only preview.');
    } finally {button.disabled=false;}
  });
  section.append(button,status);node.append(section);
}

function clearCollabTurnCards(s) {
  for (const entry of s?.collabCards?.values?.() || []) {
    try { entry.ctrl?.destroy?.(); } catch {}
    try { entry.host?.remove?.(); } catch {}
  }
  s?.collabCards?.clear?.();
}

function syncCollabTurnCards(ctx, s, { thread, session, projected = [], nodes = [] }) {
  if (!s?.collabCards || !session) return;
  const projector = session.activityProjector;
  const sid = String(session.session_id || '');
  const visitedKeys = new Set();
  const coveredRuns = new Set();
  const doc = thread?.ownerDocument || ctx.root?.ownerDocument || globalThis.document;
  const protoAdapter = {
    set(key, val) {
      if (key === 'view') ctx.prototype?.call?.('go', val);
      else ctx.prototype?.set?.(key, val);
    },
    click(el) {
      const id = el?.getAttribute?.('data-id') || el?.dataset?.id || 'c0';
      ctx.prototype?.call?.('go', id);
    },
  };

  const upsertCard = (key, parentNode, planData, insertBeforeMacts = true) => {
    if (!parentNode || !planData || !Array.isArray(planData.tasks) || !planData.tasks.length) return;
    visitedKeys.add(key);
    const existing = s.collabCards.get(key);
    if (existing && existing.parent === parentNode && existing.host?.isConnected !== false) {
      existing.ctrl?.update?.(planData);
      return;
    }
    if (existing) {
      try { existing.ctrl?.destroy?.(); } catch {}
      try { existing.host?.remove?.(); } catch {}
      s.collabCards.delete(key);
    }
    const host = doc?.createElement?.('div');
    if (!host) return;
    host.className = 'mimi-collab-slot';
    host.setAttribute?.('data-chat-collab-card', 'true');
    if (planData.run_id) host.setAttribute?.('data-run-id', String(planData.run_id));
    if (insertBeforeMacts) {
      const macts = parentNode.querySelector?.(':scope > .macts');
      if (macts && typeof parentNode.insertBefore === 'function') parentNode.insertBefore(host, macts);
      else parentNode.append?.(host);
    } else {
      parentNode.append?.(host);
    }
    const ctrl = mountMultiAgentCard(host, {
      data: planData,
      http: ctx.http,
      proto: protoAdapter,
      assetBase: '/web/assets/wanzi',
    });
    s.collabCards.set(key, { host, parent: parentNode, ctrl });
  };

  projected.forEach((m, index) => {
    if (!m || m.role !== 'assistant') return;
    const node = nodes[index];
    if (!node) return;
    const rowRuns = Array.isArray(m.collab_runs) ? m.collab_runs
      : (Array.isArray(m.display_metadata?.mimi_collab_runs_v1) ? m.display_metadata.mimi_collab_runs_v1 : []);
    const runId = m.run_id ? String(m.run_id) : (rowRuns[0]?.run_id ? String(rowRuns[0].run_id) : '');
    if (runId && coveredRuns.has(runId)) return;
    let plan = runId ? projector?.getCollabPlan?.(runId, sid) : null;
    if (!plan && rowRuns.length) plan = rowRuns[0];
    if (!plan || !Array.isArray(plan.tasks) || !plan.tasks.length) return;
    if (runId) coveredRuns.add(runId);
    const slotKey = `msg:${sid}:${m.presentation_key || m.local_key || index}:${runId || 'row'}`;
    upsertCard(slotKey, node, plan, true);
  });

  if (thread) {
    const activeRunId = session.run_id ? String(session.run_id) : '';
    const extraPlans = [];
    if (activeRunId && !coveredRuns.has(activeRunId)) {
      const activePlan = projector?.getCollabPlan?.(activeRunId, sid);
      if (activePlan?.tasks?.length) {
        coveredRuns.add(activeRunId);
        extraPlans.push(activePlan);
      }
    }
    const sessionPlans = typeof projector?.getSessionCollabPlans === 'function'
      ? (projector.getSessionCollabPlans(sid) || [])
      : [];
    for (const sp of sessionPlans) {
      const spRun = sp?.run_id ? String(sp.run_id) : '';
      if (spRun && !coveredRuns.has(spRun) && sp?.tasks?.length) {
        coveredRuns.add(spRun);
        extraPlans.push(sp);
      }
    }
    for (const ep of extraPlans) {
      const slotKey = `run:${sid}:${ep.run_id || 'pending'}`;
      upsertCard(slotKey, thread, ep, false);
    }
  }

  for (const [key, entry] of [...s.collabCards.entries()]) {
    if (!visitedKeys.has(key)) {
      try { entry.ctrl?.destroy?.(); } catch {}
      try { entry.host?.remove?.(); } catch {}
      s.collabCards.delete(key);
    }
  }
}

function clearChatAppPreviews(ctx,s) {
  for(const session of s.sender.sessions.values())for(const message of session.messages){message.chat_app_preview=false;message.chat_app_interactive=false;delete message.chat_app_descriptor;}
  for(const section of ctx.slots.thread?.querySelectorAll?.('[data-chat-app-preview]')||[])section.remove();
  for(const inst of s.interactiveChatApps?.values()||[]){try{inst?.revoke?.('auth_stale');}catch{}}
  s.interactiveChatApps?.clear();
  for(const section of ctx.slots.thread?.querySelectorAll?.('[data-chat-interactive-app]')||[])section.remove();
  clearCollabTurnCards(s);
}

function project(ctx, session, redraw = false) {
  const s = state(ctx); if (!s || s.disposed) return;
  const threads = ctx.prototype.get('THREADS');
  for(const m of session.messages)if(m.target?.seat_id)ensureBot(ctx,{...m.target,name:s.targets.find(t=>t.seat_id===m.target.seat_id)?.name || m.target.seat_id});
  for (const [view, binding] of s.bindings) {
    if (s.sender.get(binding.session_id) !== session) continue;
    const previous = threads[view] || [];
    const candidateRows = session.messages.filter(m => ['user','assistant'].includes(m.role));
    const allProjected = candidateRows.map(m => {
      const old = previous.find(p => p.presentation_key === m.presentation_key);
      const rowActivities = m.role === 'assistant' ? session.activitiesForMessage(m, candidateRows) : undefined;
      return {...old, ...m, id:m.presentation_key || m.local_key, t:'', me:m.role === 'user', text:old?.ui?.record?.text ?? '',
        who:m.target?.seat_id || binding.seat_id || 'mimi',
        ...(rowActivities?.length ? { activities: rowActivities } : { activities: undefined })};
    });
    const projected=allProjected.filter(displayableMessage);
    threads[view] = projected;
    if (getView(ctx) !== view) continue;
    const thread = ctx.slots.thread;
    const scroll=ctx.genuiFlags?.incremental_rendering?ctx.prototype.get('threadScroll'):null;
    scroll?.select(JSON.stringify([view,session.origin_session_id]));
    scroll?.beforeChange();
    const signature = `${view}|` + projected.map(m => `${m.role}:${m.who || ''}:${m.presentation_key || m.local_key}:${Boolean((typeof m.content==='string' && m.content.trim()) || m.ui?.record)}`).join('|');
    if (redraw || thread?.dataset.chatSignature !== signature) {
      if(ctx.genuiFlags?.incremental_rendering&&typeof ctx.prototype.get('reconcileThreadMessages')==='function')ctx.prototype.call('reconcileThreadMessages',projected);
      else if(s.shellHook && !s.drawing){s.drawing=true;try{ctx.prototype.call('renderThread');}finally{s.drawing=false;}}
      else ctx.prototype.call('original:renderThread');
      if (thread) thread.dataset.chatSignature = signature;
      // The original main-chat greeting contains a fixed sample date.
      const hero = thread?.querySelector('.hero');
      if (hero) { const title=hero.querySelector('b'),sub=hero.querySelector('span'); if(title)title.textContent=words('秘秘','Mimi');if(sub)sub.textContent=''; }
    }
    // Empty workspace uses concrete weekday + time-slot greeting without clutter pills.
    const hero=thread?.querySelector('.hero');
    if(hero && !projected.length){
      const en=english();hero.classList.add('workspace-welcome');
      const now=new Date(), h=now.getHours();
      const wdZh=['周日','周一','周二','周三','周四','周五','周六'][now.getDay()];
      const wdEn=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'][now.getDay()];
      let zhTitle, enTitle, zhSub, enSub;
      if(h>=5&&h<9){ zhTitle=`${wdZh}早上好 · 今天先推进哪件事？`; enTitle=`Good morning (${wdEn}) · Ready to start?`; zhSub='可以整理晨间待办、查阅资料，或开始今天的专注任务。'; enSub='Organize morning priorities, review docs, or start a focused task.'; }
      else if(h>=9&&h<12){ zhTitle=`${wdZh}上午好 · 专注时段已就绪`; enTitle=`${wdEn} morning · Focus session ready`; zhSub='适合拆解复杂任务、撰写方案或调用 MCP 扩展工具。'; enSub='Great window for breaking down tasks, writing, or launching MCP tools.'; }
      else if(h>=12&&h<14){ zhTitle=`${wdZh}午间 · 随时记录新灵感`; enTitle=`${wdEn} midday · Capture ideas anytime`; zhSub='午休间隙有想法可以直接发一句，稍后继续推进。'; enSub='Drop a quick note or follow-up to pick up right after lunch.'; }
      else if(h>=14&&h<18){ zhTitle=`${wdZh}下午 · 稳步收口与推进`; enTitle=`${wdEn} afternoon · Steady progress`; zhSub='继续推进在手项目，或打开扩展工作区集中验证结果。'; enSub='Advance active threads or verify outputs with built-in extensions.'; }
      else if(h>=18&&h<22){ zhTitle=`${wdZh}晚上好 · 今日收尾与复盘`; enTitle=`Good evening (${wdEn}) · Daily wrap-up`; zhSub='归纳今天成果、整理明日计划，或让秘秘梳理要点。'; enSub='Summarize today’s progress, plan tomorrow, or review notes.'; }
      else { zhTitle=`${wdZh}深夜 · 秘秘仍在线守候`; enTitle=`${wdEn} late night · Mimi is here`; zhSub='夜深请注意休息；若有临时灵感或待办，发一句话就能先记下。'; enSub='Take it easy tonight — jot down a quick thought whenever needed.'; }
      hero.innerHTML=`<b>${en?enTitle:zhTitle}</b><span>${en?enSub:zhSub}</span>`;
    }
    const effectiveStatus = s.sender.isStopping(session) ? 'stopping' : session.status;
    let lastAssistantIdx = -1;
    for (let idx = projected.length - 1; idx >= 0; idx -= 1) {
      if (projected[idx]?.role === 'assistant') { lastAssistantIdx = idx; break; }
    }
    const nodes = [...(thread?.querySelectorAll('.mine,.grp .bub') || [])];
    const materialPresentations=[];
    projected.forEach((m,i) => {
      const node=nodes[i];if(!node)return;
      const isAssistant = m.role === 'assistant';
      const isStreaming = isAssistant && (
        m.status === 'streaming'
        || m.status === 'running'
        || (i === lastAssistantIdx && (effectiveStatus === 'streaming' || effectiveStatus === 'running'))
      );
      node.dataset.sessionId=session.session_id;if(m.message_id!=null)node.dataset.messageId=m.message_id;else delete node.dataset.messageId;
      node.dataset.presentationKey=m.presentation_key;node.dataset.nativeIdentity=m.native_identity;
      if(m.run_id)node.dataset.runId=m.run_id;
      // U09's quote action consumes a canonical selector; the row/menu UI key stays stable.
      node.querySelectorAll('[data-act="m-quote"]').forEach(button=>{button.dataset.id=String(m.message_id ?? m.presentation_key);});
      node.dataset.chatStatus=m.status || session.status;
      mountInteractiveChatApp(ctx,node,m,s,()=>{
        const latest=s.bindings.get(view);
        const current=session.messages.find(row=>row.presentation_key===m.presentation_key);
        return !s.disposed && getView(ctx)===view && latest && s.sender.get(latest.session_id)===session &&
          current?.message_id===m.message_id && current?.session_id===m.session_id &&
          Boolean(current?.chat_app_interactive===true || extractInteractiveChatAppDescriptor(current));
      });
      mountChatAppPreview(ctx,node,m,()=>{
        const latest=s.bindings.get(view);
        const current=session.messages.find(row=>row.presentation_key===m.presentation_key);
        return !s.disposed && getView(ctx)===view && latest && s.sender.get(latest.session_id)===session &&
          current?.chat_app_preview===true && current.message_id===m.message_id && current.session_id===m.session_id;
      });
      // U13 owns its markup, but native tool activity remains U01's responsibility.
      if(m.ui?.record){
        const recordStillStreaming = Boolean(
          isStreaming
          && m.ui.record.terminal === null
          && !m.ui.record.final_received
        );
        if (node?.dataset) node.dataset.streaming = recordStillStreaming ? 'true' : 'false';
        node.querySelector(':scope > [data-chat-text]')?.remove();
        toolActivity(node,m,session.messages);
        if(m.role==='assistant' && !(typeof m.content==='string' && m.content.trim()) && !(m.ui.record.blocks?.length))node.querySelector('.macts')?.remove();
        return;
      }
      let text=node.querySelector('[data-chat-text]');
      if(!text){text=node.ownerDocument.createElement('span');text.dataset.chatText='';node.prepend(text);}
      const native=session.messages.find(x=>x.presentation_key===m.presentation_key);
      const content=m.ui?.record?.text ?? native.content;
      const displayText=content==null?'':typeof content==='string'?content:JSON.stringify(content);
      syncMessageTextContent(node, text, displayText, { isAssistant, isStreaming });
      toolActivity(node,m,session.messages);
      if(m.role==='assistant' && !text.textContent.trim() && !m.ui?.record)node.querySelector('.macts')?.remove();
      materialPresentations.push({node,text,message:m,content,session_id:session.session_id,current:()=>{
        const binding=s.bindings.get(view),current=session.messages.find(x=>x.presentation_key===m.presentation_key);
        return !s.disposed&&getView(ctx)===view&&binding&&s.sender.get(binding.session_id)===session&&
          session.session_id===m.session_id&&current?.session_id===m.session_id&&current?.native_identity===m.native_identity&&
          current?.message_id===m.message_id&&current?.content===content&&!current?.ui?.record;
      }});
    });
    let mapsUpdated=false;
    projected.forEach((message,i)=>{
      if(nodes[i] && syncChatToolCards(nodes[i],message,session.messages))mapsUpdated=true;
    });
    if (mapsUpdated) {
      ctx.emit?.('mimi:hydrate-maps', { root: thread, session_id: session.session_id });
    }
    s.activityPanel?.syncSession({ thread, session, projected, nodes, effectiveStatus });
    syncCollabTurnCards(ctx, s, { thread, session, projected, nodes });
    let toolbar = thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]');
    if (!toolbar && thread) { toolbar=thread.ownerDocument.createElement('div');toolbar.className='stamp';toolbar.dataset.chatToolbar='';thread.parentElement.insertBefore(toolbar,thread); }
    const diagnosticsVisible = thread?.ownerDocument?.documentElement?.dataset?.diagnostics === 'true';
    if(toolbar?.dataset) {
      toolbar.dataset.status=effectiveStatus || 'idle';
      if (diagnosticsVisible) toolbar.dataset.diagnosticsVisible = 'true';
      else delete toolbar.dataset.diagnosticsVisible;
    }
    if (toolbar) toolbar.hidden = !diagnosticsVisible;
    const queuedCount = s.feedbackQueue?.pendingFor(session.session_id)?.length || 0;
    const pendingTurnsCount = s.queue?.pending(session.origin_session_id)?.length || s.queue?.pending(session.session_id)?.length || 0;
    const showRunDetail = diagnosticsVisible && effectiveStatus && effectiveStatus !== 'idle' && effectiveStatus !== 'completed';
    if(toolbar) toolbar.innerHTML=`<span role="status">${esc(statusLabel(effectiveStatus))}${session.error?' · '+esc(session.error):''}${session.target?' · '+esc(session.target.seat_id):''}${showRunDetail && session.run_id?' · '+esc(session.run_id):''}</span>${pendingTurnsCount?` <span class="queue-pending-pill" data-queue-pending>${words(`排队 ${pendingTurnsCount} 条`,`${pendingTurnsCount} queued`)}</span>`:''}${queuedCount?` <span class="feedback-queued-pill" data-feedback-queued>${words(`待随下轮附带 ${queuedCount} 条反馈`,`${queuedCount} feedback queued`)}</span>`:''}${diagnosticsVisible ? ` <button data-act="chat:recover">${words('回读','Refresh')}</button> <button data-act="chat:sessions">${words('会话','Sessions')}</button> <button data-act="chat:new">${words('新会话','New session')}</button>` : ''}`;
    const subtitle=ctx.slots.ident?.querySelector('small');if(subtitle)subtitle.textContent=diagnosticsVisible ? `${statusLabel(effectiveStatus)} · ${session.session_id}` : statusLabel(effectiveStatus);
    s.composerControl?.sync(session);
    ctx.emit('chat:projection',{view,session_id:session.session_id,messages:allProjected,status:effectiveStatus});
    for(const presentation of materialPresentations)s.presentMaterials(presentation);
    scroll?.changed();
  }
}
function ensureBot(ctx,target){
  const bots=ctx.prototype.get('BOTS');let b=bots.find(x=>x.id===target.seat_id);
  const kind=(target.seat_id==='mimi'||b?.kind==='mimi')?'mimi':(target.seat_id==='c0'||b?.kind==='cond')?'cond':'seat';
  const fields={id:target.seat_id,seat_id:target.seat_id,name:target.name || target.seat_id,kind,st:b?.st || 'rest',model:target.model_id || '',ico:b?.ico || 'research',act:b?.act || '',t:b?.t || '',face:b?.face || 'idle'};
  if(b)Object.assign(b,fields);else bots.push(fields);
}
function persistence(ctx,s){
  const storage=ctx.root.ownerDocument?.defaultView?.sessionStorage;
  const key='ui26-chat:'+JSON.stringify([ctx.auth.principal,ctx.auth.profile]);
  return {
    save(){ if(!storage)return;const rows=[...new Set(s.sender.sessions.values())].filter(x=>x.pending).map(x=>({session_id:x.origin_session_id,run_id:x.run_id,status:x.status,target:x.target}));storage.setItem(key,JSON.stringify(rows)); },
    restore(){if(!storage)return;let rows;try{rows=JSON.parse(storage.getItem(key)||'[]');}catch{return;}for(const r of rows){if(typeof r.session_id!=='string')continue;const x=s.sender.get(r.session_id);x.run_id=r.run_id;x.status='unknown';x.pending=true;x.target=r.target;}}
  };
}
async function refreshTargets(ctx){const s=state(ctx);const result=await ctx.http(`${CHAT_BASE}/targets`);s.targets=result.seats;s.version=result.version;s.targets.forEach(t=>ensureBot(ctx,t));return result;}
function selectionCurrent(s,generation){return !s.disposed && s.selectionGeneration===generation;}
function explicitSelection(ctx){const s=state(ctx);s.initialPending=false;return ++s.selectionGeneration;}
function publishView(ctx,view,generation){
 const s=state(ctx);if(!selectionCurrent(s,generation))return false;
 s.publishingSelection=generation;
 try{ctx.prototype.call('go',view);}finally{s.publishingSelection=null;}
 return selectionCurrent(s,generation);
}
async function bind(ctx,view,session_id,seat_id=null,generation=state(ctx).selectionGeneration){
 const s=state(ctx);
 const x=await s.sender.history(session_id);if(!selectionCurrent(s,generation))return null;if(x.pending){await s.sender.recover(session_id);if(!selectionCurrent(s,generation))return null;}
 if(view===getView(ctx)&&s.composerSession)s.draftStore.sync(s.composerSession,input(ctx).value);
 s.bindings.set(view,{session_id:x.session_id,seat_id});
 if(view===getView(ctx))activateDraft(ctx,view);
 void s.queue.sync(x.origin_session_id).then(()=>{if(!s.disposed)project(ctx,x);}).catch(()=>{});
 project(ctx,x,true);return x;
}
async function selectConversation(ctx,sid,generation=explicitSelection(ctx)){
 const s=state(ctx);
 let target;
 try{target=conversationTarget(sid,[...s.groups.values()],s.mappingStatus,s.sessionList);}
 catch(error){if(error.code!=='CONVERSATION_MAPPING_REQUIRED')throw error;await ctx.dispatch('groups:refresh');if(!selectionCurrent(s,generation))return null;target=conversationTarget(sid,[...s.groups.values()],s.mappingStatus,s.sessionList);}
 if(!selectionCurrent(s,generation))return null;
 const x=await bind(ctx,target.view,sid,null,generation);if(!x || !publishView(ctx,target.view,generation))return null;project(ctx,x,true);return x;
}
async function restoreSelection(ctx){
 const s=state(ctx);if(!s.initialPending)return;
 if(s.restoreFlight)return s.restoreFlight;
 const sid=s.initialSid;
 if(!sid){s.initialPending=false;emptyComposer(ctx);return;}
 const generation=++s.selectionGeneration;
 const flight=(async()=>{
  try{await selectConversation(ctx,sid,generation);if(selectionCurrent(s,generation))s.initialPending=false;}
  catch(error){if(selectionCurrent(s,generation)){ctx.ui.toast(error.message);emptyComposer(ctx);}}
 })();
 s.restoreFlight=flight;
 try{return await flight;}finally{if(s.restoreFlight===flight)s.restoreFlight=null;}
}
async function openSeat(payload,ctx){
 const s=state(ctx),generation=explicitSelection(ctx);
 const targetId=payload.seat_id || payload.id;
 s.pendingSeatOpen={seat_id:targetId,generation};
 try{
  if(s.profileMode && ['mimi','a3'].includes(targetId)){publishView(ctx,targetId,generation);return;}
  await refreshTargets(ctx);if(!selectionCurrent(s,generation))return;const t=s.targets.find(x=>x.seat_id===targetId);
  if(!t)throw chatError('SEAT_NOT_FOUND',words('岗位已不存在或未获授权','This seat is unavailable or not authorized'));
  if(!t.available)throw chatError('SEAT_UNAVAILABLE',t.reason || words('岗位尚不可派发','This seat is not available'));
  const active=s.bindings.get(getView(ctx)) || s.bindings.get('mimi');
  const sid=t.session_id || active?.session_id;if(!sid)throw chatError('SESSION_REQUIRED',words('请先创建或选择会话','Create or select a session first'));
  const x=await bind(ctx,t.seat_id,sid,t.seat_id,generation);if(!x || !selectionCurrent(s,generation))return;
  s.selected.set(t.seat_id,{seat_id:t.seat_id,expected_version:s.version});
  if(publishView(ctx,t.seat_id,generation))project(ctx,x,true);
 }finally{
  if(s.pendingSeatOpen?.generation===generation)s.pendingSeatOpen=null;
 }
}

function capturedAttachmentKeys(s, sessionId) {
  const keys = new Set();
  for (const out of s.outgoing.values()) {
    if (out.session_id === sessionId || out.origin_session_id === sessionId) {
      for (const a of out.attachments || []) if (a?.request_key) keys.add(a.request_key);
    }
  }
  for (const item of s.queue.pending(sessionId)) {
    for (const a of item.attachments || []) if (a?.request_key) keys.add(a.request_key);
  }
  return keys;
}

function uncapturedStagedItems(s, sessionId) {
  const all = s.stagedAttachments.get(sessionId) || [];
  const taken = capturedAttachmentKeys(s, sessionId);
  return all.filter(item => !['cancelled', 'bound'].includes(item.status) && (!item.request_key || !taken.has(item.request_key)));
}

function getTurnMode(s, sessionId) {
  if (!s || !sessionId) return 'normal';
  if (s.turnModes.has(sessionId)) return s.turnModes.get(sessionId);
  try {
    const persisted = s.draftStore?.getMode?.(sessionId);
    if (persisted) {
      s.turnModes.set(sessionId, persisted);
      return persisted;
    }
  } catch {}
  return 'normal';
}

function setTurnMode(s, sessionId, mode) {
  const normalized = normalizeTurnMode(mode, {strict: true});
  if (!sessionId) return normalized;
  s.turnModes.set(sessionId, normalized);
  try { s.draftStore?.setMode?.(sessionId, normalized); } catch {}
  return normalized;
}

function loadPersistedObjects(s, sessionId) {
  if (!s || !sessionId) return [];
  if (s.composerObjects.has(sessionId)) {
    return s.composerObjects.get(sessionId);
  }
  try {
    const restored = s.draftStore?.getObjects?.(sessionId) || [];
    const normalized = restored
      .map(item => createComposerChip(item, {session_id: sessionId}))
      .filter(Boolean);
    s.composerObjects.set(sessionId, normalized);
    return normalized;
  } catch {
    return [];
  }
}

function savePersistedObjects(s, sessionId, list) {
  if (!s || !sessionId) return [];
  const next = Array.isArray(list) ? list : [];
  s.composerObjects.set(sessionId, next);
  try { s.draftStore?.setObjects?.(sessionId, next); } catch {}
  return next;
}

function formatControlSummary(blockState) {
  const merged = {
    ...(blockState?.confirmed_state || {}),
    ...(blockState?.draft_state || {}),
  };
  const parts = [];
  for (const [k, v] of Object.entries(merged)) {
    if (k === '__cl') {
      if (v && typeof v === 'object') {
        for (const [ck, arr] of Object.entries(v)) {
          if (Array.isArray(arr) && arr.length) {
            const done = arr.filter(Boolean).length;
            parts.push(`${ck}=${done}/${arr.length}`);
          }
        }
      }
      continue;
    }
    if (v === undefined || v === null || v === '') continue;
    parts.push(`${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`);
  }
  return parts.length ? parts.slice(0, 3).join(', ') : `${blockState?.block_id || 'control'}`;
}

function collectStagedMaterialChips(s, sessionId, branchPath) {
  const items = uncapturedStagedItems(s, sessionId);
  const chips = [];
  for (const item of items) {
    if (item.quote || item.status !== 'registered' || !item.request_key) continue;
    const matRef = item.material_ref || {};
    const chip = createComposerChip({
      kind: 'material',
      ref_id: item.request_key,
      version: matRef.revision ?? item.version ?? null,
      checksum: matRef.sha256 ?? item.sha256 ?? null,
      title: matRef.original_name || item.original_name || item.name || item.request_key,
      source_origin: 'attachments',
    }, {session_id: sessionId, branch_path: branchPath});
    if (chip) chips.push(chip);
  }
  return chips;
}

function collectActiveControlChips(ctx, s, session) {
  if (!session) return [];
  const port = resolveControlPort(ctx, s.genuiPort);
  if (!port) return [];
  const sid = session.session_id;
  const branchPath = session.active_branch_id || 'main';
  const dismissed = s.dismissedControls.get(sid);
  const out = [];
  const seen = new Set();

  const inspectRecordBlocks = (locator, blocks, contentGeneration = null) => {
    for (const block of blocks || []) {
      const bid = block?.block_id;
      if (!bid) continue;
      let blockState = null;
      try {
        blockState = port.getBlockState(locator, bid, {session_id: sid});
      } catch {
        continue;
      }
      if (!blockState) continue;
      const hasDraft = blockState.draft_state != null;
      const hasRevision = Number.isInteger(blockState.state_revision) && blockState.state_revision > 0;
      if (!hasDraft && !hasRevision) continue;
      const refId = `${blockState.message_id}:${blockState.block_id}`;
      if (seen.has(refId)) continue;
      seen.add(refId);
      const sig = JSON.stringify([blockState.state_revision, blockState.draft_state]);
      if (dismissed?.get(refId) === sig) continue;
      const chip = createComposerChip({
        kind: 'control_state',
        ref_id: refId,
        version: String(blockState.state_revision ?? 0),
        title: formatControlSummary(blockState),
        message_id: blockState.message_id,
        block_id: blockState.block_id,
        state_revision: blockState.state_revision ?? 0,
        ...(Number.isInteger(contentGeneration) ? {content_generation: contentGeneration} : {}),
        pending: Boolean(hasDraft),
        source_origin: 'genui_control',
      }, {session_id: sid, branch_path: branchPath});
      if (chip) out.push(chip);
    }
  };

  // Walk active-branch messages from newest to oldest so refresh retains Core-confirmed state
  // while keeping other branches strictly isolated.
  const activeMessages = Array.isArray(session.messages) ? session.messages : [];
  for (let i = activeMessages.length - 1; i >= 0; i--) {
    const m = activeMessages[i];
    if (!m || m.role !== 'assistant') continue;
    const locator = m.message_id ?? m.presentation_key ?? m.stream_message_id;
    if (locator == null) continue;
    const storeSnap = port.store?.snapshot?.(sid, locator);
    const blocks = storeSnap?.blocks?.length ? storeSnap.blocks : (m.ui?.record?.blocks || []);
    const gen = Number.isInteger(storeSnap?.content_generation)
      ? storeSnap.content_generation
      : (Number.isInteger(m.ui?.record?.content_generation) ? m.ui.record.content_generation : null);
    inspectRecordBlocks(locator, blocks, gen);
  }
  return out;
}

function visibleComposerObjects(ctx, s, sessionId) {
  if (!s || !sessionId) return [];
  const session = s.sender.get(sessionId);
  const sid = session?.session_id || sessionId;
  const branchPath = session?.active_branch_id || 'main';
  const explicit = loadPersistedObjects(s, sid);
  const materials = collectStagedMaterialChips(s, sid, branchPath);
  const controls = collectActiveControlChips(ctx, s, session);

  const merged = [];
  const seenChipIds = new Set();
  const seenControlRefs = new Set();

  // Live W07 control states supersede stale persisted control chips with the same ref_id.
  for (const ctrl of controls) {
    seenControlRefs.add(ctrl.ref_id);
  }
  for (const item of explicit) {
    if (item.kind === 'control_state' && seenControlRefs.has(item.ref_id)) continue;
    if (seenChipIds.has(item.chip_id)) continue;
    seenChipIds.add(item.chip_id);
    merged.push(item);
  }
  for (const mat of materials) {
    if (seenChipIds.has(mat.chip_id)) continue;
    seenChipIds.add(mat.chip_id);
    merged.push(mat);
  }
  for (const ctrl of controls) {
    if (seenChipIds.has(ctrl.chip_id)) continue;
    seenChipIds.add(ctrl.chip_id);
    merged.push(ctrl);
  }
  return merged;
}

function attachComposerObjects(s, session, rawObjects = []) {
  const sid = session.session_id;
  const branchPath = session.active_branch_id || 'main';
  const current = [...loadPersistedObjects(s, sid)];
  const added = [];
  for (const raw of rawObjects) {
    if (!raw || typeof raw !== 'object') continue;
    if (raw.session_id && !session._isInLineage(raw.session_id)) {
      throw Object.assign(
        chatError('TURN_CONTEXT_SESSION_MISMATCH', words('对象属于其他会话，无法附带到当前会话', 'Object belongs to another session and cannot be attached here')),
        {status: 403},
      );
    }
    const chip = createComposerChip(raw, {session_id: sid, branch_path: branchPath, strict: true});
    if (!chip) continue;
    if (chip.kind === 'control_state') {
      s.dismissedControls.get(sid)?.delete(chip.ref_id);
    }
    const existingIdx = current.findIndex(x =>
      x.chip_id === chip.chip_id || (chip.kind === 'control_state' && x.kind === 'control_state' && x.ref_id === chip.ref_id),
    );
    if (existingIdx >= 0) {
      current[existingIdx] = chip;
    } else {
      current.push(chip);
    }
    added.push(chip);
  }
  savePersistedObjects(s, sid, current);
  return added;
}

function consumeSubmittedComposerObjects(s, sessionId) {
  const current = loadPersistedObjects(s, sessionId);
  const remaining = current.filter(item => item.kind === 'control_state');
  if (remaining.length !== current.length) {
    savePersistedObjects(s, sessionId, remaining);
  }
}

function stripInjectedPromptHint(inputEl, hint, {keepOne = false} = {}) {
  if (!inputEl || typeof inputEl.value !== 'string') return false;
  const trimmedHint = String(hint || '').trim();
  if (!trimmedHint) return false;
  const lines = inputEl.value.split('\n');
  let removed = false;
  let kept = 0;
  // Strip trailing injected copies (newest first) without touching earlier user text.
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].trim() === trimmedHint) {
      if (keepOne && kept === 0) {
        kept++;
        out.push(lines[i]);
      } else {
        removed = true;
      }
    } else {
      out.push(lines[i]);
    }
  }
  if (!removed) return false;
  const next = out.join('\n').replace(/^\n+|\n+$/g, '');
  if (inputEl.value !== next) {
    inputEl.value = next;
    return true;
  }
  return false;
}

function recordTurnContextFailure(ctx, s, sessionId, error) {
  const classified = classifyTurnContextError(error, ctx.root?.ownerDocument);
  if (sessionId) s.turnErrors.set(sessionId, classified);
  ctx.ui?.toast?.(classified.message);
  ctx.emit?.('chat:turn-context-error', {session_id: sessionId || null, error: classified});
  s.composerControl?.sync(sessionId ? s.sender.get(sessionId) : null);
  return classified;
}

function handleFollowupEvent(ctx, s, detail) {
  if (!detail || typeof detail !== 'object' || s.disposed) return;
  const dedupeKey = String(
    detail.request_key ||
    JSON.stringify([
      detail.session_id || '',
      detail.message_id || '',
      detail.artifact?.ref || detail.artifact?.output_ref || '',
      detail.artifact?.version || '',
      detail.selected_refs || [],
      detail.prompt_hint || '',
    ]),
  );
  const now = Date.now();
  const lastAt = s.followupDedupe.get(dedupeKey);
  if (lastAt != null && now - lastAt < 80) {
    // Second dispatch in the same click/gesture (e.g. DOM + ctx.emit): clean any duplicate prompt_hint only.
    const hint = typeof detail.prompt_hint === 'string' ? detail.prompt_hint.trim() : '';
    const el = input(ctx);
    if (hint && el) {
      const hadStructured = s.followupHadObjects.get(dedupeKey) === true;
      if (stripInjectedPromptHint(el, hint, {keepOne: !hadStructured})) {
        if (s.composerSession) s.draftStore.sync(s.composerSession, el.value);
        ctx.prototype.call('grow');
        s.composerControl?.sync();
      }
    }
    return;
  }
  s.followupDedupe.set(dedupeKey, now);

  const b = s.bindings.get(getView(ctx));
  const session = b ? s.sender.get(b.session_id) : null;
  if (!session) return;

  if (detail.session_id && !session._isInLineage(detail.session_id)) {
    const err = Object.assign(
      chatError('TURN_CONTEXT_SESSION_MISMATCH', words('不能将其他会话的对象附带到当前会话', 'Cannot attach an object from a different session')),
      {status: 403},
    );
    recordTurnContextFailure(ctx, s, session.session_id, err);
    return;
  }

  const extracted = extractObjectsFromFollowup(detail, {
    session_id: session.session_id,
    branch_path: session.active_branch_id || 'main',
  });
  const hasObjects = extracted.length > 0;
  s.followupHadObjects.set(dedupeKey, hasObjects);

  if (hasObjects) {
    try {
      attachComposerObjects(s, session, extracted);
      s.turnErrors.delete(session.session_id);
      s.composerControl?.sync(session);
    } catch (error) {
      recordTurnContextFailure(ctx, s, session.session_id, error);
      return;
    }
  }

  // Prevent raw prompt_hint duplication when legacy shell/artifact hooks also listen to mimi:evidence-followup.
  const hint = typeof detail.prompt_hint === 'string' ? detail.prompt_hint.trim() : '';
  const el = input(ctx);
  if (hint && el) {
    const clean = () => {
      if (s.disposed) return;
      if (stripInjectedPromptHint(el, hint, {keepOne: !hasObjects})) {
        if (s.composerSession) s.draftStore.sync(s.composerSession, el.value);
        ctx.prototype.call('grow');
        s.composerControl?.sync(session);
      }
    };
    clean();
    queueMicrotask(clean);
  }
}

async function prepareTurnMaterial(ctx, s, sessionId, fallbackAttachments = []) {
  if (typeof ctx.dispatch !== 'function') {
    return {token: null, attachments: fallbackAttachments || [], quotes: [], deferredPrepare: false};
  }
  let prepared = null;
  try {
    prepared = await ctx.dispatch('attachments:prepare-send', {session_id: sessionId});
  } catch (error) {
    if (error?.code === 'FEATURE_UNAVAILABLE') {
      return {token: null, attachments: fallbackAttachments || [], quotes: [], deferredPrepare: false};
    }
    const candidates = uncapturedStagedItems(s, sessionId);
    if (candidates.length && candidates.every(x => x.status === 'registered')) {
      return {
        token: null,
        attachments: candidates.filter(x => !x.quote).map(x => ({request_key: x.request_key, material_ref: x.material_ref})),
        quotes: candidates.filter(x => x.quote).map(x => ({text: x.quote, content_id: x.content_id ?? null, message_id: x.message_id ?? null})),
        deferredPrepare: true,
      };
    }
    throw error;
  }
  if (!prepared) return {token: null, attachments: fallbackAttachments || [], quotes: [], deferredPrepare: false};
  const hasMaterial = Boolean(prepared.attachments?.length || prepared.quotes?.length);
  if (!hasMaterial && prepared.token) {
    await ctx.dispatch('attachments:release-send', {token: prepared.token, rejected: true}).catch(() => {});
    return {token: null, attachments: fallbackAttachments || [], quotes: [], deferredPrepare: false};
  }
  return {...prepared, deferredPrepare: false};
}

async function maybeCommitVerifiedUserMaterial(ctx, session, outRecord) {
  if (!outRecord || outRecord.materialCommitted) return false;
  const hasMaterial = Boolean(outRecord.attachments?.length || outRecord.quotes?.length);
  if (!hasMaterial) return false;
  const user = session.messages.find(m => m.role === 'user' && m.run_id === session.run_id && m.native_identity === 'verified');
  if (!user) return false;
  let token = outRecord.materialToken;
  if (!token && outRecord.deferredPrepare && typeof ctx.dispatch === 'function') {
    try {
      const latePrepared = await ctx.dispatch('attachments:prepare-send', {session_id: outRecord.origin_session_id});
      token = latePrepared?.token || null;
      outRecord.materialToken = token;
    } catch {
      return false;
    }
  }
  if (!token) return false;
  outRecord.materialCommitted = true;
  await ctx.dispatch('attachments:commit-send', {token, message_id: user.message_id});
  return true;
}

async function executeDirectTurn(ctx, s, {
  origin_session_id,
  view,
  text,
  quote = '',
  attachments = [],
  materialToken = null,
  deferredPrepare = false,
  quotes = [],
  seat_id = null,
  expected_version,
  group_id,
  group_expected_version,
  turn_context = null,
  consumeObjects = true,
  draft = null,
}) {
  const x = s.sender.get(origin_session_id);
  const combinedQuotes = [quote, ...quotes.map(q => q.text)].filter(Boolean).join('\n');
  const feedbackCapture = s.feedbackQueue.captureForNextTurn(x.session_id, combinedQuotes);
  const outRecord = {
    view,
    origin_session_id,
    session_id: x.session_id,
    text,
    attachments,
    quotes,
    materialToken,
    deferredPrepare,
    materialCommitted: false,
    feedbackToken: feedbackCapture.token,
    consumeObjects,
    ...(draft || {}),
  };
  s.outgoing.set(x, outRecord);
  const done = s.sender.send({
    session_id: origin_session_id,
    text,
    seat_id,
    expected_version,
    ...(group_id ? {group_id, group_expected_version} : {}),
    attachments,
    quote: feedbackCapture.quote,
    ...(turn_context ? {turn_context} : {}),
  });
  project(ctx, x);
  try {
    const result = await done;
    const hasMaterial = Boolean(attachments?.length || quotes?.length);
    if (hasMaterial && !outRecord.materialCommitted) {
      const committed = await maybeCommitVerifiedUserMaterial(ctx, result, outRecord);
      if (!committed && (outRecord.materialToken || outRecord.deferredPrepare)) {
        throw chatError('MATERIAL_BINDING_UNKNOWN', words('消息已提交，附件绑定结果待回读，请勿重发', 'Message submitted. Refresh the attachment result; do not resend'));
      }
    }
    return result;
  } catch (error) {
    const hasMaterial = Boolean(attachments?.length || quotes?.length);
    if (outRecord.materialToken && (x.status === 'rejected' || !hasMaterial)) {
      await ctx.dispatch('attachments:release-send', {token: outRecord.materialToken, rejected: true});
    }
    if (['PRIVACY_GATEWAY_REFUSED', 'PRIVACY_REFUSED', 'PRIVACY_COVERAGE_INCOMPLETE'].includes(String(error?.code || '').toUpperCase())) {
      const privError = {
        code: String(error.code).toUpperCase(),
        title: words('本地隐私网关已拦截', 'Blocked by Privacy Gateway'),
        message: error.message || words('检测到敏感信息，已按 Fail-Closed 策略中止发送。', 'Sensitive content blocked by fail-closed privacy protection.'),
      };
      s.turnErrors.set(x.session_id, privError);
      s.composerControl?.sync(x);
    } else if (isTurnContextError(error) || error?.status === 403 || error?.status === 409) {
      recordTurnContextFailure(ctx, s, x.session_id, error);
    }
    throw error;
  } finally {
    s.outgoing.delete(x);
    project(ctx, x);
    if (!s.disposed && s.queue.canSessionAcceptNext(x) && x.status !== 'failed') {
      void drainSessionQueue(ctx, s, origin_session_id);
    }
  }
}

async function drainSessionQueue(ctx, s, originSessionId, {awaitFirstStart = false} = {}) {
  if (!s || s.disposed) return [];
  let notifyStarted = null;
  const startedPromise = awaitFirstStart ? new Promise(resolve => { notifyStarted = resolve; }) : null;
  const drainPromise = s.queue.drain(originSessionId, {
    getSession: () => s.sender.get(originSessionId),
    onItemClaimed: () => { notifyStarted?.(); notifyStarted = null; },
    onIdle: () => { notifyStarted?.(); notifyStarted = null; },
    dispatchItem: async item => {
      const currentSession = s.sender.get(originSessionId);
      s.queuedIncoming.set(currentSession, item.queue_id);
      try {
        return await executeDirectTurn(ctx, s, {
          origin_session_id: originSessionId,
          view: item.view || getView(ctx),
          text: item.text,
          quote: item.quote || '',
          attachments: item.attachments || [],
          materialToken: item.materialToken || null,
          deferredPrepare: Boolean(!item.materialToken && item.attachments?.length),
          quotes: [],
          seat_id: item.seat_id ?? null,
          expected_version: item.expected_version,
          group_id: item.group_id,
          group_expected_version: item.group_expected_version,
          // Preserve the exact frozen turn_context snapshot captured at enqueue time.
          turn_context: item.turn_context || null,
          consumeObjects: false,
          draft: null,
        });
      } finally {
        if (s.queuedIncoming.get(currentSession) === item.queue_id) {
          s.queuedIncoming.delete(currentSession);
        }
      }
    },
  }).finally(() => {
    notifyStarted?.();
    notifyStarted = null;
  });
  if (startedPromise) {
    await startedPromise;
    // Allow synchronous stream mocks one microtask tick to settle if immediate.
    await Promise.resolve();
    return drainPromise;
  }
  return drainPromise;
}

async function submitOrRouteTurn(p, ctx, explicitMode = null) {
  const s = state(ctx), view = p.view || getView(ctx);
  let b = s.bindings.get(view);
  if (!b && (view === 'mimi' || view === 'c0') && typeof s.sender?.api?.create === 'function') {
    try {
      const created = await s.sender.api.create({});
      if (created?.session?.id) {
        s.sessionList.push({ ...created.session, conversation_kind: 'ordinary' });
        await bind(ctx, view, created.session.id, null, s.selectionGeneration);
        b = s.bindings.get(view);
      }
    } catch {}
  }
  if (!b) throw chatError('SESSION_REQUIRED', words('请先选择或创建真实会话', 'Create or select a session first'));
  const selected = s.selected.get(view) || (b.seat_id ? {seat_id: b.seat_id, expected_version: s.version} : {});
  const x = s.sender.get(b.session_id);
  const originSid = b.session_id;
  const fromArtifactFollowup = p.from_artifact_followup === true;
  const rawValue = p.value !== undefined ? p.value : (input(ctx)?.value ?? '');
  const dkey = draftScopeKey(ctx, view, b) || x.session_id;
  const draft = fromArtifactFollowup ? null : { ...s.draftStore.capture(dkey, rawValue), session_id: x.session_id, draft_key: dkey };
  const group = s.groups.get(view);
  if (group?.kind === 'group' && !group.members.includes(selected.seat_id)) {
    throw chatError('GROUP_TARGET_REQUIRED', words('请选择当前群成员', 'Select a current group member'));
  }

  if (x.pending && x.status === 'unknown') {
    await s.sender.recover(originSid);
    project(ctx, x);
    if (x.pending && x.status === 'unknown') {
      throw chatError('SESSION_BUSY', words('该会话仍在运行或提交结果未知，请回读', 'This session is running or its result is unknown. Refresh before retrying'));
    }
  }

  const isActiveRun = x.pending && (x.status === 'submitting' || x.status === 'running' || x.status === 'stopping' || s.sender.isStopping(x));
  const mode = explicitMode || p.mode || (isActiveRun ? s.composerControl?.getSubmitMode(x.session_id) || 'queue' : 'send');
  const reqKey = p.request_key || globalThis.crypto.randomUUID();

  const buildCanonicalContext = async (extraAttachments = []) => {
    if (p.turn_context && p.turn_context.schema_version === 'v17m-turn-context/1') {
      return snapshotTurnContext(p.turn_context);
    }
    const visibleObjs = visibleComposerObjects(ctx, s, x.session_id);
    const extraObjs = Array.isArray(p.objects) ? p.objects : [];
    const attachmentObjs = (extraAttachments || [])
      .filter(a => a && a.request_key)
      .map(a => ({
        kind: 'material',
        ref_id: a.request_key,
        version: a.material_ref?.revision ?? null,
        checksum: a.material_ref?.sha256 ?? null,
        title: a.material_ref?.original_name || a.request_key,
      }));

    // Reject cross-session objects before hitting the network.
    for (const obj of [...visibleObjs, ...extraObjs]) {
      if (obj?.session_id && !x._isInLineage(obj.session_id)) {
        throw Object.assign(
          chatError('TURN_CONTEXT_SESSION_MISMATCH', words('附带对象不属于当前会话', 'Attached object belongs to another session')),
          {status: 403},
        );
      }
    }

    const turnMode = p.turn_mode || p.tendency || getTurnMode(s, x.session_id);
    const branchPath = p.branch_path || x.active_branch_id || 'main';
    const built = await buildTurnContext({
      ctx,
      session: x,
      session_id: x.session_id,
      branch_path: branchPath,
      mode: turnMode,
      request_key: reqKey,
      objects: [...visibleObjs, ...extraObjs, ...attachmentObjs],
      origin: p.origin || null,
      port: s.genuiPort,
      flushControls: true,
      strictObjects: true,
    });
    return snapshotTurnContext(built);
  };

  if (mode === 'steer') {
    const steerAttachments = p.attachments || uncapturedStagedItems(s, x.session_id).filter(it => !it.quote);
    let turnContext = null;
    try {
      turnContext = await buildCanonicalContext([]);
    } catch (error) {
      recordTurnContextFailure(ctx, s, x.session_id, error);
      throw error;
    }
    let receipt;
    try {
      receipt = await s.sender.steer({
        session_id: originSid,
        run_id: p.run_id || x.run_id,
        text: rawValue,
        attachments: steerAttachments,
        quote: p.quote || '',
        request_key: reqKey,
        turn_context: turnContext,
      });
    } catch (error) {
      if (isTurnContextError(error) || error?.status === 403 || error?.status === 409) {
        recordTurnContextFailure(ctx, s, x.session_id, error);
      }
      throw error;
    }
    s.turnErrors.delete(x.session_id);
    if (!fromArtifactFollowup) {
      clearDraftInComposer(ctx, s, x, draft, rawValue, view);
      consumeSubmittedComposerObjects(s, x.session_id);
    }
    s.composerControl?.resetSubmitMode(x.session_id);
    project(ctx, x);
    return receipt;
  }

  const material = await prepareTurnMaterial(ctx, s, originSid, p.attachments || []);
  const combinedQuotes = [p.quote, ...(material.quotes || []).map(q => q.text)].filter(Boolean).join('\n');
  const turnAttachments = material.attachments || p.attachments || [];

  let turnContext = null;
  try {
    turnContext = await buildCanonicalContext(turnAttachments);
  } catch (error) {
    if (material.token) {
      await ctx.dispatch('attachments:release-send', {token: material.token, rejected: true}).catch(() => {});
    }
    recordTurnContextFailure(ctx, s, x.session_id, error);
    throw error;
  }

  // If composer has explicit attached objects (e.g., artifact/source chip) and empty text,
  // synthesize a concise message without polluting the user's textarea.
  let effectiveText = rawValue;
  const nonControlObjects = (turnContext?.objects || []).filter(o => o.kind !== 'control_state');
  if (!String(effectiveText || '').trim() && !turnAttachments.length && nonControlObjects.length > 0) {
    const titles = nonControlObjects.map(o => o.title || o.ref_id).slice(0, 3).join(', ');
    effectiveText = words(`继续处理：${titles}`, `Continue with: ${titles}`);
  }

  if (!isActiveRun && mode === 'send') {
    return executeDirectTurn(ctx, s, {
      origin_session_id: originSid,
      view,
      text: effectiveText,
      quote: p.quote || '',
      attachments: turnAttachments,
      materialToken: material.token || null,
      deferredPrepare: material.deferredPrepare === true,
      quotes: material.quotes || [],
      ...selected,
      ...(group?.kind === 'group' ? {group_id: group.group_id, group_expected_version: group.version} : {}),
      turn_context: turnContext,
      consumeObjects: !fromArtifactFollowup,
      draft,
    });
  }

  const queueMode = mode === 'interrupt' ? 'interrupt' : 'queue';
  let queuedItem;
  try {
    queuedItem = await s.queue.enqueue({
      session_id: originSid,
      text: effectiveText,
      attachments: turnAttachments,
      mode: queueMode,
      quote: combinedQuotes,
      ...selected,
      ...(group?.kind === 'group' ? {group_id: group.group_id, group_expected_version: group.version} : {}),
      view,
      materialToken: material.token || null,
      turn_context: turnContext,
      request_key: reqKey,
    });
  } catch (error) {
    if (material.token) {
      await ctx.dispatch('attachments:release-send', {token: material.token, rejected: true}).catch(() => {});
    }
    if (['PRIVACY_GATEWAY_REFUSED', 'PRIVACY_REFUSED', 'PRIVACY_COVERAGE_INCOMPLETE'].includes(String(error?.code || '').toUpperCase())) {
      const privError = {
        code: String(error.code).toUpperCase(),
        title: words('本地隐私网关已拦截', 'Blocked by Privacy Gateway'),
        message: error.message || words('检测到敏感信息，已按 Fail-Closed 策略中止发送。', 'Sensitive content blocked by fail-closed privacy protection.'),
      };
      s.turnErrors.set(x.session_id, privError);
      s.composerControl?.sync(x);
    } else if (isTurnContextError(error) || error?.status === 403 || error?.status === 409) {
      recordTurnContextFailure(ctx, s, x.session_id, error);
    }
    throw error;
  }

  s.turnErrors.delete(x.session_id);
  if (!fromArtifactFollowup) {
    clearDraftInComposer(ctx, s, x, draft, rawValue, view);
    consumeSubmittedComposerObjects(s, x.session_id);
  }
  s.composerControl?.resetSubmitMode(x.session_id);
  project(ctx, x);

  if (queueMode === 'interrupt') {
    if (isActiveRun) {
      const targetRunId = x.run_id;
      const stopReceipt = await s.sender.stop({
        session_id: originSid,
        run_id: targetRunId,
        scope: 'current_turn',
      });
      project(ctx, x);
      if (stopReceipt.terminal && terminalStatuses.has(x.status)) {
        await drainSessionQueue(ctx, s, originSid, {awaitFirstStart: true});
      }
      return {queued: queuedItem, interrupted: stopReceipt, session: x};
    }
    await drainSessionQueue(ctx, s, originSid, {awaitFirstStart: true});
    return {queued: queuedItem, interrupted: null, session: x};
  }

  if (!x.pending && s.queue.canSessionAcceptNext(x)) {
    await drainSessionQueue(ctx, s, originSid, {awaitFirstStart: true});
  }
  return queuedItem;
}

export default {
 id:'target_role',
 async mount(ctx){
  if(!ctx.fixture){ctx.prototype.set('GROUPS',[]);ctx.prototype.set('SIDES',[]);ctx.prototype.call('renderList');}
  const style=ctx.root.ownerDocument?.createElement?.('style');
  if(style){style.textContent=`[data-chat-tool-activity]{font-size:13px;white-space:normal;max-width:100%;color:var(--ink-2)}[data-chat-tool-activity] summary{cursor:pointer;font-weight:600}[data-chat-tool-activity] pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:220px;overflow:auto;font:inherit;margin:4px 0 8px}${FALLBACK_ACTIVITY_CSS}${COMPOSER_CONTROL_CSS}`;ctx.root.ownerDocument.head?.append(style);}
  const s={targets:[],version:null,bindings:new Map(),selected:new Map(),groups:new Map(),mappingStatus:'loading',sessionList:[],initialPending:true,selectionGeneration:0,publishingSelection:null,pendingSeatOpen:null,restoreFlight:null,outgoing:new Map(),queuedIncoming:new Map(),stagedAttachments:new Map(),composerObjects:new Map(),dismissedControls:new Map(),turnModes:new Map(),turnErrors:new Map(),followupDedupe:new Map(),followupHadObjects:new Map(),unreadCounts:new Map(),handoffInbox:new Map(),windowFlags:new Map(),interactiveChatApps:new Map(),collabCards:new Map(),genuiPort:null,feedbackQueue:createFeedbackTurnQueue(),disposed:false};mounted.set(ctx,s);mounted.set(mountKey(ctx),s);
  s.presentMaterials=createMaterialPresentation(ctx);
  s.draftStore=createDrafts(ctx.root.ownerDocument?.defaultView?.sessionStorage,ctx.auth);
  const safely=fn=>Promise.resolve().then(fn).catch(e=>{ctx.ui.toast(e.message);ctx.emit('chat:error',{error:e});});
  const handleActivityAction=(first,second)=>{
   const act=second && typeof second==='object'?second:first;
   const activity=second && typeof second==='object'?first:null;
   const kind=act?.type || act?.action || '';
   if(kind==='recover'){void safely(()=>ctx.dispatch('chat:recover'));return;}
   if(kind==='auth' || kind==='open_capabilities'){ctx.emit('capability:open',{preset:act?.preset,provider_id:act?.provider_id || activity?.provider});return;}
   if(kind==='handoff'){const payload=act?.handoff || activity?.raw_record;if(payload?.handoff_id)ctx.emit('browser:handoff',payload);return;}
   if(kind==='approval_decision' && act?.approval_id){
    void safely(async()=>{
     await ctx.http(`/api/features/approval/${encodeURIComponent(act.approval_id)}/decision`,{method:'POST',body:{choice:act.decision || 'once'}});
     const b=s.bindings.get(getView(ctx));
     if(b)await ctx.dispatch('chat:refresh',{session_id:b.session_id});
    });
   }
  };
  s.activityPanel=createActivityPanel(ctx,{onAction:handleActivityAction});
  s.sender=new ChatSender({http:ctx.http,emit:(name,event)=>{
   ctx.emit(name,event);
   if(name==='chat:steer-capability'){
    const sid=event.origin_session_id || event.session_id;
    if(sid)s.composerControl?.sync(s.sender.get(sid));
    return;
   }
   if(name==='chat:pending-steer'){
    const sid=event.session_id || event.origin_session_id;
    const text=typeof event.pending_steer==='string'?event.pending_steer.trim():'';
    const dkey=(activeBindingSessionId(ctx)===sid ? draftScopeKey(ctx,getView(ctx)) : null) || sid;
    if(sid && text && s.draftStore.restoreIfEmpty(dkey,text) && s.composerSession===dkey && !input(ctx).value){
     input(ctx).value=text;ctx.prototype.call('grow');s.composerControl?.sync(s.sender.get(sid));
    }
    return;
   }
   const session=s.sender.get(event.origin_session_id || event.session_id);
   if(name==='chat:accepted'){
    const captured=s.outgoing.get(session);
    s.turnErrors.delete(session.session_id);
    if(captured?.feedbackToken)s.feedbackQueue.commitAccepted(captured.feedbackToken);
    if(captured?.draft_id){
     clearDraftInComposer(ctx,s,session,captured,event.text,captured.view);
    }
    if(captured?.consumeObjects){
     consumeSubmittedComposerObjects(s,session.session_id);
    }
    const dispatchedQueueId=s.queuedIncoming.get(session);
    if(dispatchedQueueId){
     void s.queue.markDispatched(event.origin_session_id || session.origin_session_id,dispatchedQueueId,event.run_id);
    }
   }
   if(name==='chat:identity' || name==='chat:accepted'){
    const captured=s.outgoing.get(session);
    if(captured && !captured.materialCommitted){
     void maybeCommitVerifiedUserMaterial(ctx,session,captured).catch(()=>{});
    }
   }
   if(name==='chat:event' && event.name==='run.failed'){
    const p=event.payload||{};
    const code=String(p.code || '').toUpperCase();
    if(['PRIVACY_GATEWAY_REFUSED','PRIVACY_REFUSED','PRIVACY_COVERAGE_INCOMPLETE'].includes(code)){
     s.turnErrors.set(session.session_id,{
      code,
      title:words('本地隐私网关已拦截','Blocked by Privacy Gateway'),
      message:typeof p.error==='string'&&p.error?p.error:words('检测到敏感信息或覆盖未完成，已按 Fail-Closed 策略中止发送。','Blocked by fail-closed local privacy protection.'),
     });
     s.composerControl?.sync(session);
    }
   }
   if(name==='chat:event'&&event.name==='assistant.delta'&&ctx.genuiFlags?.incremental_rendering&&!session.lastActivityChanged){
    const p=event.payload||{};
    if(ctx.prototype.call('patchMessage',p.presentation_key||p.local_key,{native_delta:true,session_id:p.session_id}))return;
   }
   project(ctx,session);s.persistence.save();
  }});
  s.queue=createChatQueue({
   api:s.sender.api,
   emit:(name,detail)=>{
    ctx.emit(name,detail);
    if(detail?.session_id && !s.disposed){
     const session=s.sender.get(detail.session_id);
     s.composerControl?.sync(session);
     project(ctx,session);
    }
   },
  });
  s.composerControl=createComposerControl(ctx,{
   getActiveSessionId:()=>activeBindingSessionId(ctx),
   getSession:sid=>{
    const b=s.bindings.get(getView(ctx));
    return s.sender.get(b?.session_id || sid);
   },
   isStopping:session=>s.sender.isStopping(session),
   getQueueItems:sid=>{
    const b=s.bindings.get(getView(ctx));
    const items=b?.session_id?s.queue.pending(b.session_id):[];
    return items.length?items:s.queue.pending(sid);
   },
   getSteerCapability:sid=>s.sender.steerCapability(sid),
   hasStagedAttachments:sid=>uncapturedStagedItems(s,sid).length>0,
   getComposerObjects:sid=>visibleComposerObjects(ctx,s,sid),
   getTurnError:sid=>s.turnErrors.get(sid) || null,
   onPasteError:error=>{ctx.ui.toast(error.message);ctx.emit('chat:error',{error});},
  });
  s.persistence=persistence(ctx,s);s.persistence.restore();
  const edited=()=>{if(s.composerSession)s.draftStore.sync(s.composerSession,input(ctx).value);};
  input(ctx).addEventListener('input',edited);
  const settleProviderAuthWait=(providerId,reason)=>{
   const pid=String(providerId||'').trim();if(!pid)return;
   for(const x of new Set(s.sender.sessions.values())){
    let updated=false;
    for(const item of x.activities){
     if(item.type==='auth_wait' && item.status==='waiting_user' && item.provider===pid){
      if(x.observeUiEvent({name:'capability:auth-required',payload:{run_id:item.run_id || x.run_id || 'auth-wait',session_id:x.session_id,activity_id:item.activity_id,provider_id:pid,status:'completed',reason:reason || 'AUTHORIZED'}}))updated=true;
     }
    }
    if(updated)project(ctx,x);
   }
  };
  const off=[ctx.on('shell:before-render-thread',detail=>{s.shellHook=true;const b=s.bindings.get(detail.view);if(!b){s.activityPanel.clearAll();s.composerControl.sync(null);ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();return;}detail.handled=true;const previous=s.drawing;s.drawing=true;try{project(ctx,s.sender.get(b.session_id),true);}finally{s.drawing=previous;}}),
   ctx.on('shell:render-thread',({view,handled})=>{const b=s.bindings.get(view);if(b && !handled)project(ctx,s.sender.get(b.session_id),true);else if(!b){s.activityPanel.clearAll();s.composerControl.sync(null);emptyComposer(ctx);}}),
   ctx.on('shell:view',({id})=>{const samePendingSeat=s.pendingSeatOpen?.seat_id===id && s.pendingSeatOpen.generation===s.selectionGeneration;if(s.publishingSelection===null && !samePendingSeat)explicitSelection(ctx);edited();s.composerSession=null;input(ctx).value='';composerTarget(ctx,id);const b=s.bindings.get(id);if(b){const sid=s.sender.get(b.session_id).session_id;s.unreadCounts.set(sid,0);ctx.emit('chat:unread-changed',{session_id:sid,unread_count:0});activateDraft(ctx,id);project(ctx,s.sender.get(b.session_id),true);}else if(id==='c0'){const c0Target=s.targets.find(t=>t.seat_id==='c0');const fallbackSid=c0Target?.session_id||s.bindings.get('mimi')?.session_id||s.initialSid;if(fallbackSid){void safely(()=>bind(ctx,'c0',fallbackSid,'c0',s.selectionGeneration));}else{s.activityPanel.clearAll();s.composerControl.sync(null);}}else{s.activityPanel.clearAll();s.composerControl.sync(null);}}),
   ctx.on('collab:handoff-received',p=>{const sid=p?.target_session_id||p?.session_id;if(!sid)return;const list=s.handoffInbox.get(sid)||[];if(!list.some(x=>x.delivery_id&&x.delivery_id===p.delivery_id)){s.handoffInbox.set(sid,[...list,p]);const flags=s.windowFlags.get(sid)||{};const activeSid=activeBindingSessionId(ctx);if(activeSid!==sid&&!flags.muted&&!flags.dnd){const next=(s.unreadCounts.get(sid)||0)+1;s.unreadCounts.set(sid,next);ctx.emit('chat:unread-changed',{session_id:sid,unread_count:next});}}}),
   ctx.on('org:seat-open',p=>void safely(()=>openSeat(p,ctx))),
   ctx.on('chat:bind',p=>{const generation=explicitSelection(ctx);void safely(()=>bind(ctx,p.view,p.session_id,p.seat_id,generation));}),
   ctx.on('groups:changed',({items,status='ready'})=>{s.mappingStatus=status;if(status!=='ready')return;s.groups=new Map(items.map(x=>[x.resource_id,x]));for(const item of items)s.bindings.set(item.resource_id,{session_id:item.session_id});if(s.booted && s.initialPending)void safely(()=>restoreSelection(ctx));}),
   ctx.on('groups:session-selected',p=>{if(p.view===getView(ctx))edited();s.bindings.set(p.view,{session_id:p.session_id});if(p.view===getView(ctx))activateDraft(ctx,p.view);}),
   ctx.on('groups:history',p=>{const x=s.sender.get(s.bindings.get(p.view)?.session_id || p.session_id);x.restore(p);ctx.emit('chat:history',{...p,messages:x.messages});project(ctx,x,true);}),
   ctx.on('chat:refresh',p=>void safely(async()=>{const x=await s.sender.recover(p.session_id);await s.queue.sync(p.session_id).catch(()=>{});project(ctx,x);if(s.queue.canSessionAcceptNext(x) && x.status!=='failed')await drainSessionQueue(ctx,s,p.session_id);})),
   ctx.on('attachments:changed',p=>{if(p?.session_id){s.stagedAttachments.set(p.session_id,Array.isArray(p.attachments)?p.attachments:[]);s.composerControl.sync();}}),
   ctx.on('genui:ready',p=>{if(p&&(typeof p.getBlockState==='function'||p.store)){s.genuiPort=p;s.composerControl.sync();}}),
   ctx.on('genui:message',record=>{if(record?.session_id){s.composerControl.sync();}}),
   ctx.on('genui:control-receipt',receipt=>{if(receipt?.session_id){const refId=receipt.message_id&&receipt.block_id?`${receipt.message_id}:${receipt.block_id}`:null;if(refId)s.dismissedControls.get(receipt.session_id)?.delete(refId);s.composerControl.sync();}}),
   ctx.on('mimi:evidence-followup',detail=>handleFollowupEvent(ctx,s,detail)),
   ctx.on('chat:mode-changed',p=>{if(p?.session_id&&p?.mode){try{setTurnMode(s,p.session_id,p.mode);}catch{}}}),
   ctx.on('org:registry-unavailable',()=>{s.targets=[];}),
   ctx.on('chat_feedback:receipt',r=>{if(s.feedbackQueue.recordRatingReceipt(r)){const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}}),
   ctx.on('chat:feedback-note',p=>{if(s.feedbackQueue.recordNote(p||{})){const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}}),
   ctx.on('activity:renderer',r=>{s.activityPanel.setRenderer(r);const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}),
   ctx.on('capability:auth-required',p=>{const sid=p?.origin_session_id || p?.session_id;if(!sid)return;const x=s.sender.get(sid);if(x.observeUiEvent({name:'capability:auth-required',payload:p}))project(ctx,x);}),
   ctx.on('connections:receipt',r=>{if(r?.status==='PASS' && r.current?.full_ready===true)settleProviderAuthWait(r.current.source,r.reason);}),
   ctx.on('capability:auth-resolved',p=>{if(p?.state==='AUTHORIZED' && p?.official_mcp_verified===true)settleProviderAuthWait(p.provider_id || p.source,p.reason);}),
   ctx.on('browser:handoff',p=>{const sid=p?.origin_session_id || p?.session_id;if(!sid)return;const x=s.sender.get(sid);if(x.observeUiEvent({name:'browser:handoff',payload:p}))project(ctx,x);}),
   ctx.on('browser:handoff-resumed',p=>{const sid=p?.origin_session_id || p?.session_id;if(!sid)return;const x=s.sender.get(sid);if(x.observeUiEvent({name:'browser:handoff-resumed',payload:p}))project(ctx,x);}),
   ctx.on('browser:handoff-cancelled',p=>{const sid=p?.origin_session_id || p?.session_id;if(!sid)return;const x=s.sender.get(sid);if(x.observeUiEvent({name:'browser:handoff-cancelled',payload:p}))project(ctx,x);}),
   ctx.on('plugin:revoked',payload=>{const pid=payload?.plugin_id;for(const [sel,inst] of [...s.interactiveChatApps.entries()]){if(!pid||inst?.bridge?.scope?.plugin_id===pid||inst?.assessment?.scope?.plugin_id===pid){try{void inst?.revoke?.(payload?.reason||'plugin_revoked');}catch{} s.interactiveChatApps.delete(sel);}}}),
   ctx.on('auth:stale',()=>{clearChatAppPreviews(ctx,s);s.feedbackQueue.clear();for(const x of s.sender.sessions.values())x.activityProjector.settleAllRunning('unknown');const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));}),
   ctx.on('auth:retired',()=>{clearChatAppPreviews(ctx,s);s.targets=[];s.selected.clear();s.feedbackQueue.clear();s.queue.clear();s.stagedAttachments.clear();s.composerObjects.clear();s.dismissedControls.clear();s.turnErrors.clear();for(const x of s.sender.sessions.values())x.activityProjector.settleAllRunning('unknown');s.activityPanel.clearAll();s.composerControl.sync(null);}),
   ctx.on('shell:ready',()=>{s.booted=true;const view=getView(ctx),b=s.bindings.get(view);if(b)ctx.emit('chat:session',{view,session_id:s.sender.get(b.session_id).session_id});})];
  try{
   s.profileMode=ctx.hostFeatures?.includes('mimi_profiles')===true;
   const list=await s.sender.api.list();s.sessionList=list.data || [];const activeDraftSid=String(s.draftStore.active() || '').split('::seat:')[0];s.initialSid=s.sessionList.find(row=>row.id===activeDraftSid)?.id || s.sessionList[0]?.id;
   // U01 installs consumers first; ordered U02 bootstrap supplies mapping before replay.
   if(s.profileMode)s.initialPending=false;
   emptyComposer(ctx);
  }catch(error){ctx.ui.toast(error.message);emptyComposer(ctx);}
  try{await refreshTargets(ctx);const curView=getView(ctx);if(curView==='c0'&&!s.bindings.has('c0')){const c0Target=s.targets.find(t=>t.seat_id==='c0');const fallbackSid=c0Target?.session_id||s.bindings.get('mimi')?.session_id||s.initialSid;if(fallbackSid)await bind(ctx,'c0',fallbackSid,'c0',s.selectionGeneration);}const b=s.bindings.get(curView);if(b)project(ctx,s.sender.get(b.session_id),true);}catch(error){ctx.ui.toast(error.message);}
  const focusComposer=e=>{if(e.target.closest?.('[data-workspace-focus]')) input(ctx).focus();};
  const onDomFollowup=e=>{handleFollowupEvent(ctx,s,e?.detail);};
  ctx.root.addEventListener?.('click',focusComposer);
  ctx.root.addEventListener?.('mimi:evidence-followup',onDomFollowup);
  const onLanguage=()=>{const b=s.bindings.get(getView(ctx));if(b)project(ctx,s.sender.get(b.session_id));else {s.activityPanel.clearAll();s.composerControl.sync(null);ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();emptyComposer(ctx);} composerTarget(ctx,getView(ctx));};
  ctx.root.ownerDocument?.addEventListener?.('mimi:language',onLanguage);
  return()=>{style?.remove?.();ctx.root.removeEventListener?.('click',focusComposer);ctx.root.removeEventListener?.('mimi:evidence-followup',onDomFollowup);ctx.root.ownerDocument?.removeEventListener?.('mimi:language',onLanguage);edited();input(ctx).removeEventListener('input',edited);s.disposed=true;for(const inst of s.interactiveChatApps.values()){try{inst?.dispose?.('feature_unmounted');}catch{}}s.interactiveChatApps.clear();clearCollabTurnCards(s);s.composerControl.dispose();s.queue.clear();s.activityPanel.dispose();ctx.slots.thread?.parentElement?.querySelector(':scope > [data-chat-toolbar]')?.remove();off.forEach(fn=>fn());mounted.delete(ctx);if(mounted.get(mountKey(ctx))===s)mounted.delete(mountKey(ctx));};
 },
 actions:{
  'chat:draft-capture':(_,ctx)=>{
   const s=state(ctx),sid=activeSession(ctx),dkey=draftScopeKey(ctx,getView(ctx)) || sid;
   if(s.composerSession!==dkey)throw chatError('DRAFT_BINDING_CHANGED',words('会话已变化，请重新选择','The session changed. Select it again'));
   const captured=s.draftStore.capture(dkey,input(ctx).value);
   return {session_id:sid,draft_id:captured.draft_id,revision:captured.revision};
  },
  'chat:draft-insert':(p,ctx)=>{
   const s=state(ctx);let sid;try{sid=activeSession(ctx);}catch{return {inserted:false};}
   const dkey=draftScopeKey(ctx,getView(ctx)) || sid;
   if(s.composerSession!==dkey)return {inserted:false};
   const mapped=p&&p.session_id===sid?{...p,session_id:dkey}:p;
   const result=s.draftStore.insert(mapped,dkey,input(ctx).value);
   if(result.inserted){input(ctx).value=result.text;ctx.prototype.call('grow');s.composerControl?.sync();}
   return {inserted:result.inserted};
  },
  'mention-menu':async(p,ctx)=>{
   const s=state(ctx);if(s.menuOwner===p.element && ctx.root.ownerDocument.querySelector('#menu')?.classList.contains('open')){ctx.prototype.call('closeMenu');return;}try{await refreshTargets(ctx);}catch{}s.menuOwner=p.element;
   const group=s.groups.get(getView(ctx));
   const modeMenu = ctx.prototype.call?.('helperModeMenuHTML', { heading: true }) || '';
   const content=`<h6>${words('@ 谁','Mention a seat')}</h6>`+(Array.isArray(s.targets)?s.targets:[]).filter(t=>group?.kind!=='group'||group.members.includes(t.seat_id)).map(t=>{const meta=formatMentionMeta(t);return `<button role="menuitem" data-act="mention" data-id="${esc(t.seat_id)}"><span>${esc(t.name)}</span>${meta?`<small>${esc(meta)}</small>`:''}</button>`;}).join('')+`<button role="menuitem" data-act="chat:clear-target">${words('由秘秘回复','Reply with Mimi')}</button><button role="menuitem" data-act="mic">${words('语音输入','Voice input')}</button><button role="menuitem" data-act="pick-img">${words('发图片','Add image')}</button><button role="menuitem" data-act="pick-file">${words('上传文件','Add file')}</button><button role="menuitem" data-act="quote">${words('引用','Quote')}</button>${modeMenu ? `<div class="menu-sep"></div>${modeMenu}` : ''}`;
   ctx.prototype.call('openMenu',p.element,content);
  },
  'mention':async(p,ctx)=>{
   const s=state(ctx);const t=s.targets.find(x=>x.seat_id===p.id);if(!t)throw chatError('SEAT_NOT_FOUND',words('岗位已变更，请重新选择','The seat changed. Select it again'));
   s.selected.set(getView(ctx),{seat_id:t.seat_id,expected_version:s.version});ctx.prototype.call('closeMenu');
   composerTarget(ctx,getView(ctx));input(ctx).focus();
   if(!t.available)ctx.ui.toast(t.reason || '岗位不可用，发送前将再次核验');
  },
  'chat:clear-target':(_,ctx)=>{state(ctx).selected.delete(getView(ctx));composerTarget(ctx,getView(ctx));ctx.prototype.call('closeMenu');},
  'chat:open-seat':openSeat,
  'chat:send':(p,ctx)=>submitOrRouteTurn(p||{},ctx,null),
  'chat:stop':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const x=s.sender.get(b.session_id);
   const scope=p.scope || p.dataset?.scope || 'current_turn';
   const targetId=p.target_id || p.dataset?.targetId || null;
   const runId=p.run_id || p.dataset?.runId || x.run_id;
   const stopPromise=s.sender.stop({
    session_id:b.session_id,
    run_id:runId,
    scope,
    target_id:targetId,
    request_key:p.request_key || null,
   });
   project(ctx,x);
   const receipt=await stopPromise;
   project(ctx,x);
   if(scope==='current_turn' && receipt.terminal && terminalStatuses.has(x.status)){
    await drainSessionQueue(ctx,s,b.session_id,{awaitFirstStart:true});
   }
   return receipt;
  },
  'chat:interrupt':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const existingQueueId=p.queue_id || p.id || p.dataset?.id || null;
   if(existingQueueId){
    const promoted=s.queue.promoteToInterrupt(b.session_id,existingQueueId);
    const x=s.sender.get(b.session_id);
    if(x.pending && (x.status==='submitting' || x.status==='running' || x.status==='stopping' || s.sender.isStopping(x))){
     const stopReceipt=await s.sender.stop({session_id:b.session_id,run_id:x.run_id,scope:'current_turn'});
     project(ctx,x);
     if(stopReceipt.terminal && terminalStatuses.has(x.status)){
      await drainSessionQueue(ctx,s,b.session_id,{awaitFirstStart:true});
     }
     return {queued:promoted,interrupted:stopReceipt,session:x};
    }
    await drainSessionQueue(ctx,s,b.session_id,{awaitFirstStart:true});
    return {queued:promoted,interrupted:null,session:x};
   }
   return submitOrRouteTurn(p,ctx,'interrupt');
  },
  'chat:steer':(p={},ctx)=>submitOrRouteTurn(p,ctx,'steer'),
  'chat:queue-cancel':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const queueId=p.queue_id || p.id || p.dataset?.id;
   if(!queueId)throw chatError('QUEUE_ID_REQUIRED',words('缺少待撤销消息身份','Queue item ID required'));
   const cancelled=await s.queue.cancel(b.session_id,queueId,{request_key:p.request_key || null});
   if(cancelled.materialToken && typeof ctx.dispatch==='function'){
    await ctx.dispatch('attachments:release-send',{token:cancelled.materialToken,rejected:true}).catch(()=>{});
   }
   const x=s.sender.get(b.session_id);
   if(p.restore_draft===true && cancelled.text){
    const dkey=draftScopeKey(ctx,view,b) || x.session_id;
    if(s.draftStore.restoreIfEmpty(dkey,cancelled.text) && s.composerSession===dkey && !input(ctx).value){
     input(ctx).value=cancelled.text;ctx.prototype.call('grow');
    }
   }
   project(ctx,x);
   return cancelled;
  },
  'chat:queue-sync':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   const sid=p.session_id || b?.session_id;
   if(!sid)throw chatError('SESSION_REQUIRED',words('尚未绑定会话','No session selected'));
   const items=await s.queue.sync(sid);
   const x=s.sender.get(sid);
   project(ctx,x);
   if(s.queue.canSessionAcceptNext(x) && x.status!=='failed')await drainSessionQueue(ctx,s,sid,{awaitFirstStart:true});
   return items;
  },
  'chat:send-mode':(p={},ctx)=>{
   const s=state(ctx),sid=activeSession(ctx);
   const mode=p.mode || p.value || p.dataset?.v || 'queue';
   if(mode==='steer' && s.sender.steerCapability(sid)!=='supported'){
    throw chatError('STEER_UNSUPPORTED',words('当前运行未确认支持引导，不能切换到引导模式','Steer is only available when confirmed by the active runtime'));
   }
   return {session_id:sid,mode:s.composerControl.setSubmitMode(sid,mode)};
  },
  'chat:set-mode':(p={},ctx)=>{
   const s=state(ctx),sid=p.session_id || activeSession(ctx);
   const rawMode=p.mode ?? p.value ?? p.dataset?.v ?? 'normal';
   const mode=setTurnMode(s,sid,rawMode);
   ctx.emit('chat:mode-changed',{session_id:sid,mode});
   s.composerControl?.sync(s.sender.get(sid));
   return {session_id:sid,mode};
  },
  'chat:attach-object':(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const x=s.sender.get(b.session_id);
   if(p.session_id && !x._isInLineage(p.session_id)){
    const err=Object.assign(chatError('TURN_CONTEXT_SESSION_MISMATCH',words('对象属于其他会话，无法附带到当前会话','Object belongs to another session')),{status:403});
    recordTurnContextFailure(ctx,s,x.session_id,err);
    throw err;
   }
   const rawList=Array.isArray(p.objects)?p.objects:(p.object?[p.object]:(p.kind?[p]:[]));
   let added;
   try{added=attachComposerObjects(s,x,rawList);}
   catch(error){recordTurnContextFailure(ctx,s,x.session_id,error);throw error;}
   s.turnErrors.delete(x.session_id);
   s.composerControl?.sync(x);
   return {session_id:x.session_id,added,chip:added[0]||null,objects:visibleComposerObjects(ctx,s,x.session_id)};
  },
  'chat:remove-object':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const x=s.sender.get(b.session_id);
   const sid=x.session_id;
   const chipId=String(p.chip_id || p.id || p.dataset?.chipId || '').trim();
   if(!chipId)return {removed:false,objects:visibleComposerObjects(ctx,s,sid)};
   const visible=visibleComposerObjects(ctx,s,sid);
   const target=visible.find(o=>o.chip_id===chipId);
   const current=loadPersistedObjects(s,sid);
   const next=current.filter(o=>o.chip_id!==chipId);
   if(next.length!==current.length)savePersistedObjects(s,sid,next);
   if(target?.kind==='control_state'){
    let map=s.dismissedControls.get(sid);
    if(!map){map=new Map();s.dismissedControls.set(sid,map);}
    const port=resolveControlPort(ctx,s.genuiPort);
    const live=target.message_id&&target.block_id?port?.getBlockState?.(target.message_id,target.block_id,{session_id:sid}):null;
    const sig=JSON.stringify([live?.state_revision??target.state_revision??0,live?.draft_state??null]);
    map.set(target.ref_id,sig);
   }else if(target?.source_origin==='attachments' && typeof ctx.dispatch==='function'){
    await ctx.dispatch('unattach',{dataset:{key:target.ref_id}}).catch(()=>{});
   }
   s.turnErrors.delete(sid);
   s.composerControl?.sync(x);
   return {removed:Boolean(target),chip_id:chipId,objects:visibleComposerObjects(ctx,s,sid)};
  },
  'chat:clear-objects':(_,ctx)=>{
   const s=state(ctx),sid=activeSession(ctx);
   savePersistedObjects(s,sid,[]);
   s.turnErrors.delete(sid);
   s.composerControl?.sync(s.sender.get(sid));
   return {session_id:sid,objects:visibleComposerObjects(ctx,s,sid)};
  },
  'chat:dismiss-error':(_,ctx)=>{
   const s=state(ctx),sid=activeBindingSessionId(ctx);
   if(sid)s.turnErrors.delete(sid);
   s.composerControl?.sync(sid?s.sender.get(sid):null);
   return {dismissed:true};
  },
  'chat:build-turn-context':async(p={},ctx)=>{
   const s=state(ctx),view=p.view || getView(ctx),b=s.bindings.get(view);
   if(!b)throw chatError('SESSION_REQUIRED',words('请先选择或创建真实会话','Create or select a session first'));
   const x=s.sender.get(b.session_id);
   const visible=visibleComposerObjects(ctx,s,x.session_id);
   const extra=Array.isArray(p.objects)?p.objects:[];
   const built=await buildTurnContext({
    ctx,
    session:x,
    session_id:p.session_id || x.session_id,
    branch_path:p.branch_path || x.active_branch_id || 'main',
    mode:p.turn_mode || p.mode || getTurnMode(s,x.session_id),
    request_key:p.request_key || null,
    objects:[...visible,...extra],
    origin:p.origin || null,
    port:s.genuiPort,
    flushControls:p.flush_controls!==false,
    strictObjects:true,
   });
   return snapshotTurnContext(built);
  },
  'chat:recover':async(_,ctx)=>{
   const s=state(ctx),b=s.bindings.get(getView(ctx));
   if(!b)throw chatError('SESSION_REQUIRED',words('尚未绑定会话','No session selected'));
   const x=await s.sender.recover(b.session_id);
   s.turnErrors.delete(x.session_id);
   await s.queue.sync(b.session_id).catch(()=>{});
   project(ctx,x);
   if(s.queue.canSessionAcceptNext(x) && x.status!=='failed'){
    await drainSessionQueue(ctx,s,b.session_id,{awaitFirstStart:true});
   }
   return x;
  },
  'chat:restore-selection':(_,ctx)=>restoreSelection(ctx),
  'chat:open':async(p,ctx)=>{
   const s=state(ctx),sid=p.session_id || p.id;
   const view=p.view || (s.profileMode && s.sessionList.find(row=>row.id===sid)?.bot_id);
   if(!view)return selectConversation(ctx,sid);
   const generation=p.background?s.selectionGeneration:explicitSelection(ctx);
   const x=await bind(ctx,view,sid,null,generation);if(!x)return null;
   if(!p.background && !publishView(ctx,view,generation))return null;
   project(ctx,x,true);return x;
  },
  'chat:new':async(p,ctx)=>{const s=state(ctx);if(s.profileMode)return ctx.dispatch('profiles:new',p);const generation=explicitSelection(ctx);const r=await s.sender.api.create({});s.sessionList.push({...r.session,conversation_kind:'ordinary'});if(!selectionCurrent(s,generation))return r;const x=await bind(ctx,'mimi',r.session.id,null,generation);if(x && publishView(ctx,'mimi',generation))project(ctx,x,true);return r;},
  'chat:sessions':async(p,ctx)=>{
   const s=state(ctx);if(s.mappingStatus!=='ready'){try{await ctx.dispatch('groups:refresh');}catch(error){ctx.ui.toast(error.message);}}const list=await s.sender.api.list();s.sessionList=list.data || [];
   const el=p.element || ctx.root.querySelector('[data-act="mention-menu"]');
   ctx.prototype.call('openMenu',el,`<h6>${words('会话','Sessions')}</h6>`+s.sessionList.map(x=>`<button role="menuitem" data-act="chat:open" data-id="${esc(x.id)}">${esc([...s.groups.values()].find(item=>item.session_id===x.id)?.name || x.title || x.id)}</button>`).join('')+(s.mappingStatus!=='ready'?`<button data-act="groups:refresh">${words('重试群与侧聊读取','Retry group and side chat history')}</button>`:'')+`<button data-act="chat:new">${words('新会话','New session')}</button>`);
  },
  'chat:handoff':async(p={},ctx)=>{
   const sourceSid=p.source_session_id || activeBindingSessionId(ctx);
   if(!sourceSid)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
   const res=await ctx.http(`${CHAT_BASE}/handoffs`,{method:'POST',body:{...p,source_session_id:sourceSid}});
   ctx.emit('chat:handoff-sent',res);
   return res;
  },
  'chat:inbox':async(p={},ctx)=>{
   const s=state(ctx), sid=p.session_id || activeBindingSessionId(ctx);
   if(!sid)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
   const q=new URLSearchParams();
   if(p.window_id)q.set('window_id',p.window_id);
   if(p.group_id)q.set('group_id',p.group_id);
   const suffix=q.toString()?`?${q.toString()}`:'';
   const res=await ctx.http(`${CHAT_BASE}/sessions/${encodeURIComponent(sid)}/inbox${suffix}`);
   s.handoffInbox.set(sid,Array.isArray(res?.items)?res.items:[]);
   const flags=s.windowFlags.get(sid)||{};
   const count=(flags.muted||flags.dnd)?0:(res?.unread_count??0);
   s.unreadCounts.set(sid,count);
   ctx.emit('chat:inbox-synced',{session_id:sid,items:s.handoffInbox.get(sid),unread_count:count});
   ctx.emit('chat:unread-changed',{session_id:sid,unread_count:count});
   return res;
  },
  'chat:mark-read':async(p={},ctx)=>{
   const s=state(ctx), sid=p.session_id || activeBindingSessionId(ctx);
   if(!sid)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
   s.unreadCounts.set(sid,0);
   ctx.emit('chat:unread-changed',{session_id:sid,unread_count:0});
   if(p.remote===false)return {session_id:sid,unread_count:0};
   return ctx.http(`${CHAT_BASE}/sessions/${encodeURIComponent(sid)}/read`,{method:'POST',body:{...(p.window_id?{window_id:p.window_id}:{}),...(p.up_to_seq!=null?{up_to_seq:p.up_to_seq}:{})}});
  },
  'chat:window-flags':async(p={},ctx)=>{
   const s=state(ctx), sid=p.session_id || activeBindingSessionId(ctx), wid=p.window_id || sid;
   if(!wid)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
   const body={};
   for(const k of ['muted','dnd','stop_forwarding','steer_supported']){
    if(p[k]!==undefined)body[k]=p[k];
   }
   const prev=s.windowFlags.get(sid)||{};
   const next={...prev,...body};
   if(sid)s.windowFlags.set(sid,next);
   ctx.emit('chat:window-flags-changed',{session_id:sid,window_id:wid,flags:next});
   if(p.remote===false)return {window:{window_id:wid,...next}};
   return ctx.http(`${CHAT_BASE}/windows/${encodeURIComponent(wid)}/flags`,{method:'PATCH',body});
  },
  'chat:revise-requirement':async(p={},ctx)=>{
   const sid=p.source_session_id || activeBindingSessionId(ctx);
   if(!sid)throw chatError('SESSION_REQUIRED',words('请先选择真实会话','Select a session first'));
   const res=await ctx.http(`${CHAT_BASE}/requirements/revise`,{method:'POST',body:{...p,source_session_id:sid}});
   ctx.emit('chat:requirement-revised',res);
   return res;
  },
  'chat:jump-source':async(p={},ctx)=>{
   const jump=p.source_jump || p;
   const targetSid=jump.source_session_id || jump.session_id;
   if(!targetSid)throw chatError('SESSION_REQUIRED',words('缺少来源会话标识','Source session_id is required'));
   const s=state(ctx);
   const view=jump.source_group_id || (s.profileMode && s.sessionList.find(row=>row.id===targetSid)?.bot_id);
   let opened;
   if(view){
    const generation=explicitSelection(ctx);
    const x=await bind(ctx,view,targetSid,null,generation);
    if(x && publishView(ctx,view,generation))project(ctx,x,true);
    opened=x;
   }else{
    opened=await selectConversation(ctx,targetSid);
   }
   ctx.emit('chat:source-jumped',{
    source_session_id:targetSid,
    source_group_id:jump.source_group_id||null,
    source_window_id:jump.source_window_id||null,
    source_message_id:jump.source_message_id||null,
   });
   return opened;
  }
 }
};
