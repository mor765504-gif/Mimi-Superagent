// Lifecycle routing only. Core/native admission remains authoritative for every send.
export function conversationTarget(session_id,items,status,rows=[]) {
 const item=items.find(x=>x.session_id===session_id);
 if(item && status==='ready')return {view:item.resource_id,item};
 const row=rows.find(x=>x.id===session_id);
 if(row?.conversation_kind==='ordinary')return {view:'mimi',item:null};
 if(status!=='ready' || row?.conversation_kind==='unknown' || ['group','side'].includes(row?.conversation_kind))throw Object.assign(Error('会话映射尚不可用，请重试群与侧聊读取'),{code:'CONVERSATION_MAPPING_REQUIRED'});
 if(!row)throw Object.assign(Error('请选择已授权的真实会话'),{code:'SESSION_REQUIRED'});
 return {view:'mimi',item:null};
}
