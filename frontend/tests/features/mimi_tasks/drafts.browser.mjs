// Browser fixture check of actual I0/U03/U04 render/action code; no domain fake.
import {createRuntime} from './shell/runtime.js';
import {mountPrototype} from './shell/prototype.js';
import today from './features/mimi_today_brief/feature.js';
import tasks from './features/mimi_tasks/feature.js';
import {auth,tracking,brief} from './models.js';
const results=[];
function assert(value,name){if(!value)throw Error(name);results.push({name,status:'PASS'});}
const settle=()=>new Promise(resolve=>setTimeout(resolve,60));
try {
 const root=document.querySelector('#app');
 const http=async(path,options)=>{
  if(options && (options.method || 'GET').toUpperCase() !== 'GET')throw Error('Draft check must not mutate a domain');
  if(path==='/api/features/mimi_tasks/items')return structuredClone(tracking);
  if(path==='/api/features/mimi_today_brief/today')return structuredClone(brief);
  throw Error('Unexpected HTTP port '+path);
 };
 let runtime;
 runtime=createRuntime({root,http,auth,fixture:false,ui:{toast(){},refresh(){runtime.ctx.prototype.call('renderPanel');}}});
 runtime.attachPrototype(mountPrototype(runtime.ctx));
 await runtime.mount(today,'mimi_today_brief');await runtime.mount(tasks,'mimi_tasks');
 const ctx=runtime.ctx;
 ctx.prototype.call('showPanelWide');await settle();
 const first=tracking.items.find(i=>i.title==='First task'), second=tracking.items.find(i=>i.title==='Second task');
 await ctx.dispatch('more-track');
 await ctx.dispatch('track-details',{id:first.id});
 const input=document.querySelector('form[data-tracking-form=snooze] input');
 input.value='2026-12-01';input.dispatchEvent(new Event('input',{bubbles:true}));
 await ctx.dispatch('today-refresh');await settle();
 assert(document.querySelector('form[data-tracking-form=snooze] input')?.value==='2026-12-01','unsent task draft survives actual U03 repaint');
 await ctx.dispatch('track-details',{id:second.id});
 assert(document.querySelector('form[data-tracking-form=reschedule_task] input')?.value==='2026-10-26','task drafts do not overwrite another task due date');
 await ctx.dispatch('waiting-new');
 const field=document.querySelector('form[data-tracking-form=record_waiting] input[name=subject]');
 field.value='Keep this waiting draft';field.dispatchEvent(new Event('input',{bubbles:true}));
 await ctx.dispatch('today-refresh');await settle();
 assert(document.querySelector('form[data-tracking-form=record_waiting] input[name=subject]')?.value==='Keep this waiting draft','waiting draft survives actual U03 repaint');
 const template=await import('./features/mimi_tasks/view.js');
 const section=document.createElement('div');
 section.innerHTML=template.renderTracking({items:tracking.items.map(i=>({...i,done:true})),asOf:tracking.as_of,isPending:()=>false},{expanded:true,loaded:true,drafts:{}});
 assert(section.querySelector('.empty-line')?.textContent==='都处理完了。','all completed entries retain native completion message');
 runtime.dispose();
 document.body.innerHTML='<pre id="u04-result" data-status="PASS"></pre>';
 document.querySelector('pre').textContent=JSON.stringify({status:'PASS',stage:'browser_fixture_final_drafts',checks:results});
} catch(error) {
 document.body.innerHTML='<pre id="u04-result" data-status="FAIL"></pre>';
 document.querySelector('pre').textContent=JSON.stringify({status:'FAIL',checks:results,error:error.stack});
}
