import {chatError} from '../../shared/chat/session.js';

// One tab owns its composer. sessionStorage's single synchronous write commits
// text, revision and original-attempt dedup together, including across refresh.
// This is composer state only; Hermes remains the sole conversation/message store.
export function createDrafts(storage, identity, uuid = () => globalThis.crypto.randomUUID()) {
  const key='ui26-drafts:v1:'+JSON.stringify([identity.principal,identity.profile]);
  function read() {
    if(!storage)throw chatError('DRAFT_STORAGE_UNAVAILABLE','持久草稿存储不可用');
    const raw=storage.getItem(key);
    const data=raw===null?{version:1,active:null,rows:{}}:JSON.parse(raw);
    if(data.version!==1||!data.rows||typeof data.rows!=='object')throw chatError('DRAFT_STORAGE_INVALID','草稿存储格式无效');
    return data;
  }
  const write=data=>storage.setItem(key,JSON.stringify(data));
  const own=(data,sid)=>Object.hasOwn(data.rows,sid)?data.rows[sid]:null;
  function ensure(data,sid) {
    let row=own(data,sid);
    if(!row){row={session_id:sid,draft_id:uuid(),revision:0,text:'',requests:{}};Object.defineProperty(data.rows,sid,{value:row,enumerable:true,writable:true,configurable:true});}
    return row;
  }
  function edit(row,text) {if(row.text!==text){row.text=text;row.revision++;}}
  return {
    active:()=>read().active,
    peek(sid) {const data=read(),row=own(data,sid);return row?{...row}:null;},
    activate(sid) {const data=read(),row=ensure(data,sid);data.active=sid;write(data);return {...row};},
    sync(sid,text) {const data=read(),row=ensure(data,sid);edit(row,text);write(data);return {...row};},
    capture(sid,text) {const row=this.sync(sid,text);return {session_id:sid,draft_id:row.draft_id,revision:row.revision};},
    insert(p,current_sid,text) {
      if(!p||p.session_id!==current_sid||typeof p.draft_id!=='string'||!Number.isSafeInteger(p.expected_revision)
        ||typeof p.text!=='string'||!p.text.trim()||typeof p.request_key!=='string'||!p.request_key
        ||typeof p.explicit!=='boolean')return {inserted:false};
      const data=read(),row=own(data,current_sid);
      if(!row)return {inserted:false};
      edit(row,text);
      // A duplicate is a no-op even when explicit insertion recaptures a newer
      // revision. The original attempt key is never rewritten to a new key.
      if(row.draft_id!==p.draft_id||row.revision!==p.expected_revision||Object.hasOwn(row.requests,p.request_key)){
        write(data);return {inserted:false};
      }
      row.text+=(row.text&&!row.text.endsWith('\n')?'\n':'')+p.text;row.revision++;
      Object.defineProperty(row.requests,p.request_key,{value:true,enumerable:true});
      write(data);return {inserted:true,text:row.text};
    },
    accepted(sid,draft_id,revision,text) {
      const data=read(),row=own(data,sid);
      if(!row||row.draft_id!==draft_id||row.revision!==revision||row.text!==text)return false;
      Object.defineProperty(data.rows,sid,{value:{session_id:sid,draft_id:uuid(),revision:0,text:'',requests:{},...(row.mode?{mode:row.mode}:{})},enumerable:true,writable:true,configurable:true});
      write(data);return true;
    },
    restoreIfEmpty(sid,text) {
      if(typeof text!=='string'||!text)return false;
      const data=read(),row=ensure(data,sid);
      if(row.text)return false;
      edit(row,text);write(data);return true;
    },
    getObjects(sid) {
      const data=read(),row=own(data,sid);
      return Array.isArray(row?.objects)?structuredClone(row.objects):[];
    },
    setObjects(sid,objects) {
      const data=read(),row=ensure(data,sid);
      row.objects=Array.isArray(objects)?structuredClone(objects):[];
      write(data);
      return structuredClone(row.objects);
    },
    getMode(sid) {
      const data=read(),row=own(data,sid);
      return typeof row?.mode==='string'&&['normal','brainstorm','study'].includes(row.mode)?row.mode:'normal';
    },
    setMode(sid,mode) {
      const normalized=['normal','brainstorm','study'].includes(mode)?mode:'normal';
      const data=read(),row=ensure(data,sid);
      row.mode=normalized;
      write(data);
      return normalized;
    }
  };
}
