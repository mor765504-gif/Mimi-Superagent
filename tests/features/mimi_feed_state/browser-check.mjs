const checks=[];
const check=(name,value)=>{ checks.push({name,status:value?'PASS':'FAIL'}); if(!value) throw new Error(name); };
const pause=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
const post=async(path,body)=>{const r=await fetch('/api/features/mimi_feed_state/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});if(!r.ok)throw new Error('HTTP '+r.status);return r.json();};
const phase=new URL(location.href).searchParams.get('second')?'second_session_reload':'first_session_actions';
let result;
try {
  const start=performance.now();
  while(!window.ui26?.ready&&performance.now()-start<15000) await new Promise(r=>setTimeout(r,25));
  check('U06 and U24 mounted through actual I0 runtime',window.ui26?.mounted.includes('mimi_feed_source')&&window.ui26.mounted.includes('mimi_feed_state'));
  const {ctx}=window.ui26;
  document.querySelector('.shell-mode').textContent='U24 隔离真实 Core / U06 适配 · 合成 RSS fixture · 非 live';
  const list=ctx.prototype.get('FEED'), ids=list.map(f=>f.content_id), A=ids[0], B=ids[1];
  check('four stable source IDs',ids.length===4&&ids.every(id=>id.startsWith('feed:ai_daily:')));
  check('native mascot retained',!!document.querySelector('.hero svg.av'));
  if(phase==='second_session_reload') {
    check('new page reload reads persisted rating/read state',list[0].rate==='up'&&list[0].unread===false&&list[1].unread===false&&list.slice(2).every(f=>f.unread===true));
    await ctx.dispatch('feed',{id:A});
    await ctx.dispatch('feed-state-refresh'); await pause();
    check('persisted rating renders pressed in native detail',document.querySelector('[data-act="rate"][data-v="up"]').getAttribute('aria-pressed')==='true');
  } else {
    check('initial state comes from Core and is unread',list.every(f=>f.unread===true));
    await ctx.dispatch('feed',{id:A});
    await ctx.dispatch('feed-state-refresh'); await pause();
    check('successful U06 detail open is read only after Core receipt',list[0].unread===false&&(await post('get',{content_ids:ids})).unread_count===3);
    let error;try{await ctx.dispatch('feed',{id:'feed:ai_daily:missing'});}catch(e){error=e;}
    check('failed detail does not reduce unread',!!error&&(await post('get',{content_ids:ids})).unread_count===3);
    await post('test-control',{mode:'fail-write'});
    error=null;try{await ctx.dispatch('mark-read',{id:B});}catch(e){error=e;}
    check('actual SQLite write failure keeps unread and exposes retry',!!error&&list[1].unread===true&&document.querySelector('[data-feed-state-status]').textContent.includes('失败'));
    await post('test-control',{mode:'recover'});
    for(const value of ['up','down','down','up']) await ctx.dispatch('rate',{id:A,value});
    await pause();
    check('same choice cancels and subsequent up persists',list[0].rate==='up'&&(await post('get',{content_ids:[A]})).states[0].rating==='up');
    // Narrow only the test's visible source snapshot, preserving original IDs.
    // dispatch captures A/B synchronously; C/D are restored while the real write runs.
    const arriving=list.slice(2);
    ctx.prototype.set('FEED',list.slice(0,2));
    const pending=ctx.dispatch('mark-read',{});
    ctx.prototype.get('FEED').push(...arriving);
    await pending;
    await ctx.dispatch('feed-state-refresh');
    check('all-read snapshot leaves arriving content unread',(await post('get',{content_ids:ids})).unread_count===2&&ctx.prototype.get('FEED').slice(2).every(f=>f.unread));
    await ctx.dispatch('feed-back',{}); await pause();
    check('native list shows two unread markers',document.querySelectorAll('[data-feed-source] i.unread:not(.read)').length===2);
    check('unread summary names explicit scope',document.querySelector('[data-feed-state-status]').textContent.includes('2 条未读'));
  }
  result={status:'PASS',phase,evidence_level:'actual I0/U06/U24/Core isolated application; synthetic saved RSS; no external live',checks};
} catch(error) { result={status:'FAIL',phase,error:error.message,checks}; console.error(error); }
window.u24Result=result;
document.documentElement.dataset.u24Result=result.status;
await post('test-result',result);
if(result.status==='PASS'&&phase==='first_session_actions') location.assign('/?second=1');
