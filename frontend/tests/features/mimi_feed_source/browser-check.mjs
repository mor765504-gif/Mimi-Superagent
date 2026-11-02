const checks = [];
const pause = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
function check(name, value) { checks.push({ name, status: value ? 'PASS' : 'FAIL' }); if (!value) throw new Error(name); }
async function control(mode) { await fetch('/api/features/mimi_feed_source/test-source', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode }) }); }
try {
  const started = performance.now();
  while (!window.ui26?.ready && performance.now() - started < 15000) await new Promise(resolve => setTimeout(resolve, 25));
  check('U06 mounted through actual I0 native runtime', window.ui26?.mounted.includes('mimi_feed_source'));
  const { ctx } = window.ui26;
  const banner = document.querySelector('.shell-mode');
  banner.textContent = 'U06 隔离来源 fixture · RSS / 固定 B站产物格式 · 无 Hermes/外部抓取';
  const ids = ctx.prototype.get('FEED').map(f => f.content_id);
  const rssIds = ctx.prototype.get('FEED').filter(f => f.provider === 'ai_daily').map(f => f.content_id);
  const biliItem = ctx.prototype.get('FEED').find(f => f.native_key === 'BV1test123');
  check('actual RSS fixture projects four real adapter items', rssIds.length === 4 && document.querySelectorAll('[data-feed-source] [data-act="feed"]').length === 6);
  check('pinned producer-shaped cumulative report projects two Bilibili items', ids.length === 6 && biliItem?.title === '可复现研究方法' && biliItem.author === '研究者甲');
  check('native mascot retained', !!document.querySelector('.hero svg.av'));
  check('artifact is explicitly unknown freshness', document.querySelector('[data-feed-source]').textContent.includes('新鲜度未知'));
  ctx.prototype.call('showPanelWide');
  await pause();
  check('native list title retains readable width beside compact status', document.querySelector('[data-feed-source] .item .t').getBoundingClientRect().width > 100);
  ctx.prototype.get('FEED')[0].unread = true;
  await ctx.dispatch('feed', { id: ids[0] });
  await pause();
  check('detail retains native title/summary and missing-field labels', document.querySelector('#p-body').textContent.includes('作者未知') && document.querySelector('#p-body').textContent.includes('发布时间未知') && document.querySelector('#p-body .d-title').textContent.includes('Model-X'));
  check('original source is clickable', document.querySelector('#p-body a.src').href === 'https://example.com/x');
  check('opening does not change U24 read state', ctx.prototype.get('FEED')[0].unread === true);
  const history = document.querySelector('#thread').innerHTML;
  let failure;
  try { await ctx.dispatch('share', { id: ids[0] }); } catch (error) { failure = error; }
  await pause();
  check('missing U01 rejects without a prototype success message', failure?.code === 'FEATURE_UNAVAILABLE' && document.querySelector('#thread').innerHTML === history);
  check('share failure stays visible', document.querySelector('#p-body [role="alert"]')?.textContent.includes('尚未连接'));
  document.querySelector('#sub-back').click();
  await pause();
  check('native back restores list', document.querySelectorAll('[data-feed-source] [data-act="feed"]').length === 6);
  await ctx.dispatch('feed', { id: biliItem.content_id });
  await pause();
  check('producer title author transcript and points reach actual detail renderer', document.querySelector('#p-body .d-title').textContent === biliItem.title && document.querySelector('#p-body').textContent.includes('研究者甲') && document.querySelector('#p-body .d-p').textContent === '先固定输入，再比较实际输出。' && document.querySelector('#p-body .d-list').textContent.includes('保留失败证据'));
  check('Bilibili detail has original URL and truthful unknown publication time', document.querySelector('#p-body a.src').href === biliItem.url && document.querySelector('#p-body').textContent.includes('发布时间未知'));
  check('producer artifact provenance survives HTTP and frontend projection', biliItem.provenance.artifact === 'digests/first.md' && biliItem.provenance.report === 'reports.md' && biliItem.provenance.runtime_version === 'e49f38bce1d83c54bb26716f95f362b343be631a');
  let biliFailure;
  try { await ctx.dispatch('share', { id: biliItem.content_id }); } catch (error) {
    biliFailure = error;
  }
  check('Bilibili share propagates actual missing U01 without a success message', biliFailure?.code === 'FEATURE_UNAVAILABLE' && document.querySelector('#thread').innerHTML === history && document.querySelector('#p-body [role="alert"]')?.textContent.includes('尚未连接'));
  await control('revise');
  await ctx.dispatch('feed-refresh');
  check('actual saved RSS resync revises title without changing IDs', JSON.stringify(ctx.prototype.get('FEED').filter(f => f.provider === 'ai_daily').map(f => f.content_id)) === JSON.stringify(rssIds) && ctx.prototype.get('FEED')[0].title.includes('修订公司名称'));
  check('cumulative Bilibili title/order revision keeps native IDs and provenance', JSON.stringify(ctx.prototype.get('FEED').map(f => f.content_id).sort()) === JSON.stringify([...ids].sort()) && ctx.prototype.get('FEED').find(f => f.content_id === biliItem.content_id).provenance.artifact === 'digests/latest.md');
  await ctx.dispatch('feed', { id: biliItem.content_id });
  await pause();
  check('same Bilibili detail ID reads revised producer metadata', document.querySelector('#p-body .d-title').textContent === '可复现研究方法（修订）' && document.querySelector('#p-body .d-p').textContent.startsWith('修订摘要：') && document.querySelector('#p-body a.src').href === biliItem.url);
  document.querySelector('#sub-back').click();
  await pause();
  check('back from revised Bilibili detail restores source list', document.querySelectorAll('[data-feed-source] [data-act="feed"]').length === 6);
  await control('unavailable');
  await ctx.dispatch('feed-refresh');
  check('lost source retains stale content and timestamp', ctx.prototype.get('FEED').every(f => f.freshness === 'stale' && f.as_of) && document.querySelector('[data-feed-source]').textContent.includes('来源不可用'));
  await ctx.dispatch('feed', { id: ids[0] });
  await pause();
  check('stale detail still opens the original source', document.querySelector('#p-body').textContent.includes('旧缓存') && document.querySelector('#p-body a.src').href === 'https://example.com/x');
  await ctx.dispatch('feed', { id: biliItem.content_id });
  await pause();
  check('missing referenced digest retains last good Bilibili detail as stale', document.querySelector('#p-body').textContent.includes('旧缓存') && document.querySelector('#p-body .d-title').textContent === '可复现研究方法（修订）' && document.querySelector('#p-body a.src').href === biliItem.url);
  window.u06Result = { status: 'PASS', evidence_level: 'isolated actual I0 host and U06 adapters; synthetic RSS and pinned-producer-shaped cumulative Bilibili artifacts; missing U01 failure; no Hermes or live source', checks };
} catch (error) {
  window.u06Result = { status: 'FAIL', error: error.message, stack: error.stack, checks };
  console.error(error);
}
document.documentElement.dataset.u06Result = window.u06Result.status;
await fetch('/api/features/mimi_feed_source/test-result', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(window.u06Result) });
