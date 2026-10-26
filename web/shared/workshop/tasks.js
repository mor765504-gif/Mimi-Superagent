// Projection only: no fixed stage numbers or browser lifecycle transitions.
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const esc = escapeHTML;
const clock = value => value == null ? '' : new Date(value * 1000).toLocaleString();

export function projectTasks(snapshot) {
  if (!snapshot || !Array.isArray(snapshot.tasks) || !Array.isArray(snapshot.attempts) ||
      !Array.isArray(snapshot.events) || !Number.isInteger(snapshot.revision)) {
    throw new Error('Invalid authoritative workshop snapshot');
  }
  return snapshot.tasks.map(task => {
    const spec = task.spec;
    const attempts = snapshot.attempts.filter(a => a.task_id === spec.task_id);
    const attempt = attempts.find(a => a.attempt_id === task.current_attempt_id);
    return { ...task, id: spec.task_id, name: spec.goal, owner: attempt?.runner_ref ?? '',
      attempt_id: task.current_attempt_id, attempt, attempts, dependencies: spec.dependencies ?? [],
      revision: snapshot.revision, events: snapshot.events.filter(e => e.task_id === spec.task_id)
        .sort((a,b) => a.seq - b.seq),
      links: (snapshot.links ?? []).filter(l => l.source_task_id === spec.task_id || l.task_id === spec.task_id),
      arts: [...new Set(attempts.flatMap(a => a.result_refs ?? []))] };
  });
}

export function tasksHTML(tasks) {
  return tasks.map(t => `<button class="trow" data-act="tdetail" data-id="${esc(t.id)}"><i class="pip"></i><span class="t"><b>${esc(t.name)}</b><span class="s">${esc(t.owner)} · ${esc(t.state)}</span></span><time>${esc(clock(t.events.at(-1)?.occurred_at ?? t.events.at(-1)?.observed_at))}</time></button>`).join('') || '<p class="ro">没有任务记录。</p>';
}

export function taskSummary(tasks) {
  const counts = new Map();
  tasks.forEach(t => counts.set(t.state, (counts.get(t.state) ?? 0) + 1));
  return `${tasks.length} 包：${[...counts].map(([state,n]) => `${state} ${n}`).join('，')}`;
}

export function taskDetail(t, redoIntent = null) {
  const results = t.attempts.map(a => `<div class="d-h">${esc(a.attempt_id)} · generation ${esc(a.generation)} · ${esc(a.state)}</div><p class="d-p">${esc(a.process_ref ? `PID ${a.process_ref.pid} · ${a.process_ref.start_token}` : '尚无进程身份')}</p><div class="arts">${(a.result_refs ?? []).map(r => `<span class="artchip" style="max-width:100%;height:auto;min-height:32px;overflow-wrap:anywhere">${esc(r)}</span>`).join('')}</div>`).join('');
  const timeline = t.events.map(e => `<li class="done" style="height:auto;min-height:38px;align-items:flex-start;padding:8px 0"><i style="margin-top:6px"></i><span style="min-width:0;overflow-wrap:anywhere">${esc(e.event_type)}${e.payload?.payload?.state ? ` → ${esc(e.payload.payload.state)}` : ''} · #${esc(e.seq)}${e.attempt_id ? ` · ${esc(e.attempt_id)}` : ''}<time style="display:block">${esc(clock(e.occurred_at ?? e.observed_at))}${e.occurred_at == null ? '（记录时间）' : ''}</time></span></li>`).join('');
  const links = t.links.map(l => `<p class="d-p">${esc(l.source_task_id)} / ${esc(l.old_attempt_id)} → ${esc(l.task_id)} / ${esc(l.attempt_id ?? '等待新尝试')}${l.linked ? ` <button data-act="tdetail" data-id="${esc(t.id === l.task_id ? l.source_task_id : l.task_id)}">${t.id === l.task_id ? '查看原任务' : '查看新任务'}</button>` : ''}</p>`).join('');
  const editor = `<details data-redo-editor${redoIntent?.task_spec ? ' open' : ''}><summary class="d-h">换思路重派</summary><label class="d-p" style="display:block">新的任务目标与思路<textarea data-redo-goal rows="5" style="display:block;width:100%;box-sizing:border-box;margin-top:8px;padding:12px;border:1px solid var(--line);border-radius:16px;background:var(--mist);resize:vertical">${esc(redoIntent?.task_spec?.goal ?? t.spec.goal)}</textarea></label><p class="ro">保留原任务的依赖、范围和验收条件，以新思路创建关联任务；旧尝试和证据仍可查看。</p><div class="three two"><button data-act="workshop:redo-cancel" data-id="${esc(t.id)}">取消编辑</button><button class="primary" data-act="workshop:redo-revised" data-id="${esc(t.id)}">${redoIntent?.task_spec ? '继续查询' : '确认重派'}</button></div></details>`;
  return `<div class="d-meta" style="margin-top:4px">${esc(t.id)} · ${esc(t.owner)}</div><div class="d-title">${esc(t.state)}</div><div class="three two tdec"><button data-act="task" data-id="${esc(t.id)}" data-v="collect">收结果</button><button class="primary" data-act="task" data-id="${esc(t.id)}" data-v="redo">${redoIntent ? '继续查询重派' : '按原任务重派'}</button></div><p class="ro">旧尝试确认退出并释放资源后，才会启动新尝试。</p>${editor}<div class="d-h">依赖</div><p class="d-p">${esc(t.dependencies.join('，') || '无执行依赖')}</p><div class="d-h">经过</div><ol class="tl">${timeline}</ol>${results}${links}`;
}

export function taskHTML(t) {
  return `<div class="task"><div class="top"><b>${esc(t.name)}</b><span class="model">${esc(t.owner)}</span></div><p class="d-p">${esc(t.state)} · ${esc(t.attempt_id ?? '尚无尝试')}</p></div>`;
}
