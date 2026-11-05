import {language} from '../shared/i18n.js';
const meetingText=(doc,zh,en)=>{let lang;try{lang=doc?.documentElement?.lang ? language(doc) : doc?.defaultView?.localStorage?.getItem('mimi.language');}catch{}return lang==='en'?en:zh;};
// A viewer owns its URL and server capability for one selection lifetime.
export function createOriginalViewer(root, port) {
  const win=root.ownerDocument.defaultView; let generation=0, active=null, objectURL=null, disposed=false;
  const doc=root.ownerDocument;let viewCopy=null;
  const refreshCopy=()=>{if(!viewCopy)return;const {label,close,frame,page,table,row,column}=viewCopy;label.textContent=meetingText(doc,`原文：第 ${page} 页 / 表 ${table} / 行 ${row} / 列 ${column}`,`Source: page ${page} / table ${table} / row ${row} / column ${column}`);close.textContent=meetingText(doc,'关闭原文','Close source');frame.title=meetingText(doc,'财务原文 PDF','Financial source PDF');};
  doc.addEventListener?.('mimi:language',refreshCopy);
  const released=new Set();
  const release = id => { if (id && !released.has(id)) { released.add(id); void Promise.resolve().then(()=>port.close(id)).catch(()=>{}); } };
  function clear() { generation++;viewCopy=null; if (objectURL) { win.URL.revokeObjectURL(objectURL); objectURL=null; } root.replaceChildren(); const id=active; active=null; release(id); }
  async function open(cell) {
    if (disposed) throw Error('原文查看器已关闭');
    clear(); const token=generation; let id;
    try {
      const {document_id,revision,page,table,row,column}=cell;
      const info=await port.open({document_id,revision,citation:{page,table,row,column}}); id=info?.viewer_id;
      if (disposed || token!==generation) { release(id); throw Error('原文请求已失效'); }
      if (!info || !/^[0-9a-f]{32}$/.test(id || '') || info.document_id!==document_id || info.revision!==revision || info.mime!=='application/pdf' || info.locator?.kind!=='page' || info.locator.page!==page || !Number.isSafeInteger(info.size) || info.size<1 || !/^[0-9a-f]{64}$/.test(info.sha256 || '')) throw Error('原文元数据无效');
      active=id; const chunks=[];
      for (let offset=0;offset<info.size;) {
        const length=Math.min(262144,info.size-offset), bytes=await port.read(id,offset,length);
        if (disposed || token!==generation) throw Error('原文请求已失效');
        if (!(bytes instanceof Uint8Array) || bytes.length<1 || bytes.length>length) throw Error('原文字节长度无效');
        chunks.push(bytes); offset+=bytes.length;
      }
      const blob=new win.Blob(chunks,{type:'application/pdf'});
      const digest=[...new Uint8Array(await win.crypto.subtle.digest('SHA-256',await blob.arrayBuffer()))].map(x=>x.toString(16).padStart(2,'0')).join('');
      if (disposed || token!==generation) throw Error('原文请求已失效');
      if (digest!==info.sha256) throw Error('原文字节校验失败');
      objectURL=win.URL.createObjectURL(blob);
      const label=root.ownerDocument.createElement('p');label.textContent=`原文：第 ${page} 页 / 表 ${table} / 行 ${row} / 列 ${column}`;
      const close=root.ownerDocument.createElement('button');close.type='button';close.textContent='关闭原文';close.addEventListener('click',clear);
      const frame=root.ownerDocument.createElement('iframe');frame.title='财务原文 PDF';frame.className='finance-original-viewer';frame.width='100%';frame.height='512';frame.src=objectURL+'#page='+page;
      viewCopy={label,close,frame,page,table,row,column};refreshCopy();
      root.replaceChildren(label,close,frame);
      return {version:'c-f/1.0',outcome:'success',reason:null,payload:{document_id,revision,page,table,row,column}};
    } catch (error) { if (id && active!==id) release(id); else if (token===generation) clear(); throw error; }
  }
  return {open,reset:clear,dispose(){if(disposed)return;disposed=true;doc.removeEventListener?.('mimi:language',refreshCopy);clear();}};
}

