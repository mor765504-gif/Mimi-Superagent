// Inserted ONLY into the disposable native browser harness. All HTTP responses
// are real; the wrapper delays their delivery without replacing bytes/status.
await evaluate(`(()=>{
 window.__firstApp=document.querySelector('iframe.gu-app');window.__firstWindow=window.__firstApp.contentWindow;
 window.__appBoot=Object.keys(window.__appTicks)[0];window.__tickBefore=window.__appTicks[window.__appBoot];
 window.__slider=document.querySelector('[data-gu-slider]');window.__canonical=window.__slider.dataset.messageId;
 const originalFetch=window.fetch.bind(window),s=window.__u14Queue={versions:[],readVersions:[],releases:[],completed:[],turns:[],puts:[]};
 window.fetch=async(input,init={})=>{
  const url=new URL(input?.url??String(input),location.href),method=(init.method||'GET').toUpperCase();
  if(url.pathname==='/api/features/gu_renderer/state'&&method==='PUT')s.versions.push(JSON.parse(init.body).expected_version);
  if(url.pathname==='/api/features/gu_actions/turns'&&method==='POST')s.turns.push(JSON.parse(init.body));
  const response=await originalFetch(input,init);
  if(url.pathname==='/api/features/gu_renderer/state'&&method==='PUT')s.puts.push({status:response.status,body:await response.clone().json()});
  if(url.pathname==='/api/features/gu_renderer/blocks'&&url.searchParams.get('message_id')===window.__canonical){
   const body=await response.clone().json();s.readVersions.push(body.record?.blocks[0]?.state_revision);
   await new Promise(resolve=>s.releases.push(resolve));
  }
  return response;
 };
 const ctx=ui26.ctx,d={...window.__slider.dataset},el=document.querySelector('[data-act="gu-btn"]'),button={dataset:{...el.dataset}};
 const first=ctx.dispatch('gu:slider',{dataset:d,value:4}).then(r=>{s.completed.push(r.record.blocks[0].state_revision);return r});
 const second=ctx.dispatch('gu:slider',{dataset:d,value:5}).then(r=>{s.completed.push(r.record.blocks[0].state_revision);return r});
 s.done=Promise.allSettled([first,second,ctx.dispatch('gu-btn',button),ctx.dispatch('gu-btn',button)]).then(results=>{s.results=results.map(r=>({status:r.status,error:r.reason?.message,revision:r.value?.record?.blocks[0]?.state_revision}));return true});
 s.restoreFetch=()=>window.fetch=originalFetch;return true;
})()`);
for(let i=0;i<100;i++){if(await evaluate('window.__u14Queue.releases.length===1'))break;await delay(50)}
await check('delayed real Core readback holds first control and queued turn',`JSON.stringify(window.__u14Queue.versions)==='[0]' && window.__u14Queue.completed.length===0 && window.__u14Queue.turns.length===0 && window.__u14Queue.readVersions[0]===1`);
await evaluate('window.__u14Queue.releases[0]();true');
for(let i=0;i<100;i++){if(await evaluate('window.__u14Queue.releases.length===2'))break;await delay(50)}
await check('second real PUT uses acknowledged revision 1 and still holds turn',`JSON.stringify(window.__u14Queue.versions)==='[0,1]' && JSON.stringify(window.__u14Queue.completed)==='[1]' && window.__u14Queue.turns.length===0 && window.__u14Queue.readVersions[1]===2`);
await evaluate('window.__u14Queue.releases[1]();window.__u14Queue.done');
await check('both real PUTs return after trusted readback and duplicate turn claims once at revision 2',`window.__u14Queue.results.every(r=>r.status==='fulfilled') && JSON.stringify(window.__u14Queue.completed)==='[1,2]' && window.__u14Queue.turns.length===1 && window.__u14Queue.turns[0].state_revision===2 && window.__u14Queue.puts.every(r=>r.status===200)`);
await check('U13 projects real Core revision 2 without duplicate block or App',`(()=>{const m=Object.values(ui26.ctx.prototype.get('THREADS')).flat().find(m=>m.session_id==='session-a'&&m.message_id===window.__canonical);return m.ui.blocks[0].state_revision===2 && m.ui.blocks[0].state.hours===5 && window.__firstApp.isConnected && window.__firstWindow===window.__firstApp.contentWindow && document.querySelectorAll('iframe.gu-app').length===1})()`);
await writeFile(path.join(out,'queue-trace.json'),JSON.stringify(await evaluate(`({versions:__u14Queue.versions,readVersions:__u14Queue.readVersions,completed:__u14Queue.completed,turns:__u14Queue.turns,puts:__u14Queue.puts,results:__u14Queue.results})`),null,2)+'\n');
await evaluate('window.__u14Queue.restoreFetch();true');
