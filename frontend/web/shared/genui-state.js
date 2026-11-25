import { CATALOG_VERSION } from './genui/catalog.js';
import { createIncrementalParser, compileBlock, compileBlockWork } from './genui/blocks.js';
import { createMarkupParser, guWorkCounters, guBuild, guN, guV } from './genui/renderer.js';

const key=(s,m)=>JSON.stringify([s,m]);
const failed=p=>p.interrupted===true||p.cancelled===true||p.unfinished===true||p.failed===true||Boolean(p.error);
const hasID=v=>v!==null&&v!==undefined&&v!=='';
export function createBlockStore({onChange=()=>{},onDirty,localInteraction=false,authoritative= !onDirty,observe=()=>{}}={}) {
  const internal=new WeakMap();let authEpoch=0,authorized=true,eventSeq=0,compileSeq=0;
  function meta(m){
    if(!internal.has(m))internal.set(m,{parser:createIncrementalParser(),content:'',generation:0,syntax:new Map(),drafts:new Map(),editSeq:0,draftVersion:0,dirty:true,core:false,version:0,work:null});
    return internal.get(m);
  }
  const emit=(m,reason='update',start=0)=>{
    const x=meta(m);x.dirty=true;if(reason!=='assistant.delta'||!x.work){
      if(x.work&&x.compileId)observe({phase:'parse_cancel',at:performance.now(),job_id:x.compileId,presentation_key:m.presentation_key,content_generation:m.content_generation||0,through_event_id:x.compileCursor,reason});
      x.version++;x.work=null;
    }
    observe({phase:'state_reduced',at:performance.now(),presentation_key:m.presentation_key,content_generation:m.content_generation||0});
    if(onDirty)onDirty({session_id:m.session_id,presentation_key:m.presentation_key,content_generation:m.content_generation||0,reason,start,end:m.content.length});
    else {rebuild(m);onChange(copy(m));}
  };
  // Presentation keys never authorize Core operations. Aliases only locate the one record.
  const messages=new Set(), aliases=new Map(), runs=new Map();
  const find=(s,m)=>aliases.get(key(s,m))||(hasID(m)?aliases.get(key(s,String(m))):undefined);
  function index(m) {
    for(const sid of new Set([m.origin_session_id,m.session_id])) {
      for(const id of [m.message_id,m.stream_message_id,m.presentation_key]) if(hasID(id)) aliases.set(key(sid,id),m);
    }
    if(m.run_id) runs.set(key(m.origin_session_id,m.run_id),m);
  }
  function copy(m) { return m?structuredClone(m):null; }
  function rebuild(m){
    const x=meta(m);while(x.dirty){x.work||=rebuildWork(m);const step=x.work.next();if(step.done)x.work=null;}
  }
  function prepare(sid,id,deadline=performance.now()+4){
    const m=find(sid,id);if(!m)return {ready:true,record:null};const x=meta(m);
    while(x.dirty){
      x.work||=rebuildWork(m);const step=x.work.next();if(step.done){x.work=null;return {ready:true,more:x.dirty,record:{...m,content:x.renderedContent??m.content,render_event_cursor:x.renderEventCursor}};}
      if(x.dirty&&performance.now()>=deadline)return {ready:false};
    }
    return {ready:true,record:{...m,content:x.renderedContent??m.content,render_event_cursor:x.renderEventCursor}};
  }
  function* rebuildWork(m) {
    const x=meta(m);if(!x.dirty)return;const version=x.version,targetContent=m.content,targetCursor=eventSeq;const compileId='compile-'+(++compileSeq);x.compileId=compileId;x.compileCursor=targetCursor;
    observe({phase:'parse_start',job_id:compileId,at:performance.now(),presentation_key:m.presentation_key,content_generation:m.content_generation||0});
    const append=targetContent.startsWith(x.content);
    if(!append){if(!x.generationAdvanced)x.generation++;x.generationAdvanced=false;x.syntax.clear();}
    m.content_generation=x.generation;
    const extracted=append?x.parser.append(targetContent.slice(x.content.length)):x.parser.full(targetContent);
    x.content=targetContent;
    const previous=m.blocks;
    if(!append){
      const used=new Set(),assignments=new Map();let next=0;
      for(const block of extracted.blocks){
        const matches=previous.filter(old=>old.raw_markup===block.raw_markup);
        if(matches.length===1&&!used.has(matches[0].block_id)){assignments.set(block.block_id,matches[0].block_id);used.add(matches[0].block_id);}
      }
      for(const block of extracted.blocks){const original=block.block_id;if(!assignments.has(original)){if(previous.some(b=>b.block_id===original)&&!used.has(original))assignments.set(original,original);else{while(used.has(`ui_${next}`)||previous.some(b=>b.block_id===`ui_${next}`))next++;assignments.set(original,`ui_${next++}`);}used.add(assignments.get(original));}block.block_id=assignments.get(original);}
      for(const segment of extracted.segments)if(segment.kind==='ui')segment.block_id=assignments.get(segment.block_id);
    }
    const old=new Map(previous.map(b=>[b.block_id,b]));
    m.segments=extracted.segments;
    m.text=extracted.text;
    const nextBlocks=[];
    for(const b of extracted.blocks){
      yield;
      const prior=old.get(b.block_id);
      const signature=JSON.stringify([b.raw_markup,b.closed,m.failure,m.terminal,m.final_received,m.message_id,m.native_identity,authoritative||x.core,x.editSeq,x.draftVersion,prior?.state_revision]);
      if(append&&x.syntax.get(b.block_id)?.signature===signature){nextBlocks.push(prior);continue;}
      const status=m.failure || (m.terminal==='completed' && m.final_received && b.closed?'complete':m.terminal==='completed'?'incomplete':'streaming');
      let syntax=x.syntax.get(b.block_id);
      if(!syntax||!b.raw_markup.startsWith(syntax.source)){syntax={parser:createMarkupParser(),source:''};x.syntax.set(b.block_id,syntax);}
      if(syntax.source!==b.raw_markup||!syntax.parsed){
        const delta=b.raw_markup.slice(syntax.source.length);
        for(let offset=0;offset<delta.length;offset+=2048){const piece=delta.slice(offset,offset+2048);syntax.parsed=syntax.parser.append(piece);syntax.source+=piece;yield;}
        syntax.parsed||=syntax.parser.append('');syntax.source=b.raw_markup;
      }
      const committed=prior?.committed_state||prior?.state||{__cl:{}};
      const drafts=x.drafts.get(b.block_id)||new Map();
      const fields={...b,content_generation:x.generation,core_confirmed:authoritative||x.core,local_preview:localInteraction&&authorized,
        render_prefix:prior?.raw_markup===b.raw_markup?prior.render_prefix:JSON.stringify([m.presentation_key,x.generation,b.start]),
        session_id:m.session_id,message_id:m.message_id,run_id:m.run_id,
        stream_message_id:m.stream_message_id,native_identity:m.native_identity,presentation_key:m.presentation_key,
        catalog_version:prior?.catalog_version||CATALOG_VERSION,status,state_revision:prior?.state_revision||0};
      const base=yield* compileBlockWork({...fields,state:committed},syntax.parsed);
      const state=structuredClone(base.state);let conflict=false;
      for(const [name,edit]of drafts){
        if(base.controls[name]?.descriptor!==edit.descriptor){edit.conflict=true;conflict=true;}
        if(!edit.conflict){if(edit.type==='Checklist')state.__cl[name]=[...edit.value];else state[name]=edit.value;}
      }
      const block=drafts.size?yield* compileBlockWork({...fields,core_confirmed:fields.core_confirmed&&!conflict,state},syntax.parsed):base;
      block.committed_state=drafts.size?base.state:structuredClone(base.state);
      for(const [name,edit]of drafts)if(edit.conflict&&block.controls[name]){block.controls[name].conflict=true;block.controls[name].local_interactive=false;}
      if(drafts.size){
        block.draft_state=Object.fromEntries([...drafts].map(([name,e])=>[name,structuredClone(e.value)]));
        block.draft_conflicts=[...drafts].filter(([,e])=>e.conflict).map(([name])=>name);
        if(block.draft_conflicts.length)block.html+='<div class="gu-err" role="status">控件已变化，草稿待确认</div>';
      }
      syntax.signature=signature;
      if(block.status==='complete'&&!block.valid) block.status='invalid';
      nextBlocks.push(block);
    }
    if(version!==x.version)return;
    m.blocks=nextBlocks;x.renderedContent=targetContent;x.renderEventCursor=targetCursor;x.dirty=m.content!==targetContent;
    x.compileId=null;observe({phase:'parse_end',job_id:compileId,through_event_id:targetCursor,at:performance.now(),presentation_key:m.presentation_key,content_generation:m.content_generation||0,parsed_chars:[...x.syntax.values()].reduce((n,s)=>n+(s.parsed?.parsedChars||0),0),scanned_chars:[...x.syntax.values()].reduce((n,s)=>n+(s.parsed?.scannedChars||0),0),work:guWorkCounters()});
  }
  function bindIdentity(p) {
    if(!authorized)return false;
    if(!p||p.native_identity!=='verified'||!hasID(p.message_id)||!hasID(p.stream_message_id)||!p.run_id||!p.session_id)return false;
    const origin=p.origin_session_id||p.session_id;
    const m=runs.get(key(origin,p.run_id))||find(p.session_id,p.stream_message_id);
    if(!m||m.origin_session_id!==origin||m.run_id!==p.run_id||m.stream_message_id!==p.stream_message_id)return false;
    if(m.session_id!==p.session_id)return false;
    const canonical=String(p.message_id);
    if(m.native_identity==='verified'&&m.message_id!==canonical)return false;
    const other=find(p.session_id,p.message_id);
    if(other&&other!==m)return false;
    if(m.native_identity==='verified')return true;
    m.message_id=canonical;m.native_identity='verified';index(m);emit(m,'identity');return true;
  }
  function consume(event) {
    if(!authorized)return false;
    if(!event||typeof event.name!=='string'||!event.payload) throw new TypeError('Expected U01 {name,payload} event');
    const p=event.payload, name=event.name;
    if(!['message.started','assistant.delta','assistant.completed','run.completed','run.failed','run.cancelled','error','done'].includes(name))return false;
    if(!p.session_id||!p.run_id)return false;
    const origin=event.origin_session_id||p.origin_session_id||p.session_id;
    const wire=p.stream_message_id??p.message_id??p.message?.id;
    let m=runs.get(key(origin,p.run_id));
    if(m&&(m.session_id!==p.session_id || (hasID(wire)&&m.stream_message_id!==wire)))return false;
    if(!m) {
      if(!hasID(wire))return false;
      m={origin_session_id:origin,session_id:p.session_id,message_id:null,stream_message_id:wire,
        native_identity:p.native_identity==='unavailable'?'unavailable':'pending',
        presentation_key:p.presentation_key||p.local_key||key(origin,[p.run_id,wire]),
        run_id:p.run_id,content:'',text:'',blocks:[],final_received:false,terminal:null,failure:null};
      messages.add(m);index(m);
    }
    const authorityFacts={content:m.content,failure:m.failure,terminal:m.terminal,message_id:m.message_id,native_identity:m.native_identity,final_received:m.final_received};
    const seq=p.seq;
    if(Number.isInteger(seq)&&Number.isInteger(m.last_seq)&&seq<=m.last_seq)return false;
    if(name==='assistant.delta'&&(m.final_received||m.terminal||typeof p.delta!=='string'))return false;
    if(name==='assistant.completed'&&(typeof p.content!=='string'||m.final_received))return false;
    observe({phase:'event_received',at:performance.now(),event_id:++eventSeq,presentation_key:m.presentation_key,content_generation:m.content_generation||0});
    if(Number.isInteger(seq))m.last_seq=seq;
    // Wire message_id is unchanged by U01. Only its additive native metadata binds it.
    if(p.native_identity==='verified'&&hasID(p.native_message_id)) {
      bindIdentity({origin_session_id:origin,session_id:p.session_id,run_id:p.run_id,
        stream_message_id:m.stream_message_id,message_id:p.native_message_id,native_identity:'verified'});
    } else if(m.native_identity!=='verified'&&p.native_identity==='unavailable')m.native_identity='unavailable';
    if(name==='assistant.delta')m.content+=p.delta;
    if(name==='assistant.completed') {if(!p.content.startsWith(m.content)){meta(m).generation++;meta(m).generationAdvanced=true;m.content_generation=meta(m).generation;}m.content=p.content;m.final_received=true;if(failed(p))m.failure=p.cancelled||p.interrupted?'cancelled':'failed';}
    if(name==='run.completed') {m.terminal='completed';if(failed(p))m.failure=p.cancelled||p.interrupted?'cancelled':'failed';}
    if(name==='run.failed'||name==='error') {m.terminal='failed';m.failure='failed';}
    if(name==='run.cancelled') {m.terminal='cancelled';m.failure='cancelled';}
    if(name==='done'&&!m.terminal) {m.terminal='interrupted';m.failure='interrupted';}
    if(Object.keys(authorityFacts).some(field=>authorityFacts[field]!==m[field]))meta(m).core=false;emit(m,name,name==='assistant.delta'?m.content.length-p.delta.length:0);return true;
  }
  function snapshot(session_id,message_id) { const m=find(session_id,message_id);if(m)rebuild(m);return copy(m); }
  function restore(record,{provenance}={}) {
    if(!authorized)throw new Error('UI authority retired');
    if(!record?.session_id||!hasID(record.message_id??record.stream_message_id)||typeof record.content!=='string')throw new TypeError('Invalid block history');
    const m=structuredClone(record);
    m.origin_session_id ||= m.session_id;
    const trusted=provenance==='core'||provenance==='native-history';
    m.native_identity=trusted&&record.native_identity==='verified'&&hasID(record.message_id)?'verified':'pending';
    if(m.native_identity==='verified')m.message_id=String(m.message_id);
    // Keep an unproven ID as an inert locator only. It cannot authorize any operation.
    m.stream_message_id ??= m.native_identity==='verified'?null:m.message_id;
    const prior=find(m.session_id,m.message_id)||(hasID(m.stream_message_id)?find(m.session_id,m.stream_message_id):null);
    if(prior)rebuild(prior);
    if(prior) {m.run_id ??= prior.run_id;m.origin_session_id=prior.origin_session_id;}
    if(prior&&(prior.run_id!==m.run_id||prior.session_id!==m.session_id))throw new Error('History identity conflict');
    if(prior?.native_identity==='verified'&&m.native_identity==='verified'&&prior.message_id!==m.message_id)throw new Error('History canonical identity conflict');
    m.presentation_key=prior?.presentation_key||m.presentation_key||key(m.origin_session_id,[m.run_id,m.stream_message_id??m.message_id]);
    if(!trusted) {m.terminal=null;m.final_received=false;}
    if(prior&&provenance==='native-history') {
      m.terminal=prior.terminal;m.failure=prior.failure;m.final_received=prior.final_received;
      if(prior.native_identity==='verified'&&m.native_identity!=='verified'&&(m.message_id==null||String(m.message_id)===prior.message_id)){m.native_identity=prior.native_identity;m.message_id=prior.message_id;}
      m.blocks=prior.blocks;m.last_seq=prior.last_seq;
    }
    if(prior&&provenance==='core'&&Number.isInteger(prior.last_seq)&&(!Number.isInteger(m.last_seq)||m.last_seq<prior.last_seq)) {
      m.content=prior.content;m.final_received=prior.final_received;m.terminal=prior.terminal;
      m.failure=prior.failure;m.last_seq=prior.last_seq;
    }
    const normalizeBlock=(b,fromPrior)=>{
      const committed=structuredClone((fromPrior||provenance!=='core'||b.draft_state!==undefined||b.draft_conflicts!==undefined||b.state===undefined||(b.state_revision??0)===0)?(b.committed_state??b.state):b.state);
      return {block_id:b.block_id,committed_state:committed,state:structuredClone(committed),state_revision:b.state_revision,catalog_version:b.catalog_version};
    };
    m.blocks=(m.blocks||[]).map(b=>normalizeBlock(b,Boolean(prior&&provenance==='native-history')));
    if(prior) {
      // A late history read must not roll a newer persisted control revision back.
      m.blocks=m.blocks.map(b=>{
        const old=prior.blocks.find(o=>o.block_id===b.block_id);
        return (old?.state_revision??0)>(b.state_revision??0)?normalizeBlock(old,true):b;
      });
      if(provenance==='core'&&!m.blocks.length&&prior.blocks.length&&m.content===prior.content) {
        m.blocks=prior.blocks.map(b=>normalizeBlock(b,true));
      }
      messages.delete(prior);
      for(const [k,v]of aliases)if(v===prior)aliases.delete(k);
      m.stream_message_id ??= prior.stream_message_id;
    }
    messages.add(m);index(m);
    const locator=m.message_id;
    if(m.native_identity!=='verified'){m.message_id=null;if(hasID(locator))aliases.set(key(m.session_id,locator),m);}
    if(prior){internal.set(m,meta(prior));}
    const x=meta(m);for(const syntax of x.syntax.values())delete syntax.signature;if(!prior)x.generation=record.content_generation||0;x.core=authorized&&(provenance==='core'||(provenance==='native-history'&&x.core&&prior?.content===m.content));
    emit(m,'restore');rebuild(m);return copy(m);
  }
  function setControl(sid,mid,bid,name,value,expected_revision) {
    const m=find(sid,mid);if(m)rebuild(m);const b=m?.blocks.find(b=>b.block_id===bid);
    if(!b?.actions_enabled||m.native_identity!=='verified'||String(mid)!==m.message_id) throw new Error('UI block is not complete and valid for canonical identity');
    if(expected_revision!==b.state_revision) throw new Error('State revision conflict');
    const {root,X}=guBuild({id:mid,ui:{src:b.raw_markup,S:structuredClone(b.state)}});
    let control; const walk=n=>{if(n.a?.name===name)control=n;(n.k||[]).forEach(walk)};walk(root);
    if(!control) throw new Error('Unknown control');
    if(control.t==='Slider') {
      const n=Number(value), min=guN(control.a.min,X,0), max=guN(control.a.max,X,10), step=guN(control.a.step,X,1);
      if(!Number.isFinite(n)||n<min||n>max||step<=0||Math.abs((n-min)/step-Math.round((n-min)/step))>1e-7) throw new Error('Invalid slider value');
      b.state[name]=n;
    } else if(control.t==='Choice') {
      if(!String(guV(control.a.options,X)).split('|').map(v=>v.trim()).includes(value)) throw new Error('Invalid choice');
      b.state[name]=value;
    } else if(control.t==='Checklist') {
      const absolute=value!==null&&typeof value==='object';
      const index=absolute?value.index:value;
      if(!Number.isInteger(index)||index<0||index>=b.state.__cl[name].length|| (absolute&&typeof value.checked!=='boolean'))throw new Error('Invalid checklist index or checked value');
      b.state.__cl[name][index]=absolute?value.checked:!b.state.__cl[name][index];
    } else throw new Error('Not a local control');
    b.state_revision++;b.committed_state=structuredClone(b.state);meta(m).dirty=true; rebuild(m); return snapshot(sid,mid).blocks.find(b=>b.block_id===bid);
  }
  function locate(sid,id,bid){const m=find(sid,id);if(m)rebuild(m);const b=m?.blocks.find(b=>b.block_id===bid);if(!b)throw new Error('UI block not found');return {m,b,x:meta(m)};}
  function controlView(sid,id,bid){
    const {m,b,x}=locate(sid,id,bid);
    return structuredClone({content_generation:m.content_generation,edit_seq:x.editSeq,committed_state:b.committed_state,draft_state:b.draft_state||{},state_revision:b.state_revision,controls:b.controls});
  }
  function editControl(sid,id,bid,name,value){
    const {m,b,x}=locate(sid,id,bid),c=b.controls[name];
    if(!authorized||!c?.local_interactive||c.conflict)throw new Error('Control is not locally interactive');
    const {root,X}=guBuild({id,ui:{src:b.raw_markup,S:structuredClone(b.state)}});
    let node;const walk=n=>{if(n.a?.name===name)node=n;(n.k||[]).forEach(walk);};walk(root);
    let target=value;
    if(c.type==='Slider'){
      target=Number(value);const min=guN(node.a.min,X,0),max=guN(node.a.max,X,10),step=guN(node.a.step,X,1);
      if(!Number.isFinite(target)||target<min||target>max||step<=0||Math.abs((target-min)/step-Math.round((target-min)/step))>1e-7)throw new Error('Invalid slider value');
    }else if(c.type==='Choice'){
      if(typeof value!=='string'||!String(guV(node.a.options,X)).split('|').map(v=>v.trim()).includes(value))throw new Error('Invalid choice');
    }else{
      if(!value||!Number.isInteger(value.index)||value.index<0||value.index>=b.state.__cl[name].length||typeof value.checked!=='boolean')throw new Error('Absolute checklist target required');
      target=[...b.state.__cl[name]];target[value.index]=value.checked;
    }
    const edits=x.drafts.get(bid)||new Map();x.drafts.set(bid,edits);
    edits.set(name,{type:c.type,descriptor:c.descriptor,value:target,edit_seq:++x.editSeq});
    emit(m,'edit');return {edit_seq:x.editSeq,content_generation:m.content_generation};
  }
  function captureDraft(sid,id,bid){
    const {m,b,x}=locate(sid,id,bid);
    const capture={content_generation:m.content_generation,edit_seq:x.editSeq,state_revision:b.state_revision,edits:[...(x.drafts.get(bid)||[])].map(([name,e])=>({name,descriptor:e.descriptor,edit_seq:e.edit_seq,value:structuredClone(e.value)})),
      auth_epoch:authEpoch,presentation_key:m.presentation_key,identity:m.message_id,descriptors:JSON.stringify(b.controls)};
    const freeze=o=>{if(o&&typeof o==='object'){Object.values(o).forEach(freeze);Object.freeze(o);}return o;};return freeze(capture);
  }
  function draftBarrierValid(sid,id,bid,capture){
    if(!authorized)return false;
    try{const {m,b,x}=locate(sid,id,bid);return capture.auth_epoch===authEpoch&&capture.content_generation===m.content_generation&&capture.edit_seq===x.editSeq&&capture.presentation_key===m.presentation_key&&capture.identity===m.message_id&&capture.descriptors===JSON.stringify(b.controls);}catch{return false;}
  }
  function ackDraft(sid,mid,bid,capture,record){
    const {m,b,x}=locate(sid,mid,bid),conflicts=[],cleared=[];
    if(!authorized||capture.auth_epoch!==authEpoch||capture.content_generation!==m.content_generation||m.native_identity!=='verified'||String(mid)!==m.message_id||record?.session_id!==sid||String(record.message_id)!==m.message_id||record.run_id!==m.run_id||record.content!==m.content)return {cleared,conflicts:['identity_or_generation']};
    const saved=record.blocks?.find(b=>b.block_id===bid);
    if(!saved||saved.state_revision<b.state_revision)return {cleared,conflicts:['stale_revision']};
    // Caller supplies only authenticated GET results. Restore preserves newer edits.
    const confirmed=structuredClone(record);
    for(const block of confirmed.blocks||[])if(block.committed_state)block.state=block.committed_state;
    restore(confirmed,{provenance:'core'});
    const now=locate(sid,mid,bid),edits=now.x.drafts.get(bid);
    for(const edit of capture.edits){const current=edits?.get(edit.name);if(current?.edit_seq!==edit.edit_seq)continue;
      if(now.b.controls[edit.name]?.descriptor!==edit.descriptor){current.conflict=true;conflicts.push(edit.name);continue;}
      const committed=saved.committed_state||saved.state;
      const value=current.type==='Checklist'?committed.__cl[edit.name]:committed[edit.name];
      if(JSON.stringify(value)!==JSON.stringify(edit.value)){conflicts.push(edit.name);continue;}
      edits.delete(edit.name);cleared.push(edit.name);
    }
    if(cleared.length)now.x.draftVersion++;
    emit(now.m,'ack');return {cleared,conflicts};
  }
  function invalidateAuthority(){
    authEpoch++;authorized=false;
    for(const m of messages){const x=meta(m);if(x.work&&x.compileId)observe({phase:'parse_cancel',at:performance.now(),job_id:x.compileId,presentation_key:m.presentation_key,through_event_id:x.compileCursor,reason:'authority_retired'});x.work=null;}
    messages.clear();aliases.clear();runs.clear();
  }
  return {prepare,consume,bindIdentity,snapshot,restore,setControl,editControl,controlView,captureDraft,ackDraft,draftBarrierValid,invalidateAuthority,restoreAuthority:()=>{authEpoch++;authorized=true;},
    all:()=>[...messages].map(m=>{rebuild(m);return copy(m);})};
}