// The host supplies domain ports and identifiers explicitly. No endpoint is assumed.
export function mountEnterprise(ctx, id, config = {}) {
  const doc = ctx.root.ownerDocument;
  const container = doc.createElement('section');
  container.dataset.enterpriseFeature = id;
  const heading = doc.createElement('h2');
  const names={enterprise_finance:['企业财务','Enterprise finance'],enterprise_meetings:['企业会议','Enterprise meetings'],browser_runtime:['浏览器运行','Browser runtime']};
  const unavailableNames={'财务资料':'Financial materials','财报导入':'Financial report import','财务问答':'Financial Q&A','会议转录':'Meeting transcript','会议纪要':'Meeting minutes','浏览器服务':'Browser service'};
  const notices=[];
  const onLanguage=()=>{const title=names[id];if(title)heading.textContent=meetingText(doc,...title);for(const {node,name,error} of notices){const label=meetingText(doc,name,unavailableNames[name]||name);node.textContent=meetingText(doc,`${label}不可用`,`${label} unavailable`)+(error?.message ? ': '+error.message : '');}};
  onLanguage();doc.addEventListener?.('mimi:language',onLanguage);
  container.append(heading);
  (ctx.slots?.enterprise || ctx.root).append(container);
  const cleanups = [];
  let disposed = false;
  const unavailable = (name, error) => {
    const p = doc.createElement('p'); p.setAttribute('role', 'status');
    notices.push({node:p,name,error});onLanguage();
    container.append(p);
  };
  const area = () => { const node = doc.createElement('div'); container.append(node); return node; };
  const load = config.loader || (path => import(path));
  const mode = config.mode || (ctx.fixture ? 'fixture' : 'live');
  const mount = async (name, path, fn, port, invoke) => {
    if (disposed) return;
    if (!port) { unavailable(name); return; }
    const root = area();
    try {
      const module = path === null ? {mountBrowser: config.mountBrowser} : await load(path);
      if (disposed) return;
      if (typeof module[fn] !== 'function') throw Error('挂载函数缺失');
      const result = await invoke(module[fn], root);
      const cleanup = typeof result === 'function' ? result : result?.dispose?.bind(result);
      if (disposed) cleanup?.(); else if (cleanup) cleanups.push(cleanup);
    } catch (error) {
      root.remove();
      if (!disposed) unavailable(name, error);
      else if (ctx.emit) ctx.emit('shell:error', {action:'enterprise:cleanup', error});
      else throw error;
    }
  };
  const ready = (async () => { if (id === 'enterprise_finance') {
    let selectedRevision = config.revision || null, answerController, answerGate;
    let viewer, materialRoot, materialController, importController, answerRoot;
    if (config.original) { viewer=createOriginalViewer(area(),config.original); cleanups.push(()=>viewer.dispose()); }
    const sourcePort = port => {
      if (!port || !viewer) return port;
      const wrapped = {...port};
      Object.defineProperty(wrapped, 'openSource', {get: () => config.original.available === false ? undefined : cell => viewer.open(cell)});
      return wrapped;
    };
    const materialPort = sourcePort(config.materials), answerPort = sourcePort(config.answers);
    if (config.original?.subscribe) {
      const unsubscribe = config.original.subscribe(available => {
        if (!available) viewer.reset();
        if (materialRoot) {
          for (const button of materialRoot.querySelectorAll('.finance-cell button')) if (button.dataset?.financeOperation === 'original_open' || button.textContent === '打开原文位置') { const allowed=!config.permissions || config.permissions.original_open===true;button.disabled=!available || !allowed; button.title=!allowed ? '当前身份未获授权' : available ? '' : '原文服务未配置'; }
          for (const note of materialRoot.querySelectorAll('p')) if (note.hasAttribute?.('data-finance-source-unavailable') || note.textContent === '原文服务未配置') note.hidden=available;
        }
        if (answerRoot) for (const button of answerRoot.querySelectorAll('[data-finance-source]')) { const allowed=!config.permissions || config.permissions.original_open===true;button.disabled=!available || !allowed; button.title=!allowed ? '当前身份未获授权' : available ? '' : '原文服务未配置'; }
      });
      cleanups.push(unsubscribe);
    }
    const onSelection = item => { viewer?.reset(); if (config.followSelection || config.intentScope || config.recoveryScope) { selectedRevision = item?.revision || null; answerController?.setRevision(selectedRevision); if (answerGate) answerGate.disabled=!selectedRevision; } config.onSelection?.(item); };
    await mount('财务资料', '../features/enterprise_finance/materials.js', 'mountMaterials', materialPort, (fn, root) => { materialRoot=root; materialController=fn(root, {mode, api:materialPort, operationStore:config.operationStore, operationScope:config.operationScope, recoveryScope:config.recoveryScope, intentScope:config.intentScope, profile:config.uploadImport?.scope?.profile, onSelection, onReauthorize:(request,selection)=>{if(!importController?.reauthorize)throw Error('导入服务未配置');importController.reauthorize(request,selection);}}); return materialController; });
    if (config.uploadImport) await mount('财报导入', '../features/enterprise_finance/upload_import.js', 'mountUploadImport', config.uploadImport, (fn, root) => { importController=fn(root, {...config.uploadImport, refresh:async (receipt,selection)=>{if(disposed||typeof materialController?.refresh!=='function')throw Error('资料列表不可用');const rows=await materialController.refresh();if(disposed||!Array.isArray(rows))throw Error('资料列表不可用');const item=rows.find(x=>x.document_id===receipt?.document_id&&x.revision===receipt?.revision);if(item&&!item.reauthorize&&selection?.document_id===item.document_id&&selection?.revision===item.revision)await materialController.open(item);return rows;}});return importController; });
    await mount('财务问答', '../features/enterprise_finance/answers.js', 'mountAnswers', answerPort && config.newKey, (fn, root) => { const target=(config.intentScope || config.recoveryScope) ? doc.createElement('fieldset') : root; if (target!==root) { target.disabled=!selectedRevision; target.setAttribute('style','border:0;margin:0;padding:0;min-width:0'); root.append(target); answerGate=target; } answerRoot=target; answerController = fn(target, answerPort, {revision:selectedRevision, newKey:config.newKey}); return answerController; });
  } else if (id === 'enterprise_meetings') {
    await mount('会议转录', '../features/enterprise_meetings/transcripts.js', 'mountTranscripts', config.transcripts && config.audio && config.version && config.transcriptId, (fn, root) => fn({root, audio:config.audio, port:config.transcripts, version:config.version, mode, transcriptId:config.transcriptId, onRevision:config.onRevision,permissions:config.permissions}));
    if(config.loadMeetingRecovery){
      const recoveryRoot=area();
      let recoveryOptions,adopted=false;
      try{
        const options=recoveryOptions=await config.loadMeetingRecovery();
        const module=await load('../features/enterprise_meetings/actions.js');
        if(disposed)return;
        const recovery=module.mountMeetingActions(recoveryRoot,options);cleanups.push(()=>recovery.dispose());adopted=true;
      }catch(error){if(!disposed)unavailable(meetingText(doc,'回执恢复','Receipt recovery'),error);}finally{if(!adopted)recoveryOptions?.recoveryStore?.close?.();}
    }
    if (config.loadMeetingActions) {
      const root = area(), button = doc.createElement('button'), status = doc.createElement('p'), content = doc.createElement('div');
      button.type = 'button'; button.textContent = meetingText(doc,'加载会议纪要','Generate meeting minutes');button.disabled=config.permissions?.get_minutes!==true || config.permissions?.load_transcript!==true; status.setAttribute('role', 'status'); root.append(button, status, content);
      let current, generation = 0;
      cleanups.push(() => { generation++; current?.dispose?.(); });
      const onGenerate = async () => {
        if(disposed)return;
        const token = ++generation; button.disabled = true; status.textContent = meetingText(doc,'正在生成纪要…','Generating minutes…');
        let actionOptions,adopted=false;
        try {
          const options = actionOptions = await config.loadMeetingActions();
          const module = await load('../features/enterprise_meetings/actions.js');
          if (disposed || token !== generation) return;
          current?.dispose?.(); content.replaceChildren();
          current = await module.mountMeetingActions(content, options);adopted=true;
          if (disposed || token !== generation) { current?.dispose?.(); current = null; return; }
          status.textContent = meetingText(doc,'纪要已加载','Minutes loaded');
        } catch (error) { if (!disposed && token === generation) status.textContent = `${meetingText(doc,'会议纪要不可用：','Meeting minutes unavailable: ')}${error.message}`; }
        finally { if(!adopted)actionOptions?.recoveryStore?.close?.();if (!disposed && token === generation) button.disabled = config.permissions?.get_minutes!==true || config.permissions?.load_transcript!==true; }
      };
      button.addEventListener('click',onGenerate);cleanups.push(()=>button.removeEventListener?.('click',onGenerate));
    } else await mount('会议纪要', '../features/enterprise_meetings/actions.js', 'mountMeetingActions', config.actions && config.transcript && config.minutes, (fn, root) => fn(root, {transcript:config.transcript, minutes:config.minutes, port:config.actions, newId:config.newId, scope:config.scope, recoveryStore:config.recoveryStore}));
  } else if (id === 'browser_runtime') {
    if (!config.browser || typeof config.mountBrowser !== 'function') unavailable('浏览器服务');
    else await mount('浏览器服务', null, 'mountBrowser', config.browser,
      (fn, root) => fn(root, {port: config.browser, mode}));
  } })();
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    doc.removeEventListener?.('mimi:language',onLanguage);
    const errors = [];
    for (const cleanup of cleanups.reverse()) {
      try { cleanup(); } catch (error) { errors.push(error); }
    }
    container.remove();
    if (errors.length) throw new AggregateError(errors, 'Enterprise cleanup failed');
  };
  if(id==='enterprise_finance' && config.permissions){
    const apply=()=>{for(const el of container.querySelectorAll('button')){
      const text=el.textContent.trim();const operation=el.dataset?.financeOperation || (text==='提交修订'?'revise':el.matches('[data-finance-export]')?'export':el.matches('[data-finance-source]')?'original_open':el.closest('[data-finance-question]')?'answer':text==='打开原文位置'?'original_open':null);
      if(operation && config.permissions[operation]!==true && !el.disabled){el.disabled=true;el.title='当前身份未获授权';}
    }};
    const Observer=doc.defaultView?.MutationObserver;if(Observer){const observer=new Observer(apply);observer.observe(container,{childList:true,subtree:true});cleanups.push(()=>observer.disconnect());}
    void ready.then(()=>{if(!disposed)apply();});
  }
  dispose.ready = ready;
  return dispose;
}

