import { GatewayResult, PROTOCOL_VERSION } from '../contracts.mjs';
export { scope, ref, baseUrl } from './fake_transport.mjs';
export const START = Date.parse('2026-10-03T03:00:00Z');
export const reply = (data = {}, outcome = 'ok', gaps = []) => GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:'synthetic-g5',outcome,data:['denied','unavailable','login_required'].includes(outcome)?null:data,coverage_gaps:gaps,evidence:[],error:['denied','unavailable','login_required'].includes(outcome)?{code:outcome,message:'Synthetic failure'}:null});
export function transport(replies = [reply({instances:[]})]) {
  const calls = [];
  return {calls, policy:{}, async ajax(batch) { calls.push(...batch); return batch.map((_,i)=>replies[i] ?? replies[0]); }, async read(route,args) { calls.push({route,args}); throw Error('Unexpected page navigation'); }};
}
export const memoryStore = (initial = {}) => ({value:structuredClone(initial),writes:0,async load(){return structuredClone(this.value);},async save(value){this.writes++;this.value=structuredClone(value);}});
export function pgClient() {
  const calls=[], rows=new Map(); let next=1;
  return {calls, release(){}, async query(sql,params=[]) {
    calls.push({sql,params});
    if(sql.includes('INSERT INTO attendance_posts')) return {rows:[{id:70}]};
    if(sql.includes('INSERT INTO attendance_assets')) {
      const key=JSON.stringify([params[4],params[5],params[10]]), old=rows.get(key);
      const row=old ?? {id:next++,fetch_status:params[12],extraction_status:'extracted'};
      rows.set(key,row);return {rows:[{...row,inserted:!old}]};
    }
    return {rows:[]};
  }};
}
