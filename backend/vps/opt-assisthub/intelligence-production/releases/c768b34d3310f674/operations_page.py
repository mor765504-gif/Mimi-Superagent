"""Small owner feedback page. Token remains only in JS memory; no external assets."""


def render_operations_page():
    return PAGE.encode('utf-8')


PAGE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>AssistHub · 个人安排</title>
<style>
:root{font:16px/1.6 system-ui,-apple-system,sans-serif;color:#182b2b;background:#f4f6f3}*{box-sizing:border-box}body{margin:0}main{max-width:900px;margin:auto;padding:28px 18px 70px}h1{font-size:27px;margin:0}h2{font-size:20px}p{margin:8px 0}.muted{color:#526363;font-size:14px}.card{background:white;border:1px solid #d7e0d8;border-radius:14px;padding:18px;margin-top:18px}.row{width:100%;display:block;text-align:left;padding:15px;background:white;color:inherit;border:0;border-bottom:1px solid #e6ece7;cursor:pointer}.row:last-child{border-bottom:0}.row:hover,.row:focus-visible{background:#edf4ee}.row strong,.row span{display:block}.row span{font-size:14px;color:#536660}button,input{font:inherit}button{border:1px solid #bdcec3;border-radius:8px;padding:9px 14px;background:#eef4ef;cursor:pointer;color:#18382d}button:disabled{opacity:.5;cursor:default}.actions{display:flex;gap:9px;flex-wrap:wrap;margin:16px 0}input{padding:9px;border:1px solid #aebfb5;border-radius:8px;max-width:100%}#notice{white-space:pre-wrap}#notice.error{color:#9a302b}#editor[hidden],button[hidden]{display:none}.tag{font-size:13px;color:#366c50}section>h2{margin-bottom:8px}#list{margin-top:22px}.plan{display:flex;gap:10px;align-items:center;flex-wrap:wrap}a{color:#275b43}
</style></head><body><main>
<p class="tag">ASSISTHUB · 个人安排</p><h1>把下一步安排清楚</h1>
<p class="muted">正式截止与平台提交状态来自课程平台。这里记录你的个人安排，不修改正式截止。<span id="dateZone"></span></p>
<div class="card"><p id="notice" role="status" aria-live="polite">正在读取…</p><button id="reload" type="button">刷新列表</button></div>
<section id="editor" class="card" hidden aria-labelledby="itemTitle"><h2 id="itemTitle"></h2><p id="official"></p><p id="personal"></p>
<p class="muted">“完成”记录个人完成；平台是否提交仍以上方来源状态为准。</p>
<div class="actions" id="actions"><button data-action="complete">完成</button><button data-action="pause">暂停</button><button data-action="not_mine">不归我</button><button data-action="restore">恢复</button></div>
<label for="planned">个人计划时间</label><div class="plan"><input type="datetime-local" id="planned"><button id="plan" type="button">安排计划</button></div><p class="muted" id="timezone"></p>
<div class="actions"><button id="refreshState" type="button">刷新这项状态</button><button id="retry" type="button" hidden>重试同一次操作</button></div></section>
<div id="list"></div>
</main><script>
'use strict';
(() => {
  let token = new URLSearchParams(location.hash.slice(1)).get('token') || '';
  history.replaceState(null, '', location.pathname + location.search);
  // /assisthub/manage -> /assisthub; /manage -> empty prefix.
  const base = location.pathname.replace(/\/manage\/?$/, '');
  const el = id => document.getElementById(id);
  let current = null, revision = null, pending = null, sending = false, loading = false, conflicted = false;
  const statuses = {complete:'已完成',completed:'已完成',paused:'已暂停',not_mine:'不归我',active:'进行中',unrecorded:'未记录',planned:'已安排'};
  const show = (message, error=false) => {el('notice').textContent=message;el('notice').className=error?'error':'';};
  const dateText = value => {if(!value)return '未提供';const d=new Date(value);return Number.isNaN(d.valueOf())?'时间待核验':d.toLocaleString('zh-CN');};
  el('dateZone').textContent='日期按本机时区 '+Intl.DateTimeFormat().resolvedOptions().timeZone+' 显示。';
  el('timezone').textContent='按本机时区 '+Intl.DateTimeFormat().resolvedOptions().timeZone+' 输入。个人计划不改变正式截止。';
  function controls() {
    const blocked=!token||loading||sending||!!pending||revision===null||conflicted;
    document.querySelectorAll('[data-action],#plan,#planned').forEach(x=>x.disabled=blocked);
    el('refreshState').disabled=!current||loading||sending||!!pending;
    el('reload').disabled=!token||loading||sending||!!pending;
    el('retry').hidden=!pending;
    el('retry').disabled=sending||loading;
    document.querySelectorAll('.row').forEach(x=>x.disabled=loading||sending||!!pending);
  }
  async function request(path, options={}) {
    const response=await fetch(base+path,{...options,credentials:'omit',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',headers:{'Authorization':'Bearer '+token,...options.headers}});
    let body=null;
    try {body=await response.json();} catch (_) {}
    return {response,body};
  }
  async function state() {
    if(!current||pending)return;
    loading=true;revision=null;controls();
    try {
      const {response,body}=await request('/v1/feedback/state?kind='+encodeURIComponent(current.kind)+'&target_id='+encodeURIComponent(current.id));
      if(!response.ok||!body||!body.personal)throw new Error('无法读取个人状态，请重试或使用新的管理链接。');
      const p=body.personal;
      if(!Number.isInteger(p.revision)||p.revision<0)throw new Error('个人状态版本无效，暂时不能修改。');
      revision=p.revision;conflicted=false;
      el('personal').textContent='个人状态：'+(revision===0?'未记录':(statuses[p.personal_status]||p.personal_status||'未记录'))+' · 计划时间：'+dateText(p.planned_at);
      show('已读取当前个人状态。点击按钮才会保存修改。');
    }catch(error){show(error.message,true);}finally{loading=false;controls();}
  }
  async function select(item) {
    if(pending||sending||loading)return;
    current=item;revision=null;conflicted=false;el('planned').value='';el('editor').hidden=false;
    el('itemTitle').textContent=item.title;
    el('official').textContent=(item.kind==='assignment'?'正式截止：':'任务截止：')+dateText(item.due_at)+(item.kind==='assignment'?' · 平台提交状态：'+(item.submission_status||'未知'):' · 来源任务状态：'+(item.status||'未知'));
    el('personal').textContent='正在读取个人状态…';
    el('editor').scrollIntoView({behavior:'smooth',block:'start'});await state();
  }
  function addGroup(title,items) {
    const section=document.createElement('section'),heading=document.createElement('h2'),box=document.createElement('div');
    heading.textContent=title;box.className='card';box.style.padding='0';section.append(heading,box);
    items.forEach(item=>{const button=document.createElement('button'),name=document.createElement('strong'),detail=document.createElement('span');button.type='button';button.className='row';name.textContent=item.title;detail.textContent=(item.kind==='assignment'?'正式截止：':'任务截止：')+dateText(item.due_at)+(item.kind==='assignment'?' · 平台：'+(item.submission_status||'未知'):' · '+(item.status||'未知'));button.append(name,detail);button.addEventListener('click',()=>select(item));box.append(button);});
    section.append(box);el('list').append(section);
  }
  async function list() {
    if(pending||sending||loading)return;
    loading=true;controls();show('正在读取课程与任务…');
    try {
      const {response,body}=await request('/v1/secretary/brief?limit=100');
      if(!response.ok||!body)throw new Error('读取失败。管理链接可能已失效，请使用新的链接。');
      el('list').replaceChildren();const groups=new Map();
      const sortNow=Date.now();
      const deadlineOrder=item=>{const time=item.due_at?new Date(item.due_at).valueOf():NaN;return Number.isNaN(time)?[1,0]:time>=sortNow?[0,time]:[2,-time];};
      const orderedAssignments=[...(body.assignments||[])].sort((a,b)=>{const x=deadlineOrder(a),y=deadlineOrder(b);return x[0]-y[0]||x[1]-y[1];});
      for(const a of orderedAssignments){if(!a.assignment_id)continue;const group=a.course_name||'未分组课程';if(!groups.has(group))groups.set(group,[]);groups.get(group).push({...a,id:a.assignment_id,kind:'assignment',title:a.title||'未命名作业'});}
      groups.forEach((items,name)=>addGroup(name,items));
      const tasks=(body.tasks||[]).filter(t=>t.id).map(t=>({...t,kind:'task',title:t.title||'未命名任务'}));if(tasks.length)addGroup('现有个人任务',tasks);
      show(groups.size||tasks.length?'选择一项，查看个人状态并安排下一步。':'当前没有可显示的课程作业或任务。');
    }catch(error){show(error.message,true);}finally{loading=false;controls();}
  }
  async function submit(action) {
    if(!current||revision===null||pending||sending||loading||conflicted)return;
    let planned;
    if(action==='plan') {const input=el('planned').value;if(!input){show('请先输入个人计划时间。',true);return;}const d=new Date(input);if(Number.isNaN(d.valueOf())){show('计划时间无效。',true);return;}planned=d.toISOString();}
    pending={kind:current.kind,target_id:current.id,action,expected_revision:revision,idempotency_key:crypto.randomUUID()};
    if(planned)pending.planned_at=planned;
    await sendPending();
  }
  async function sendPending() {
    if(!pending||sending)return;
    sending=true;controls();show('正在保存，请稍候…');
    try {
      const {response,body}=await request('/v1/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pending)});
      if(response.status===409){pending=null;conflicted=true;revision=null;show('状态已发生变化，未自动覆盖。请点击“刷新这项状态”后重新决定。',true);}
      else if(response.ok&&body){pending=null;sending=false;await state();show('已保存个人安排。正式截止保持来源记录。');}
      else if(response.status>=400&&response.status<500&&![408,425,429].includes(response.status)){pending=null;show('操作未获接受（'+response.status+'）。请刷新状态后再决定。',true);revision=null;}
      else {show('结果尚不确定。请点击“重试同一次操作”，会沿用同一个操作编号，避免重复修改。请勿关闭或刷新页面。',true);}
    }catch(_){show('网络中断，结果尚不确定。请重试同一次操作；操作编号已保留在本页内存中，请勿关闭或刷新页面。',true);}
    finally{sending=false;controls();}
  }
  el('reload').addEventListener('click',list);el('refreshState').addEventListener('click',state);el('retry').addEventListener('click',sendPending);el('plan').addEventListener('click',()=>submit('plan'));
  document.querySelectorAll('[data-action]').forEach(b=>b.addEventListener('click',()=>submit(b.dataset.action)));
  if(!token){show('此页面缺少管理令牌。请从 AssistHub 获取新的个人管理链接；不要把令牌粘贴到页面或分享给他人。',true);controls();}
  else list();
})();
</script></body></html>'''