// Meeting action consumers take payloads, while the HTTP routes return C-M envelopes.
export function meetingPayload(result) {
  if (!result || Object.keys(result).sort().join() !== 'outcome,payload,reason,version' || result.version !== 'c-m/1.0' || !['success','denial','failure','unknown','conflict'].includes(result.outcome)) throw Error('invalid_meeting_result');
  if (result.outcome === 'success' && result.reason === null) return result.payload;
  if (result.outcome !== 'success' && result.payload === null && typeof result.reason === 'string' && result.reason.trim()) throw Object.assign(Error(result.reason), {outcome:result.outcome});
  throw Error('invalid_meeting_result');
}

export function createMeetingActionPorts(post, invoke) {
  const call = (operation, route, request) => invoke(operation, async () => meetingPayload(await post('enterprise_meetings', route, request)))();
  // The meeting adapter validates and returns flat receipts, unlike minutes.
  const receipt = (operation, route, request) => invoke(operation, async () => {
    const value = await post('enterprise_meetings', route, request);
    if (value === null && operation !== 'confirm_action') return null;
    if (!value || Object.keys(value).sort().join() !== 'idempotency_key,receipt_id,status,task_id'
        || !['created', 'unknown'].includes(value.status)
        || !['receipt_id', 'idempotency_key'].every(k => typeof value[k] === 'string' && value[k].trim() && value[k] === value[k].trim())
        || (value.status === 'created' ? typeof value.task_id !== 'string' || !value.task_id.trim() : value.task_id !== null)
        || (request.idempotency_key && request.idempotency_key !== value.idempotency_key)
        || (request.receipt_id && request.receipt_id !== value.receipt_id)) throw Error('invalid_meeting_receipt');
    return value;
  })();
  return {
    minutes: request => call('get_minutes', 'minutes', request),
    actions: {
      createTask: request => receipt('confirm_action', 'confirm', request),
      readReceipt: receipt_id => receipt('receipt', 'receipt', {receipt_id}),
      findReceiptByKey: idempotency_key => receipt('receipt_by_key', 'receipt-by-key', {idempotency_key}),
    },
  };
}

export function createMeetingActionsLoader({transcriptId, transcripts, ports, scope, openStore, permissions}) {
  return async () => {
    const transcript=meetingPayload(await transcripts.load({transcript_id:transcriptId}));
    if (!transcript || transcript.transcript_id !== transcriptId || !Number.isSafeInteger(transcript.revision) || transcript.revision < 1) throw Error('invalid_transcript');
    const data=await ports.minutes({transcript_id:transcriptId,revision:transcript.revision});
    const selected=data?.transcript;
    if (!selected || selected.transcript_id !== transcript.transcript_id || selected.revision !== transcript.revision || !Array.isArray(selected.segments) || !Array.isArray(transcript.segments) || selected.segments.length !== transcript.segments.length || selected.segments.some((s,i) => s.text !== transcript.segments[i].text || s.start_ms !== transcript.segments[i].start_ms || s.end_ms !== transcript.segments[i].end_ms) || !Array.isArray(data.sections?.actions)) throw Error('invalid_minutes');
    return {transcript:selected,minutes:data.sections.actions,port:ports.actions,recoveryStore:await openStore(),scope,canConfirm:permissions ? permissions.confirm_action===true : true,canRecover:permissions ? permissions.receipt===true||permissions.receipt_by_key===true : true,preferKeyReceipt:permissions ? permissions.receipt!==true : false};
  };
}
export function enterpriseFeature(id, config) {
  return {id, mount: ctx => {
    let disposed = false;
    let current = mountEnterprise(ctx, id, config || {});
    let processing = false;
    const pending = [];
    // The existing runtime exposes events to registered features and producers.
    // A producer emits {id, config} after registration; no endpoint is implied.
    const off = ctx.on?.('enterprise:configure', detail => {
      if (disposed || detail?.id !== id || !detail.config) return;
      pending.push(detail.config);
      if (processing) return;
      processing = true;
      try {
        while (!disposed && pending.length) {
          const next = pending.shift();
          const previous = current;
          current = null;
          try { previous?.(); } catch (error) {
            if (ctx.emit) ctx.emit('shell:error', {action:'enterprise:configure', error});
            else throw error;
          }
          if (disposed) break;
          const mounted = mountEnterprise(ctx, id, next);
          if (disposed) mounted(); else current = mounted;
        }
      } finally { processing = false; }
    });
    const cleanup = () => {
      if (disposed) return;
      disposed = true;
      pending.length = 0;
      const previous = current;
      current = null;
      try { off?.(); } finally { previous?.(); }
    };
    cleanup.ready = current.ready;
    return cleanup;
  }};
}

