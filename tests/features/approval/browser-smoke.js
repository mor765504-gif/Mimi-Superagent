import {createRuntime} from '/web/shell/runtime.js';
import {mountPrototype} from '/web/shell/prototype.js';
import feature from '/web/features/approval/feature.js';
const checks=[];
async function http(path,options={}) {
 const r=await fetch(path,{method:options.method||'GET',headers:{'Content-Type':'application/json'},body:options.body?JSON.stringify(options.body):undefined});
 const data=await r.json();if(!r.ok)throw Object.assign(new Error(data.error.message),{status:r.status,code:data.error.code});return data;
}
const {auth}=await http('/api/context');
const rt=createRuntime({http,root:document.querySelector('#app'),auth,fixture:true,ui:{toast:text=>checks.push({toast:text}),refresh(){}}});
rt.attachPrototype(mountPrototype(rt.ctx));
rt.ctx.prototype.set('THREADS',{mimi:[1,2,3].map(i=>({id:'m'+i,message_id:'m'+i,session_id:'s1',who:'mimi',text:'隔离审批 '+i,t:'测试',ask:{no:'先不做',yes:'执行',doneYes:'原型旧文案不得出现',doneNo:'原型旧文案不得出现'}}))});
rt.ctx.prototype.call('go','mimi');await rt.mount(feature,'approval');rt.ctx.emit('approval:pending',{session_id:'s1',run_id:'r1'});
const banner=document.createElement('p');banner.textContent='U11 隔离 Core 应用 · Hermes protocol fixture · 非 live';banner.setAttribute('role','status');document.body.append(banner);
const wait=async predicate=>{const until=Date.now()+5000;while(!predicate()){if(Date.now()>until)throw new Error('Browser condition timeout');await new Promise(r=>setTimeout(r,20));}};
const card=id=>document.querySelector(`[data-approval-id="${id}"]`);
function assert(value,label){if(!value)throw new Error(label);checks.push({status:'PASS',label});}
window.smoke={checks,ready:false,bindings:[],receipts:[]};
try {
 await wait(()=>card('a1')&&card('a3'));
 window.smoke.bindings=(await http('/api/features/approval/items?session_id=s1')).items.map(({approval_id,session_id,run_id,request_id,message_id})=>({approval_id,session_id,run_id,request_id,message_id}));
 assert(card('a3').textContent.includes('已过期，未执行'),'expired is not executed');
 const approve=card('a1').querySelector('[data-act="decide"][data-v="once"]');approve.click();approve.click();
 await wait(()=>card('a1').textContent.includes('已授权'));
 let evidence=await http('/api/test/evidence');assert(evidence.calls.length===1&&evidence.effects.length===0,'duplicate clicks authorize once without claiming execution');
 card('a1').querySelector('[data-act="undo"]').click();await wait(()=>card('a1').textContent.includes('已撤回'));
 await http('/api/test/execute',{method:'POST',body:{approval_id:'a1'}});
 evidence=await http('/api/test/evidence');assert(evidence.effects.length===0,'cancelled action cannot execute');
 card('a2').querySelector('[data-act="decide"][data-v="once"]').click();await wait(()=>card('a2').textContent.includes('已授权'));
 const executed=await http('/api/test/execute',{method:'POST',body:{approval_id:'a2'}});
 evidence=await http('/api/test/evidence');
 assert(evidence.effect_details.some(x=>x.name==='effect2'&&x.content==='approved effect'),'actual isolated effect file readback');
 window.smoke.receipts.push({approval_id:executed.approval_id,session_id:executed.session_id,run_id:executed.run_id,request_id:executed.request_id,receipt:executed.receipt,effect_readback:evidence.effect_details});
 card('a2').querySelector('[data-act="approval-refresh"]').click();await wait(()=>card('a2').textContent.includes('已完成'));
 card('a2').querySelector('[data-act="undo"]').click();await wait(()=>card('a2').textContent.includes('补偿已完成'));
 evidence=await http('/api/test/evidence');assert(evidence.effects.length===0&&card('a2').textContent.includes('原执行记录保留'),'compensation removes isolated effect and preserves execution fact');
 card('a2').querySelector('[data-act="approval-stop"]').click();await wait(()=>card('a2').textContent.includes('正在停止原运行'));
 evidence=await http('/api/test/evidence');assert(evidence.calls.at(-1).path==='/v1/runs/r1/stop','stop targets the original native run');
 assert(!document.querySelector('#thread').textContent.includes('原型旧文案'),'native success fixture text is replaced');
 window.smoke.ready=true;window.smoke.status='PASS';
} catch(error){window.smoke.error=error.message;window.smoke.status='FAIL';console.error(error);}
console.log('U11_BROWSER_SMOKE',JSON.stringify(window.smoke));
