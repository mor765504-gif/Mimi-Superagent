import { CATALOG_VERSION } from './genui/catalog.js';
import { extractBlocks, compileBlock } from './genui/blocks.js';
import { guBuild, guN, guV } from './genui/renderer.js';

const key=(s,m)=>JSON.stringify([s,m]);
const failed=p=>p.interrupted===true||p.cancelled===true||p.unfinished===true||p.failed===true||Boolean(p.error);
export function createBlockStore({onChange=()=>{}}={}) {
  const messages=new Map(), runs=new Map(), seen=new Map();
  function rebuild(m) {
    const extracted=extractBlocks(m.content), old=new Map(m.blocks.map(b=>[b.block_id,b]));
    m.text=extracted.text;
    m.blocks=extracted.blocks.map(b=>{
      const prior=old.get(b.block_id);
      const status=m.failure || (m.terminal==='completed' && m.final_received && b.closed?'complete':m.terminal==='completed'?'incomplete':'streaming');
      const block=compileBlock({...b,session_id:m.session_id,message_id:m.message_id,run_id:m.run_id,
        catalog_version:prior?.catalog_version||CATALOG_VERSION,status,state_revision:prior?.state_revision||0,
        // Controls are inert until completion. Final content must correct partial initial values too.
        state:prior?.state_revision?prior.state:{__cl:{}}});
      if(block.status==='complete'&&!block.valid) block.status='invalid';
      return block;
    });
    onChange(snapshot(m.session_id,m.message_id));
  }
  function consume(event) {
    if(!event||typeof event.name!=='string'||!event.payload) throw new TypeError('Expected U01 {name,payload} event');
    const p=event.payload, name=event.name;
    if(!p.session_id||!p.run_id) return false;
    const rk=key(p.session_id,p.run_id);
    const seq=p.seq;
    if(Number.isInteger(seq)) { const set=seen.get(rk)||new Set(); if(set.has(seq)) return false; set.add(seq); seen.set(rk,set); }
    const message_id=p.message_id || p.message?.id || runs.get(rk);
    if(!message_id) return false;
    if(!['message.started','assistant.delta','assistant.completed','run.completed','run.failed','run.cancelled','error','done'].includes(name)) return false;
    runs.set(rk,message_id);
    const mk=key(p.session_id,message_id);
    let m=messages.get(mk);
    if(!m) { m={session_id:p.session_id,message_id,run_id:p.run_id,content:'',text:'',blocks:[],final_received:false,terminal:null,failure:null}; messages.set(mk,m); }
    if(m.run_id!==p.run_id) return false;
    if(Number.isInteger(seq)) { if(Number.isInteger(m.last_seq)&&seq<=m.last_seq) return false; m.last_seq=seq; }
    if(name==='assistant.delta') { if(m.final_received||m.terminal) return false; if(typeof p.delta!=='string') return false; m.content+=p.delta; }
    if(name==='assistant.completed') { if(typeof p.content!=='string') return false; m.content=p.content; m.final_received=true; if(failed(p)) m.failure=p.cancelled||p.interrupted?'cancelled':'failed'; }
    if(name==='run.completed') { m.terminal='completed'; if(failed(p)) m.failure=p.cancelled||p.interrupted?'cancelled':'failed'; }
    if(name==='run.failed'||name==='error') { m.terminal='failed'; m.failure='failed'; }
    if(name==='run.cancelled') { m.terminal='cancelled'; m.failure='cancelled'; }
    if(name==='done'&&!m.terminal) { m.terminal='interrupted'; m.failure='interrupted'; }
    rebuild(m); return true;
  }
  function snapshot(session_id,message_id) {
    const m=messages.get(key(session_id,message_id)); return m?structuredClone(m):null;
  }
  function restore(record) {
    if(!record?.session_id||!record.message_id||typeof record.content!=='string') throw new TypeError('Invalid block history');
    const m=structuredClone(record);
    m.blocks=(m.blocks||[]).map(b=>({block_id:b.block_id,state:b.state,state_revision:b.state_revision,catalog_version:b.catalog_version}));
    messages.set(key(m.session_id,m.message_id),m); if(m.run_id) runs.set(key(m.session_id,m.run_id),m.message_id);
    rebuild(m); return snapshot(m.session_id,m.message_id);
  }
  function setControl(sid,mid,bid,name,value,expected_revision) {
    const m=messages.get(key(sid,mid)), b=m?.blocks.find(b=>b.block_id===bid);
    if(!b?.actions_enabled) throw new Error('UI block is not complete and valid');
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
  return {consume,snapshot,restore,setControl,all:()=>[...messages.values()].map(m=>snapshot(m.session_id,m.message_id))};
}