export {createEnterpriseSurface} from './enterprise-surface.js';

// Comparison is useful only when the host publishes a fenced generation.
export function sameEnterpriseScope(a, b) {
  return Number.isSafeInteger(a?.generation) && a.generation > 0 &&
    Number.isSafeInteger(b?.generation) && b.generation > 0 &&
    ['customer_id','principal_id','session_id','generation'].every(k => a[k] === b[k]);
}

export function createMeetingAudioBinding({audio,api,verify,isCurrent,onStatus=()=>{}}) {
 let epoch=0,disposed=false,selected=null,available=false,busy=false,handle=null;
 const live=t=>!disposed&&t===epoch&&isCurrent();
 const release=h=>{if(h)void api.release({handle:h}).catch(()=>{});};
 function clear(releaseNow=true){audio.pause?.();audio.removeAttribute('src');audio.load?.();const old=handle;handle=null;if(releaseNow)release(old);return old;}
 async function checked(t){if(!live(t))throw Error('会议音频身份已失效');await verify();if(!live(t))throw Error('会议音频身份已失效');}
 const exact=(v,k)=>v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).sort().join()===k.slice().sort().join();
 function setRevision(transcript_id,revision){
  if(selected && selected.transcript_id===transcript_id && selected.revision===revision && !disposed && isCurrent()) return;
  const token=++epoch;available=false;busy=false;selected=null;clear();onStatus('unconfigured');
  if(disposed||!isCurrent()||typeof transcript_id!=='string'||!transcript_id.trim()||!Number.isSafeInteger(revision)||revision<1)return;
  selected={transcript_id,revision};const req={...selected};
  void (async()=>{try{await checked(token);const v=await api.status(req);await checked(token);if(!exact(v,['version','transcript_id','revision','availability'])||v.version!=='meeting-audio/1'||v.transcript_id!==req.transcript_id||v.revision!==req.revision||!['available','unconfigured'].includes(v.availability))throw Error('会议音频状态无效');available=v.availability==='available';onStatus(v.availability)}catch{if(live(token)){available=false;onStatus('unconfigured')}}})();
 }
 async function open(){
  if(!selected||!available||disposed||busy)throw Error('会议录音未配置或正在加载');const token=epoch,req={...selected};busy=true;onStatus('loading');let received=null;
  try{await checked(token);const previous=clear(false);if(previous){try{await api.release({handle:previous});}catch(error){if(error?.status!==410)throw error;}await checked(token);}const v=await api.open(req);received=v?.handle;await checked(token);
   if(!exact(v,['version','transcript_id','revision','handle','mime','total_bytes','sha256','resource'])||v.version!=='meeting-audio/1'||v.transcript_id!==req.transcript_id||v.revision!==req.revision||!/^[0-9a-f]{32}$/.test(v.handle)||!['audio/wav','audio/mpeg','audio/ogg','audio/webm','audio/mp4'].includes(v.mime)||!Number.isSafeInteger(v.total_bytes)||v.total_bytes<1||!/^[0-9a-f]{64}$/.test(v.sha256)||v.resource!==`/api/features/enterprise_meetings/audio/stream?handle=${v.handle}`)throw Error('会议音频回执无效');
   clear();handle=v.handle;received=null;audio.src=v.resource;onStatus('ready');
  }catch(error){if(received&&received!==handle&&/^[0-9a-f]{32}$/.test(received))release(received);if(!live(token))return;available=false;clear();onStatus('unconfigured');throw error}finally{if(token===epoch)busy=false}
 }
 return {setRevision,open,dispose(){if(disposed)return;disposed=true;epoch++;selected=null;available=false;clear();onStatus('unconfigured')}};
}

// Default host producer. All authority comes from the authenticated context and
// feature routes; a caller's explicit enterprise configuration takes precedence.
export function startEnterpriseProducer(ctx, {domains = ['enterprise_finance']} = {}) {
  const legacy=startLegacyEnterpriseProducer(ctx,{domains});
  if (domains.length !== 1 || domains[0] !== 'enterprise_meetings') return legacy;
  let disposed=false, cleanup;
  void Promise.resolve().then(()=>ctx.http('/api/features/enterprise_meetings/workspace')).then(async value=>{
    if(disposed || value?.available!==true)return;
    const module=await import('../features/enterprise_meetings/workspace.js');
    if(disposed)return;
    legacy(); cleanup=module.mountMeetingWorkspace(ctx, value);
  }).catch(()=>{});
  return ()=>{disposed=true;cleanup?.();legacy();};
}

