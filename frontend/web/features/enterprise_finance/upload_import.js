import {language, translator} from '../../shared/i18n.js';
// Import uses U09 upload identity and host-owned approvals. This module never signs.
const uiError = key => Object.assign(Error(key),{financeCopyKey:key});
const states = new Set(['AWAITING_READ','AWAITING_PROCESSING','APPROVED','UNKNOWN','COMPLETE','DENIED']);
const clean = v => typeof v === 'string' && v.length > 0 && v.length <= 256 && v.trim() === v;
function payload(result, id) {
  if (result?.version==='c-f/1.0' && ['denial','failure','unknown','conflict','processing'].includes(result.outcome) && result.payload===null) throw Object.assign(Error(result.reason || result.outcome),{financeOutcome:result.outcome,financeDetail:result.reason || ''});
  if (!result || result.version!=='c-f/1.0' || result.outcome!=='success' || result.reason!==null || !result.payload || typeof result.payload!=='object') throw uiError('导入状态未确认');
  const p=result.payload;
  if (!clean(p.request_id) || (id && id!==p.request_id) || !states.has(p.state)) throw uiError('导入回执无效');
  if (p.state==='COMPLETE' && (!clean(p.document_id)||!clean(p.revision)||!Number.isSafeInteger(p.attempt)||p.attempt<1||!/^[a-f0-9]{64}$/.test(p.digest||''))) throw uiError('导入完成回执无效');
  return {request_id:p.request_id,state:p.state,...(p.state==='COMPLETE'?{document_id:p.document_id,revision:p.revision,attempt:p.attempt,digest:p.digest}:{})};
}
export function mountUploadImport(root,{scope,store,uploads,api,refresh}) {
  const initError=(zh,en)=>uiError(language(root.ownerDocument)==='en'?en:zh);
  if(!scope || !['customer','principal','profile','session'].every(k=>clean(scope[k])) || !Number.isSafeInteger(scope.generation) || scope.generation<1) throw initError('企业身份不可用','Enterprise identity unavailable');
  if(!store || !['getItem','setItem','removeItem'].every(k=>typeof store[k]==='function') || ![uploads,refresh,...['prepare','approve_read','approve_processing','commit','status'].map(k=>api?.[k])].every(f=>typeof f==='function')) throw initError('导入服务未配置','Import service not configured');
  // Generation fences live calls; durable intent survives reauthorization of
  // the same scoped identity and requires an explicit fresh status read.
  const owner={customer:scope.customer,principal:scope.principal,profile:scope.profile,session:scope.session};
  const key='finance-import-v2:'+JSON.stringify(Object.values(owner));
  let record=null,busy=false,disposed=false,epoch=0,problem='',messageKey='',canReauthorize=false,checkedApproved=false;
  try {const raw=store.getItem(key);if(raw){record=JSON.parse(raw);if(JSON.stringify(record.owner)!==JSON.stringify(owner)||!record.request||!clean(record.request.upload_key)||!clean(record.request.request_key)||!Array.isArray(record.request.pages)||record.request.pages.length!==1||!Number.isSafeInteger(record.request.pages[0])||record.request.pages[0]<1||(record.receipt&&(!clean(record.receipt.request_id)||!states.has(record.receipt.state)))||(record.selection&&(!clean(record.selection.document_id)||!clean(record.selection.revision))))throw Error();if(record.receipt) record.receipt={request_id:record.receipt.request_id,state:'UNKNOWN'};}}
  catch {problem='无法读取导入记录';}
  const doc=root.ownerDocument, el=(tag,text,parent=root)=>{const x=doc.createElement(tag);if(text!=null)x.textContent=text;parent.append(x);return x;};
  const copy={"denial":["已拒绝","Denied"],"failure":["失败","Failed"],"unknown":["未知","Unknown"],"conflict":["冲突","Conflict"],"processing":["处理中","Processing"],"导入已上传财报":["导入已上传财报","Import uploaded report"],"已上传 PDF":["已上传 PDF","Uploaded PDF"],"PDF 物理页码":["PDF 物理页码","PDF physical page"],"刷新上传资料":["刷新上传资料","Refresh uploads"],"准备导入":["准备导入","Prepare import"],"检查导入状态":["检查导入状态","Check import status"],"授权读取原文":["授权读取原文","Authorize source reading"],"授权处理资料":["授权处理资料","Authorize material processing"],"导入资料":["导入资料","Import materials"],"重新授权读取原文":["重新授权读取原文","Reauthorize source reading"],"确认并刷新":["确认并刷新","Confirm and refresh"],"确认拒绝":["确认拒绝","Acknowledge denial"],"准备结果未确认，请检查状态":["准备结果未确认，请检查状态","Preparation result unconfirmed; check status"],"等待原文读取授权":["等待原文读取授权","Awaiting source reading authorization"],"等待资料处理授权":["等待资料处理授权","Awaiting material processing authorization"],"授权完成，可导入":["授权完成，可导入","Authorized; ready to import"],"结果未确认，请检查状态":["结果未确认，请检查状态","Result unconfirmed; check status"],"导入完成，请刷新资料":["导入完成，请刷新资料","Import complete; refresh materials"],"授权已拒绝":["授权已拒绝","Authorization denied"],"请选择 PDF 和有效物理页码":["请选择 PDF 和有效物理页码","Select a PDF and valid physical page"],"上传资料不可用":["上传资料不可用","Uploaded material unavailable"],"无法保存导入请求":["无法保存导入请求","Cannot save import request"],"无法读取导入记录":["无法读取导入记录","Cannot read import record"],"无法清除导入记录":["无法清除导入记录","Cannot clear import record"],"无法保存导入状态":["无法保存导入状态","Cannot save import status"],"导入状态未确认":["导入状态未确认","Import status unconfirmed"],"导入回执无效":["导入回执无效","Invalid import receipt"],"导入完成回执无效":["导入完成回执无效","Invalid import completion receipt"],"导入状态转换无效":["导入状态转换无效","Invalid import state transition"],"资料列表尚未显示导入版本":["资料列表尚未显示导入版本","Materials list does not yet show imported revision"],"结果未确认":["结果未确认","Result unconfirmed"],"刷新失败":["刷新失败","Refresh failed"],"企业身份不可用":["企业身份不可用","Enterprise identity unavailable"],"导入服务未配置":["导入服务未配置","Import service not configured"],"请先处理当前导入":["请先处理当前导入","Finish the current import first"],"错误详情（原文）":["错误详情（原文）","Error detail (original)"]},t=translator(copy,doc),bindings=new Map();let statusKey='',statusDetail='',statusErrorKey='';
  const bind=(node,fn)=>{bindings.set(node,fn);fn();return node;};
  const title=el('h3');bind(title,()=>title.textContent=t('导入已上传财报'));const select=el('select');bind(select,()=>select.setAttribute('aria-label',t('已上传 PDF')));const page=el('input');page.type='number';page.min='1';page.step='1';bind(page,()=>page.setAttribute('aria-label',t('PDF 物理页码')));
  const refreshUploads=el('button');bind(refreshUploads,()=>refreshUploads.textContent=t('刷新上传资料'));refreshUploads.type='button';
  const bar=el('section'), status=el('p');status.setAttribute('role','status');let message='';
  const setStatus=(key,detail='',errorKey='')=>{statusKey=key;statusDetail=detail;statusErrorKey=errorKey;updateStatus();};const updateStatus=()=>{status.textContent=(statusKey?t(statusKey):'')+(statusErrorKey?' · '+t(statusErrorKey):'')+(statusDetail?((statusKey||statusErrorKey?' · ':'')+t('错误详情（原文）')+': '+statusDetail):'');};bind(status,updateStatus);
  const onLanguage=()=>{for(const [node,fn] of bindings){if(node.isConnected===false){bindings.delete(node);continue;}fn();}};doc.addEventListener?.('mimi:language',onLanguage);
  function write(r){const saved={owner:r.owner,request:r.request,receipt:r.receipt?{request_id:r.receipt.request_id,state:'UNKNOWN'}:null,...(r.selection?{selection:r.selection}:{})};store.setItem(key,JSON.stringify(saved));record=r;}
  function render(){if(disposed)return;for(const node of bar.children||[])bindings.delete(node);bar.replaceChildren();setStatus(problem||messageKey||'',message);if(problem)return;
    const button=(label,fn)=>{const x=el('button','',bar);bind(x,()=>x.textContent=t(label));x.type='button';x.disabled=busy;x.addEventListener('click',fn);};
    if(!record){button('准备导入',prepare);return;}
    const s=record.receipt?.state;
    if(!record.receipt){setStatus('准备结果未确认，请检查状态',message,messageKey);button('检查导入状态',()=>step('status'));return;}
    setStatus(({AWAITING_READ:'等待原文读取授权',AWAITING_PROCESSING:'等待资料处理授权',APPROVED:'授权完成，可导入',UNKNOWN:'结果未确认，请检查状态',COMPLETE:'导入完成，请刷新资料',DENIED:'授权已拒绝'})[s],message,messageKey);
    if(s==='AWAITING_READ')button('授权读取原文',()=>step('approve_read'));
    if(s==='AWAITING_PROCESSING')button('授权处理资料',()=>step('approve_processing'));
    if(s==='APPROVED') { if(checkedApproved) button('导入资料',()=>step('commit')); else button('检查导入状态',()=>step('status')); }
    if(s==='UNKNOWN') { button('检查导入状态',()=>step('status')); if(canReauthorize) button('重新授权读取原文',()=>step('approve_read')); }
    if(s==='COMPLETE')button('确认并刷新',acknowledge);
    if(s==='DENIED')button('确认拒绝',()=>{try{store.removeItem(key);record=null;message='';render();}catch{problem='无法清除导入记录';render();}});
  }
  async function prepare(){if(disposed||busy||record)return;const number=Number(page.value), upload=select.value;if(!clean(upload)||!Number.isSafeInteger(number)||number<1){setStatus("请选择 PDF 和有效物理页码");return;}
    const selected=uploads().find(x=>x.request_key===upload&&x.session_id===owner.session&&x.status==='registered'&&x.material_ref?.mime==='application/pdf');if(!selected){setStatus("上传资料不可用");return;}
    const r={owner,request:{upload_key:upload,request_key:crypto.randomUUID(),pages:[number]},receipt:null};try{write(r);}catch{setStatus("无法保存导入请求");return;}await invoke('prepare',r.request);
  }
  async function step(op){if(disposed||busy||!record)return;if(op==='status'){if(record.receipt&&!['UNKNOWN','APPROVED'].includes(record.receipt.state))return;await invoke('status',record.request);return;}if(!record.receipt)return;const state=record.receipt.state;if(op==='approve_read' && !(state==='AWAITING_READ'||(state==='UNKNOWN'&&canReauthorize)))return;if(op==='approve_processing'&&state!=='AWAITING_PROCESSING')return;if(op==='commit'&&(state!=='APPROVED'||!checkedApproved))return;await invoke(op,{request_id:record.receipt.request_id});}
  async function invoke(op,args){const token=epoch, current=record;let recheck=false;busy=true;message='';messageKey='';render();try {const p=payload(await api[op](args),args.request_id||null);const next={prepare:['AWAITING_READ','UNKNOWN','DENIED'],approve_read:['AWAITING_PROCESSING','UNKNOWN','DENIED'],approve_processing:['APPROVED','UNKNOWN','DENIED'],commit:['COMPLETE','UNKNOWN','DENIED']};if(op!=='status'&&!next[op].includes(p.state))throw uiError('导入状态转换无效');if(disposed||token!==epoch||record!==current)return;canReauthorize=op==='status'&&p.state==='UNKNOWN';checkedApproved=op==='status'&&p.state==='APPROVED';write({...current,receipt:p});recheck=op==='approve_processing'&&p.state==='APPROVED';}
    catch(e){if(disposed||token!==epoch||record!==current)return;canReauthorize=false;checkedApproved=false;try{if(current.receipt)write({...current,receipt:{request_id:current.receipt.request_id,state:'UNKNOWN'}});}catch{problem='无法保存导入状态';}messageKey=e.financeOutcome || e.financeCopyKey || '';message=e.financeOutcome ? e.financeDetail : e.financeCopyKey?'':(e.message||'');}
    finally{busy=false;render();if(recheck&&!disposed&&token===epoch)void step('status');}}
  async function acknowledge(){if(disposed||busy||record?.receipt?.state!=='COMPLETE')return;const token=epoch,current=record;busy=true;message='';messageKey='';render();try{const rows=await refresh(current.receipt,current.selection);if(disposed||epoch!==token||record!==current)return;if(!Array.isArray(rows)||!rows.some(x=>x.document_id===current.receipt.document_id&&x.revision===current.receipt.revision))throw uiError('资料列表尚未显示导入版本');store.removeItem(key);record=null;}catch(e){if(!disposed&&epoch===token){messageKey=e.financeCopyKey || '';message=e.financeCopyKey?'':(e.message||'');}}finally{busy=false;render();}}
  function fill(){select.replaceChildren();for(const item of uploads()){if(item.session_id===owner.session&&item.status==='registered'&&item.material_ref?.mime==='application/pdf'&&clean(item.request_key)){const o=el('option',item.material_ref.original_name||'PDF',select);o.value=item.request_key;}}}
  refreshUploads.addEventListener('click',fill);fill();render();
  // Rehydrate from the new scope with a single read-only status request. A
  // failed check leaves UNKNOWN; it never retries an approval or import.
  if(record && !problem) void step('status');
  const dispose=()=>{disposed=true;epoch++;doc.removeEventListener?.('mimi:language',onLanguage);bindings.clear();root.replaceChildren();};
  dispose.reauthorize=(request,selection)=>{
    if(disposed || busy || record || problem) throw uiError('请先处理当前导入');
    if(!request || Object.keys(request).sort().join()!=='pages,request_key,upload_key' ||
       !clean(request.upload_key) || !clean(request.request_key) || !Array.isArray(request.pages) ||
       request.pages.length!==1 || !Number.isSafeInteger(request.pages[0]) || request.pages[0]<1 ||
       !selection || !clean(selection.document_id) || !clean(selection.revision))
      throw uiError('导入回执无效');
    write({owner,request,receipt:null,selection:{document_id:selection.document_id,revision:selection.revision}});
    void step('status');
  };
  return dispose;
}
