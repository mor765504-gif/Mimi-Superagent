import { CATALOG_VERSION } from './genui/catalog.js';
import { extractBlocks, compileBlock } from './genui/blocks.js';
import { guBuild, guN, guV } from './genui/renderer.js';

const key=(s,m)=>JSON.stringify([s,m]);
const failed=p=>p.interrupted===true||p.cancelled===true||p.unfinished===true||p.failed===true||Boolean(p.error);
const hasID=v=>v!==null&&v!==undefined&&v!=='';
export function createBlockStore({onChange=()=>{}}={}) {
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
  function rebuild(m) {
    const extracted=extractBlocks(m.content), old=new Map(m.blocks.map(b=>[b.block_id,b]));
    m.text=extracted.text;
    m.blocks=extracted.blocks.map(b=>{
      const prior=old.get(b.block_id);
      const status=m.failure || (m.terminal==='completed' && m.final_received && b.closed?'complete':m.terminal==='completed'?'incomplete':'streaming');
      const block=compileBlock({...b,session_id:m.session_id,message_id:m.message_id,run_id:m.run_id,
        stream_message_id:m.stream_message_id,native_identity:m.native_identity,presentation_key:m.presentation_key,
        catalog_version:prior?.catalog_version||CATALOG_VERSION,status,state_revision:prior?.state_revision||0,
        state:prior?.state_revision?prior.state:{__cl:{}}});
      if(block.status==='complete'&&!block.valid) block.status='invalid';
      return block;
    });
    onChange(copy(m));
  }
  function bindIdentity(p) {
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
    m.message_id=canonical;m.native_identity='verified';index(m);rebuild(m);return true;
  }
  function consume(event) {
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
    const seq=p.seq;
    if(Number.isInteger(seq)&&Number.isInteger(m.last_seq)&&seq<=m.last_seq)return false;
    if(name==='assistant.delta'&&(m.final_received||m.terminal||typeof p.delta!=='string'))return false;
    if(name==='assistant.completed'&&(typeof p.content!=='string'||m.terminal))return false;
    if(Number.isInteger(seq))m.last_seq=seq;
    // Wire message_id is unchanged by U01. Only its additive native metadata binds it.
    if(p.native_identity==='verified'&&hasID(p.native_message_id)) {
      bindIdentity({origin_session_id:origin,session_id:p.session_id,run_id:p.run_id,
        stream_message_id:m.stream_message_id,message_id:p.native_message_id,native_identity:'verified'});
    } else if(m.native_identity!=='verified'&&p.native_identity==='unavailable')m.native_identity='unavailable';
    if(name==='assistant.delta')m.content+=p.delta;
    if(name==='assistant.completed') {m.content=p.content;m.final_received=true;if(failed(p))m.failure=p.cancelled||p.interrupted?'cancelled':'failed';}
    if(name==='run.completed') {m.terminal='completed';if(failed(p))m.failure=p.cancelled||p.interrupted?'cancelled':'failed';}
    if(name==='run.failed'||name==='error') {m.terminal='failed';m.failure='failed';}
    if(name==='run.cancelled') {m.terminal='cancelled';m.failure='cancelled';}
    if(name==='done'&&!m.terminal) {m.terminal='interrupted';m.failure='interrupted';}
    rebuild(m);return true;
  }
  function snapshot(session_id,message_id) { return copy(find(session_id,message_id)); }
  function restore(record,{provenance}={}) {
    if(!record?.session_id||!hasID(record.message_id??record.stream_message_id)||typeof record.content!=='string')throw new TypeError('Invalid block history');
    const m=structuredClone(record);
    m.origin_session_id ||= m.session_id;
    const trusted=provenance==='core'||provenance==='native-history';
    m.native_identity=trusted&&record.native_identity==='verified'&&hasID(record.message_id)?'verified':'pending';
    if(m.native_identity==='verified')m.message_id=String(m.message_id);
    // Keep an unproven ID as an inert locator only. It cannot authorize any operation.
    m.stream_message_id ??= m.native_identity==='verified'?null:m.message_id;
    const prior=find(m.session_id,m.message_id)||(hasID(m.stream_message_id)?find(m.session_id,m.stream_message_id):null);
    if(prior) {m.run_id ??= prior.run_id;m.origin_session_id=prior.origin_session_id;}
    if(prior&&(prior.run_id!==m.run_id||prior.session_id!==m.session_id))throw new Error('History identity conflict');
    if(prior?.native_identity==='verified'&&m.native_identity==='verified'&&prior.message_id!==m.message_id)throw new Error('History canonical identity conflict');
    m.presentation_key=prior?.presentation_key||m.presentation_key||key(m.origin_session_id,[m.run_id,m.stream_message_id??m.message_id]);
    if(!trusted) {m.terminal=null;m.final_received=false;}
    if(prior&&provenance==='native-history') {
      m.terminal=prior.terminal;m.failure=prior.failure;m.final_received=prior.final_received;
      m.blocks=prior.blocks;m.last_seq=prior.last_seq;
    }
    if(prior&&provenance==='core'&&Number.isInteger(prior.last_seq)&&(!Number.isInteger(m.last_seq)||m.last_seq<prior.last_seq)) {
      m.content=prior.content;m.final_received=prior.final_received;m.terminal=prior.terminal;
      m.failure=prior.failure;m.last_seq=prior.last_seq;
    }
    m.blocks=(m.blocks||[]).map(b=>({block_id:b.block_id,state:b.state,state_revision:b.state_revision,catalog_version:b.catalog_version}));
    if(prior) {
      // A late history read must not roll a newer persisted control revision back.
      m.blocks=m.blocks.map(b=>{const old=prior.blocks.find(o=>o.block_id===b.block_id);return old?.state_revision>b.state_revision?old:b});
      messages.delete(prior);
      for(const [k,v]of aliases)if(v===prior)aliases.delete(k);
      m.stream_message_id ??= prior.stream_message_id;
    }
    messages.add(m);index(m);
    const locator=m.message_id;
    if(m.native_identity!=='verified'){m.message_id=null;if(hasID(locator))aliases.set(key(m.session_id,locator),m);}
    rebuild(m);return copy(m);
  }
  function setControl(sid,mid,bid,name,value,expected_revision) {
    const m=find(sid,mid), b=m?.blocks.find(b=>b.block_id===bid);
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
      if(!Number.isInteger(value)||value<0||value>=b.state.__cl[name].length) throw new Error('Invalid checklist index');
      b.state.__cl[name][value]=!b.state.__cl[name][value];
    } else throw new Error('Not a local control');
    b.state_revision++; rebuild(m); return snapshot(sid,mid).blocks.find(b=>b.block_id===bid);
  }
  return {consume,bindIdentity,snapshot,restore,setControl,all:()=>[...messages].map(copy)};
}