function startLegacyEnterpriseProducer(ctx, {domains = ['enterprise_finance']} = {}) {
  const demanded = new Set(domains);
  const meetingSubject={principal:ctx.auth?.principal,profile:ctx.auth?.profile};
  const doc = ctx.root.ownerDocument, panel = doc.createElement('section');
  panel.dataset.enterpriseProducer = '';
  const status = doc.createElement('p'); status.setAttribute('role','status');
  status.textContent = '企业服务连接中…'; panel.append(status); (ctx.slots?.enterprise || ctx.root).append(panel);
  const controller = new AbortController(), configured = new Set(), operationScope = {};
  let disposed = false, ownEvent = false, watch = null, meetingAudio = null, retryTimer = null, renewalTimer = null, startupRetries = 0;
  const localeUpdates=new Set();const onLocale=()=>{for(const update of localeUpdates)update();};doc.addEventListener?.('mimi:language',onLocale);
  const off = ctx.on('enterprise:configure', detail => { if (!ownEvent && detail?.id) configured.add(detail.id); });
  const emit = (id, config) => {
    if (disposed || configured.has(id)) return;
    ownEvent = true;
    try { ctx.emit('enterprise:configure', {id, config}); } finally { ownEvent = false; }
  };
  const post = (base, action, body) => ctx.http(`/api/features/${base}/${action}`, {method:'POST', body, ...(['revision','revision/status','import/status','load','receipt','receipt-by-key','audio/status'].includes(action) ? {signal:controller.signal} : {})});
  const releaseWatch = () => { meetingAudio?.dispose(); const closing = watch; watch = null; if (closing) void ctx.http('/api/features/enterprise_access/watch/close', {method:'POST', body:closing, keepalive:true}).catch(() => {}); };
  const work = async () => {
    let starting = true;
    try {
      let access;
      try { access = await ctx.http('/api/features/enterprise_access/context', {signal:controller.signal}); }
      catch (error) {
        if (ctx.fixture || !demanded.has('enterprise_finance') || error?.status !== 403) throw error;
        const storage = doc.defaultView.localStorage;
        const slot = 'mimi-finance-activation:' + JSON.stringify([ctx.auth?.principal,ctx.auth?.profile]);
        let key = storage.getItem(slot);
        if (!key) { key = crypto.randomUUID(); storage.setItem(slot,key); }
        await ctx.http('/api/features/enterprise_access/activate',{method:'POST',body:{request_key:key}});
        access = await ctx.http('/api/features/enterprise_access/context', {signal:controller.signal});
      }
      if (!ctx.fixture && demanded.has('enterprise_finance')) {
        if (renewalTimer !== null) clearTimeout(renewalTimer);
        renewalTimer = setTimeout(async () => {
          if (disposed) return;
          try {
            const slot = 'mimi-finance-activation:' + JSON.stringify([ctx.auth?.principal,ctx.auth?.profile]);
            const key = doc.defaultView.localStorage.getItem(slot);
            if (!key) throw Error('finance activation missing');
            await ctx.http('/api/features/enterprise_access/activate',{method:'POST',body:{request_key:key}});
          } catch (error) { if (!disposed) status.textContent = `企业上下文不可用：${error.message}`; }
        }, 240000);
      }
      if (disposed) return;
      const states = ['available','unconfigured','paused','retired','failed'];
      if (access?.version !== 'enterprise-context/1' || !['session_id','customer_id','principal_id'].every(k => typeof access[k] === 'string' && access[k].trim() && access[k] === access[k].trim()) || !access.capabilities || !['finance','meetings','browser'].every(k => states.includes(access.capabilities[k]))) throw Error('企业上下文格式无效');
      const operations = access.operations;
      const allowedOps=new Set(['list_materials','get_revision','revise','revise_cell','answer','export','load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key','original_open','original_read','original_release','revision_status','revision_resume','import_prepare','import_approve_read','import_approve_processing','import_commit','import_status']);
      if (operations !== undefined && (!operations || typeof operations !== 'object' || Array.isArray(operations) || Object.entries(operations).some(([k,v]) => !allowedOps.has(k) || !states.includes(v)))) throw Error('企业操作状态格式无效');
      if (access.generation !== undefined && (!Number.isSafeInteger(access.generation) || access.generation < 1)) throw Error('企业代际格式无效');
      if (access.watch_available !== undefined && typeof access.watch_available !== 'boolean') throw Error('企业观察状态格式无效');
      if (access.watch_available === true) {
        const first = await ctx.http('/api/features/enterprise_access/watch/open', {method:'POST', body:{}, signal:AbortSignal.timeout(10000), settleAfterRetirement:true});
        if (first && typeof first.watch_id === 'string' && /^[0-9a-f]{32}$/.test(first.watch_id) && typeof first.stream_epoch === 'string' && first.stream_epoch.trim()) watch = {watch_id:first.watch_id, stream_epoch:first.stream_epoch, sequence:0};
        if (disposed) { releaseWatch(); return; }
        if (!first || Object.keys(first).sort().join() !== 'context,sequence,stream_epoch,type,version,watch_id' || first.version !== 'enterprise-watch/1' || first.type !== 'snapshot' || first.sequence !== 0 || typeof first.watch_id !== 'string' || !/^[0-9a-f]{32}$/.test(first.watch_id) || typeof first.stream_epoch !== 'string' || !first.stream_epoch.trim() || first.stream_epoch.length > 128 || (!sameEnterpriseScope(access, first.context) || JSON.stringify(access.permissions)!==JSON.stringify(first.context.permissions))) throw Error('企业观察快照无效');
        const currentWatch = watch;
        const loop = async () => {
          try {
            while (!disposed && watch === currentWatch) {
              const frame = await ctx.http('/api/features/enterprise_access/watch/poll', {method:'POST', body:currentWatch, signal:controller.signal});
              if (disposed || watch !== currentWatch) return;
              const pending = frame && Object.keys(frame).sort().join() === 'sequence,stream_epoch,type,version' && frame.type === 'pending' && frame.sequence === 0;
              const terminal = frame && Object.keys(frame).sort().join() === 'reason,sequence,stream_epoch,type,version' && frame.type === 'invalidate' && frame.sequence === 1 && ['binding_changed','authority_changed','revoked','expired','source_eof','stopped','server_closing','overflow'].includes(frame.reason);
              if (frame?.version !== 'enterprise-watch/1' || frame.stream_epoch !== currentWatch.stream_epoch || (!pending && !terminal)) throw Error('企业观察帧无效');
              if (terminal) { releaseWatch(); ctx.emit('enterprise:scope-changed', {}); return; }
            }
          } catch (error) {
            if (!disposed && watch === currentWatch) { releaseWatch(); ctx.emit('enterprise:scope-changed', {}); }
          }
        };
        void loop();
      }
      starting = false;
      const meetings=access.permissions?.meetings;
      const meetingNames=new Set(['load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key','asr_archive_commit']);
      if(meetings!==undefined && (!meetings || Array.isArray(meetings) || typeof meetings!=='object' || Object.entries(meetings).some(([k,v])=>!meetingNames.has(k)||typeof v!=='boolean')))throw Error(meetingText(doc,'会议权限格式无效','Invalid meeting permissions'));
      const finance=access.permissions?.finance;
      if(finance!==undefined && (!finance || Array.isArray(finance) || typeof finance!=='object' || Object.entries(finance).some(([k,v])=>!k || typeof v!=='boolean')))throw Error('财务权限格式无效');
      const financeNames=new Set(['list_materials','get_revision','revise','revise_cell','answer','export','original_open','original_read','original_release','revision_status','revision_resume','import_prepare','import_approve_read','import_approve_processing','import_commit','import_status']);
      const opState = name => meetingNames.has(name) && meetings?.[name]!==true ? 'denied' : financeNames.has(name) && finance?.[name==='revise_cell'?'revise':name]!==true ? 'denied' : (operations === undefined ? 'available' : (operations[name] ?? 'unknown'));
      let invalidated = false;
      const verifyScope = async () => {
        if(demanded.has('enterprise_meetings') && (ctx.auth?.principal!==meetingSubject.principal || ctx.auth?.profile!==meetingSubject.profile)){if(!disposed&&!invalidated){invalidated=true;ctx.emit('enterprise:scope-changed',{});}throw Error(meetingText(doc,'会议身份已改变','Meeting identity changed'));}
        if (access.generation === undefined) return; // legacy host cannot prove generation fencing
        let fresh;
        try { fresh = await ctx.http('/api/features/enterprise_access/context', {signal:controller.signal}); }
        catch (error) { if (!disposed && !invalidated) { invalidated = true; ctx.emit('enterprise:scope-changed', {}); } throw error; }
        if (disposed || !sameEnterpriseScope(access, fresh)) {
          if (!disposed && !invalidated) { invalidated = true; ctx.emit('enterprise:scope-changed', {}); }
          throw Error('企业身份已改变');
        }
        if (JSON.stringify(access.permissions)!==JSON.stringify(fresh.permissions)) {
          if(!invalidated){invalidated=true;ctx.emit('enterprise:scope-changed',{});}throw Error('财务权限已改变');
        }
        return fresh;
      };
      const invoke = (name, call) => async (...args) => {
        const state = opState(name);
        if ((name==='revision_status' || name==='revision_resume') && (!watch || invalidated)) throw Error('企业观察已失效');
        if (state !== 'available') throw Error(`${name}: ${state}`);
        await verifyScope();
        if (disposed) throw Error('企业身份已改变');
        const value = await call(...args);
        // A server-committed confirmation remains a receipt even after view retirement.
        // Retire live stale consumers before returning it for old-scope durable storage.
        if(name==='confirm_action'){if(!disposed){try{await verifyScope();}catch{}}return value;}
        await verifyScope();
        if (disposed || ((name==='revision_status' || name==='revision_resume') && !watch)) throw Error('企业身份已改变');
        return value;
      };
      const operationNote = (label, names) => {
        if (operations === undefined) return;
        const note = doc.createElement('p'); note.setAttribute('role','status');
        note.textContent = label + '：' + names.map(([name, title]) => `${title} ${opState(name)}`).join(' · ');
        panel.append(note);
      };
      status.textContent = `企业服务：财务 ${access.capabilities.finance} · 会议 ${access.capabilities.meetings} · 浏览器 ${access.capabilities.browser}`;
      if (demanded.has('browser_runtime') && !configured.has('browser_runtime')) void (async () => {
        try {
          const [{createBrowserPort},{mountBrowser}]=await Promise.all([import('../shared/browser_runtime/port.js'),import('../shared/browser_runtime/preview.js')]);
          const port=createBrowserPort(ctx.http,access.session_id), context=await port.context();
          if (disposed || invalidated || (access.watch_available===true && !watch)) return;
          if (context.availability==='available') { await verifyScope(); if (disposed || invalidated || (access.watch_available===true && !watch)) return; emit('browser_runtime',{browser:port,mountBrowser}); }
          else { const note=doc.createElement('p');note.setAttribute('role','status');note.textContent=`浏览器服务：${context.availability}`;panel.append(note); }
        } catch { if (!disposed) { const note=doc.createElement('p');note.setAttribute('role','status');note.textContent='浏览器服务不可用';panel.append(note); } }
      })();
      if (access.generation === undefined || access.watch_available !== true) { const note = doc.createElement('p'); note.setAttribute('role','status'); note.textContent = '当前宿主未提供可信代际观察；身份切换隔离未验证'; panel.append(note); }
      operationNote('财务操作', [['list_materials','列表'],['get_revision','读取'],['revise','修订'],['answer','问答'],['export','导出']]);
      operationNote('会议操作', [['load_transcript','加载'],['save_transcript','保存'],['get_minutes','纪要'],['confirm_action','任务确认']]);
      if (demanded.has('enterprise_finance') && access.capabilities.finance === 'available' && !configured.has('enterprise_finance')) try {
        // Per-session namespace; tab storage is not a cross-tab lock.
        const storage = doc.defaultView.sessionStorage;
        const prefix = 'enterprise-finance:' + JSON.stringify([access.customer_id,access.principal_id,access.session_id,...(typeof ctx.auth?.profile==='string'?[ctx.auth.profile]:[])]) + ':';
        const operationStore = {getItem:k=>storage.getItem(prefix+k),setItem:(k,v)=>storage.setItem(prefix+k,v),removeItem:k=>storage.removeItem(prefix+k)};
        let selectionGeneration = 0;
        const intentScope = access.watch_available === true && watch !== null && Number.isSafeInteger(access.generation) && access.generation > 0 ? {customer:access.customer_id,principal:access.principal_id,session:access.session_id,generation:access.generation} : null;
        const recoveryAvailable = intentScope && operations && ['revision_status','revision_resume'].every(name=>operations[name]==='available');
        const recoveryScope = recoveryAvailable ? intentScope : null;
        const originalWatch = watch;
        // Attachment UI retains the boot identity. Never read a pending import
        // under another live profile, even when enterprise IDs are unchanged.
        const readImportProfile = async (retire=false) => {
          try {
            const context=await ctx.http('/api/context',{signal:controller.signal});
            const auth=context?.auth;
            if (!auth?.authenticated || typeof auth.profile!=='string' || !auth.profile.trim() || auth.profile!==auth.profile.trim() || auth.principal!==access.principal_id || auth.principal!==ctx.auth?.principal || auth.profile!==ctx.auth?.profile || !Array.isArray(auth.allowed_sessions) || !auth.allowed_sessions.includes(access.session_id)) throw Error('导入身份已改变');
            return auth.profile;
          } catch(error) {
            if(retire && !disposed && !invalidated){invalidated=true;ctx.emit('enterprise:scope-changed',{});}
            throw error;
          }
        };
        let importProfile=null;
        if(intentScope && typeof ctx.auth?.profile==='string' && ctx.auth?.principal===access.principal_id) try {await verifyScope();importProfile=await readImportProfile();await verifyScope();} catch { importProfile=null; }
        if (disposed || invalidated || (intentScope && (!watch || watch!==originalWatch))) return;
        const originalNames = ['original_open','original_read','original_release'];
        let originalAvailable = !!originalWatch && access.watch_available === true && !!operations && originalNames.every(name=>operations[name]==='available' && opState(name)==='available');
        const originalListeners = new Set(); let originalRefreshGeneration=0;
        const setOriginal = value => { if (originalAvailable !== value) { originalAvailable=value; for (const listener of originalListeners) listener(value); } };
        const refreshOriginal = async (selectionToken = selectionGeneration, forAnswer = false) => {
          const requestGeneration=++originalRefreshGeneration;
          try {
            const fresh=await verifyScope();
            if (disposed || invalidated || !originalWatch || watch !== originalWatch || selectionToken !== selectionGeneration || requestGeneration !== originalRefreshGeneration) { if (forAnswer) throw Error('企业观察已失效'); return false; }
            if (forAnswer && (fresh?.version !== 'enterprise-context/1' || fresh.watch_available !== true || fresh.capabilities?.finance !== 'available' || (fresh.operations !== undefined && (!fresh.operations || typeof fresh.operations !== 'object' || Array.isArray(fresh.operations) || fresh.operations.answer !== 'available' || !Object.entries(fresh.operations).every(([name,state])=>allowedOps.has(name) && states.includes(state)))))) throw Error('财务服务不可用');
            const available = fresh?.version === 'enterprise-context/1' && fresh.watch_available === true && fresh.capabilities?.finance === 'available' && fresh.operations && typeof fresh.operations === 'object' && !Array.isArray(fresh.operations) && Object.entries(fresh.operations).every(([name,state])=>allowedOps.has(name) && states.includes(state)) && originalNames.every(name=>fresh.operations[name]==='available');
            setOriginal(!!available); return !!available;
          } catch (error) { if (!disposed && selectionToken === selectionGeneration && requestGeneration === originalRefreshGeneration) setOriginal(false); if (forAnswer) throw error; return false; }
        };
        const originalCall = (call, discard) => async (...args) => {
          const token=selectionGeneration;
          if (!originalAvailable || !await refreshOriginal(token)) throw Error('原文服务不可用');
          let value;
          try { value=await call(...args); }
          catch (error) { if (!disposed && watch===originalWatch && token===selectionGeneration) { originalRefreshGeneration++; setOriginal(false); } throw error; }
          if (!await refreshOriginal(token)) { discard?.(value); throw Error('原文服务不可用'); }
          return value;
        };
        const original = originalWatch ? {
          get available() { return originalAvailable && !disposed && !invalidated && watch === originalWatch; },
          subscribe(listener) { originalListeners.add(listener); return () => originalListeners.delete(listener); },
          open:originalCall(r=>post('enterprise_finance','viewer/open',r), value=>{ if (/^[0-9a-f]{32}$/.test(value?.viewer_id || '')) void ctx.http('/api/features/enterprise_finance/viewer/close',{method:'POST',body:{viewer_id:value.viewer_id},keepalive:true}).catch(()=>{}); }),
          read:originalCall(async (viewer_id,offset,length)=>{
            const params=new URLSearchParams({viewer_id,offset:String(offset),length:String(length)});
            const response=await fetch('/api/features/enterprise_finance/viewer/read?'+params,{credentials:'same-origin',signal:controller.signal});
            if (response.status!==206) throw Error('原文读取失败');
            return new Uint8Array(await response.arrayBuffer());
          }),
          close:viewer_id=>ctx.http('/api/features/enterprise_finance/viewer/close',{method:'POST',body:{viewer_id},keepalive:true})
        } : null;
        const uploadImport = intentScope && importProfile ? {
          scope:{...intentScope,profile:importProfile}, store:operationStore,
          uploads:()=>[],
          api:Object.fromEntries(['prepare','approve_read','approve_processing','commit','status'].map(name=>[name,async args=>{
            if(disposed || invalidated || !watch || watch!==originalWatch)throw Error('企业观察已失效');
            if(opState('import_'+name)!=='available')throw Error('财务导入权限不可用');
            await verifyScope();if(await readImportProfile(true)!==importProfile || disposed || invalidated || watch!==originalWatch)throw Error('企业观察已失效');
            const result=await post('enterprise_finance','import/'+name,args);
            await verifyScope();if(await readImportProfile(true)!==importProfile || disposed || invalidated || watch!==originalWatch)throw Error('企业观察已失效');return result;
          }]))
        } : null;
        if(uploadImport) {
          const {getAttachments}=await import('../features/attachments/feature.js');
          uploadImport.uploads=()=>getAttachments(ctx).items();
          if(disposed || invalidated || !watch || watch!==originalWatch) return;
        }
        emit('enterprise_finance', {permissions:finance || {},mode:ctx.fixture?'fixture':'live', operationStore, operationScope, recoveryScope, intentScope, followSelection:true, uploadImport,
          onSelection: () => { selectionGeneration++; }, original,
          materials:{list:invoke('list_materials',()=>ctx.http('/api/features/enterprise_finance/materials',{signal:controller.signal})),read:invoke('get_revision',r=>post('enterprise_finance','revision',r)),revise:invoke('revise',r=>post('enterprise_finance','revise',r)),...(recoveryAvailable ? {revisionStatus:invoke('revision_status',r=>post('enterprise_finance','revision/status',r)),revisionResume:invoke('revision_resume',r=>post('enterprise_finance','revision/resume',r))}:{})},
          answers:{ask:async r=>{
            const token=selectionGeneration;
            const value=await invoke('answer',r=>post('enterprise_finance','answer',r))(r);
            if (originalWatch && (disposed || invalidated || watch!==originalWatch)) throw Error('企业观察已失效');
            const p=value?.payload;
            if (original && value && Object.keys(value).sort().join()==='outcome,payload,reason,version' && value.version==='c-f/1.0' && value.outcome==='success' && value.reason===null && p?.revision===r.revision && typeof p.answer==='string' && Array.isArray(p.citations) && p.citations.every(c=>c && c.revision===r.revision && typeof c.document_id==='string' && !!c.document_id && ['page','table','row','column'].every(k=>Number.isInteger(c[k]) && c[k]>0) && typeof c.text==='string' && c.verification_status==='unverified')) { await refreshOriginal(token,true); if (disposed || invalidated || watch!==originalWatch || token!==selectionGeneration) throw Error('企业观察已失效'); }
            return value;
          },exportRevision:async r=>{
            const generation = selectionGeneration;
            const result = await invoke('export',r=>post('enterprise_finance','export',r))(r);
            if (!disposed && !controller.signal.aborted && generation === selectionGeneration && result?.outcome === 'success' && result.payload?.revision === r.revision && /^[A-Za-z0-9_-]{1,128}$/.test(result.payload?.export_id || ''))
              doc.defaultView.location.assign('/api/features/enterprise_finance/download?export_id=' + encodeURIComponent(result.payload.export_id));
            return result;
          }},newKey:()=>crypto.randomUUID()});
      } catch (error) { const p=doc.createElement('p'); p.setAttribute('role','status'); p.textContent='财务存储不可用：'+error.message; panel.append(p); }
      if (demanded.has('enterprise_meetings') && access.capabilities.meetings === 'available' && !configured.has('enterprise_meetings')) {
        const form=doc.createElement('form'), label=doc.createElement('label'), input=doc.createElement('input'), button=doc.createElement('button');
        label.textContent=meetingText(doc,'转录 ID','Transcript ID'); input.required=true; input.setAttribute('aria-label','转录 ID'); label.append(input); button.type='submit'; button.textContent=meetingText(doc,'打开转录 / 回执','Open transcript / receipts'); form.append(label,button); panel.append(form);
        const updateForm=()=>{if(label.firstChild?.nodeType===3)label.firstChild.data=meetingText(doc,'转录 ID','Transcript ID');input.setAttribute('aria-label',meetingText(doc,'转录 ID','Transcript ID'));button.textContent=meetingText(doc,'打开转录 / 回执','Open transcript / receipts');};localeUpdates.add(updateForm);updateForm();
        let audio;
        button.disabled=typeof ctx.auth?.profile!=='string' || !Number.isSafeInteger(access.generation);
        if(button.disabled){const note=doc.createElement('p');note.textContent=meetingText(doc,'需要当前身份与代际信息才能恢复会议记录','Current profile and generation are required for meeting recovery');panel.append(note);}
        form.addEventListener('submit', event => {
          event.preventDefault(); const transcriptId=input.value.trim(); if (!transcriptId || disposed || configured.has('enterprise_meetings')) return;
          meetingAudio?.dispose(); audio?.remove(); audio=doc.createElement('audio'); audio.controls=true; audio.preload='none'; panel.append(audio);
          const audioStatus=doc.createElement('p'), audioButton=doc.createElement('button'); audioStatus.setAttribute('role','status'); audioButton.type='button'; audioButton.textContent='加载会议录音'; audioButton.disabled=true; panel.append(audioStatus,audioButton);
          let audioState='unconfigured';const updateAudio=()=>{audioButton.textContent=meetingText(doc,'加载会议录音','Load meeting audio');const labels={unconfigured:['会议录音未配置','Meeting audio not configured'],available:['会议录音可用','Meeting audio available'],loading:['正在打开会议录音','Opening meeting audio'],ready:['会议录音已就绪','Meeting audio ready']};audioStatus.textContent=meetingText(doc,...labels[audioState]);};localeUpdates.add(updateAudio);updateAudio();
          meetingAudio=createMeetingAudioBinding({audio, verify:verifyScope,isCurrent:()=>!disposed&&!invalidated&&access.watch_available===true&&!!watch&&Number.isSafeInteger(access.generation),api:{status:r=>post('enterprise_meetings','audio/status',r),open:r=>post('enterprise_meetings','audio/open',r),release:r=>ctx.http('/api/features/enterprise_meetings/audio/release',{method:'POST',body:r,keepalive:true})},onStatus:state=>{audioState=state;updateAudio();audioButton.disabled=!['available','ready'].includes(state);}});
          audioButton.addEventListener('click',()=>{void meetingAudio.open().catch(()=>{});});
          const transcripts={load:invoke('load_transcript',r=>post('enterprise_meetings','load',r)),save:invoke('save_transcript',r=>post('enterprise_meetings','save',r))};
          const ports=createMeetingActionPorts(post, invoke);
          const scope={session:access.session_id,domain:JSON.stringify([access.customer_id,access.principal_id]),profile:ctx.auth.profile,proposal:transcriptId};
          const openStore=async()=>{const {createMeetingIntentStore}=await import('../features/enterprise_meetings/intent_store.js');return createMeetingIntentStore();};
          const loadMeetingRecovery=async()=>({scope,port:ports.actions,recoveryStore:await openStore(),recoveryOnly:true,preferKeyReceipt:meetings?.receipt!==true,canRecover:meetings?.receipt===true||meetings?.receipt_by_key===true});
          const loadMeetingActions=createMeetingActionsLoader({transcriptId,transcripts,ports,permissions:meetings||{},scope:{session:access.session_id,domain:JSON.stringify([access.customer_id,access.principal_id]),profile:ctx.auth.profile,proposal:transcriptId},openStore:async()=>{
            const {createMeetingIntentStore}=await import('../features/enterprise_meetings/intent_store.js');
            return createMeetingIntentStore();
          }});
          emit('enterprise_meetings',{permissions:meetings||{},actions:ports.actions,loadMeetingRecovery,mode:ctx.fixture?'fixture':'live',transcriptId,audio,version:'c-m/1.0',transcripts,loadMeetingActions,onRevision:r=>meetingAudio?.setRevision(r?.transcript_id,r?.revision)});
        });
      }
    } catch (error) {
      releaseWatch();
      if (!disposed) {
        status.textContent = `企业上下文不可用：${error.message}`;
        // Retry only a transient startup 503. Each attempt rereads context and
        // establishes a fresh watch before publishing any enterprise ports.
        if (starting && error?.status === 503 && startupRetries < 7) {
          const delay = Math.min(250 * 2 ** startupRetries++, 4000);
          retryTimer = setTimeout(() => { retryTimer = null; if (!disposed) void work(); }, delay);
        }
      }
    }
  };
  void work();
  return (options = {}) => { if (disposed) return; disposed=true;doc.removeEventListener?.('mimi:language',onLocale);localeUpdates.clear(); meetingAudio?.dispose(); if (retryTimer !== null) { clearTimeout(retryTimer); retryTimer = null; } if (renewalTimer !== null) { clearTimeout(renewalTimer); renewalTimer = null; } releaseWatch(); controller.abort(); off(); panel.remove(); };
}
