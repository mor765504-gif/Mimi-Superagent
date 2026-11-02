import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { TeachingCalendar } from './gateway/contracts.mjs';
import { currentTeachingWeek } from './attendance_helpers.mjs';
import { runAttendanceWatchLoop, watchConfig } from './attendance_watch.mjs';
import { captureAttendanceTargets } from './attendance_capture.mjs';

const fixture = JSON.parse(fs.readFileSync(new URL('./fixtures/calendar/s2_2026_synthetic.json', import.meta.url)));
const api = () => import('./calendar.mjs');

test('shared synthetic fixture is a G0 TeachingCalendar', () => {
  assert.deepEqual(TeachingCalendar(fixture.calendar), fixture.calendar);
});

test('lookup preserves inclusive teaching, evidenced break and unknown gap', async () => {
  const { weekFor } = await api();
  for (const { date, week, reason } of fixture.cases) {
    assert.deepEqual(weekFor(date, fixture.calendar), {week, reason, calendar_revision: fixture.calendar.revision}, date);
  }
});

test('instants use calendar timezone at the break boundary, not host timezone', async () => {
  const { weekFor } = await api();
  assert.equal(weekFor(new Date('2026-09-20T15:59:59Z'), fixture.calendar).week, 8);
  assert.equal(weekFor('2026-09-20T16:00:00Z', fixture.calendar).reason, 'break');
  assert.equal(weekFor('2026-09-27T16:00:00+00:00', fixture.calendar).week, 9);
});

test('invalid dates, naive timestamps and invalid intervals are rejected', async () => {
  const { weekFor, calendarRevision } = await api();
  for (const date of ['2026-02-30', '2026-10-03T12:00:00', 'not-a-date']) {
    assert.throws(() => weekFor(date, fixture.calendar));
  }
  for (const bad of [
    {...fixture.calendar, explicit_breaks: [{start_date:'2026-09-21',end_date:'2026-09-27',evidence_refs:[]}]},
    {...fixture.calendar, weeks: [...fixture.calendar.weeks, {week:11,start_date:'2026-10-03',end_date:'2026-10-05'}]},
  ]) assert.throws(() => calendarRevision(bad));
});

test('canonical revision is order independent, excludes old revision and binds evidence', async () => {
  const { calendarRevision } = await api();
  assert.equal(calendarRevision(fixture.calendar), fixture.calendar.revision);
  assert.equal(calendarRevision({...fixture.calendar, revision:'stale', weeks:[...fixture.calendar.weeks].reverse()}), fixture.calendar.revision);
  const changed = structuredClone(fixture.calendar);
  changed.explicit_breaks[0].evidence_refs[0].sha256 = 'b'.repeat(64);
  assert.notEqual(calendarRevision(changed), fixture.calendar.revision);
});

test('loader reads parameterized teaching_weeks and includes source in its revision', async () => {
  const { loadTeachingCalendar } = await api();
  const calls = [];
  const query = async (sql, params) => { calls.push({sql, params}); return structuredClone(fixture.query_result); };
  const loaded = await loadTeachingCalendar('S2 2026', {query});
  TeachingCalendar(loaded);
  assert.deepEqual(calls[0].params, ['S2 2026']);
  assert.match(calls[0].sql, /^SELECT .* FROM teaching_weeks WHERE teaching_period=\$1 ORDER BY week$/s);
  assert.equal(loaded.revision, fixture.loaded_revision);
  assert.equal(loaded.timezone, 'Asia/Kuala_Lumpur');
  assert.equal((await loadTeachingCalendar('S2 2026', {query: async () => ({...fixture.query_result, rows:[...fixture.query_result.rows].reverse()})})).revision, loaded.revision);
  const changed = structuredClone(fixture.query_result);
  changed.rows[0].source = 'synthetic_corrected';
  assert.notEqual((await loadTeachingCalendar('S2 2026', {query: async () => changed})).revision, loaded.revision);
});

test('plain PG gaps stay unknown, missing query fails, empty PG result stays unknown', async () => {
  const { loadTeachingCalendar, weekFor } = await api();
  const loaded = await loadTeachingCalendar('S2 2026', {query: async () => ({rows:fixture.query_result.rows})});
  assert.equal(weekFor('2026-09-24', loaded).reason, 'unknown');
  assert.equal(weekFor('2026-10-03', loaded).week, 9);
  await assert.rejects(() => loadTeachingCalendar('S2 2026', {}));
  const empty = await loadTeachingCalendar('S2 2026', {query:async () => ({rows:[]})});
  assert.equal(weekFor('2026-10-03', empty).reason, 'unknown');
  const wrong = {...fixture.query_result.rows[0], teaching_period:'S1 2026'};
  await assert.rejects(() => loadTeachingCalendar('S2 2026', {query:async () => ({rows:[wrong]})}));
});

test('helper defaults to calendar and arithmetic requires explicit legacy source', () => {
  const now = new Date('2026-10-03T00:00:00Z');
  assert.equal(currentTeachingWeek(now, fixture.calendar, {source:'calendar'}), 9);
  assert.equal(currentTeachingWeek(now, '2026-07-27', {source:'calendar'}), null);
  assert.equal(currentTeachingWeek(now, '2026-07-27', {source:'legacy'}), 10);
  assert.equal(currentTeachingWeek(new Date('2026-09-24T00:00:00Z'), fixture.calendar, {source:'calendar'}), null);
});

async function watch({results, at='2026-10-03T00:00:00Z', capture}) {
  const controller = new AbortController();
  const health = [];
  let pass = 0;
  await runAttendanceWatchLoop({
    context:{}, pool:{query:async () => { const result = results[pass]; if (result instanceof Error) throw result; return result; }},
    page:{isClosed:() => false}, getCourses:async () => [{name:'SYN1001 S2 2026',url:'synthetic:course'}],
    signal:controller.signal, healthSink:h => health.push(h), config:watchConfig({}),
    deps:{now:() => Date.parse(at) + pass * 1000, ensureSession:async () => true,
      discover:async () => [{courseCode:'SYN1001',period:'S2 2026',forumUrl:'synthetic:forum'}],
      capture, sleep:async () => { if (++pass === results.length) controller.abort(); }},
  });
  return health;
}

test('watch uses calendar week and invalidates recapture timestamps on revision change', async () => {
  const changed = structuredClone(fixture.query_result);
  changed.rows[1].source = 'synthetic_corrected';
  const seen = [];
  const health = await watch({results:[fixture.query_result, fixture.query_result, changed],
    capture:async (_c,_p,_t,options) => { seen.push([options.currentWeek, options.lastCaptured.has('d')]); options.lastCaptured.set('d',options.now); return {}; }});
  assert.deepEqual(seen, [[9,false],[9,true],[9,false]]);
  assert.equal(health[0].calendar_revision, fixture.loaded_revision);
});

test('watch unknown/break/unavailable calendar still recaptures previously seen numbered threads', async () => {
  for (const [at, result, reason] of [
    ['2026-10-12T00:00:00Z', fixture.query_result, 'unknown'],
    ['2026-09-24T00:00:00Z', fixture.query_result, 'break'],
    ['2026-10-03T00:00:00Z', new Error('synthetic unavailable'), 'unknown'],
  ]) {
    let admitted;
    const health = await watch({at, results:[result], capture:async (_c,_p,_t,opts) => {
      admitted = opts.shouldCapture({weekHint:2,lastCapturedAt:opts.now-100_000,now:opts.now,currentWeek:opts.currentWeek}); return {};
    }});
    assert.equal(admitted,true,reason);
    assert.equal(health[0].current_week,null);
    assert.equal(health[0].calendar_reason,reason);
  }
});

test('capture uses calendar, rechecks unknown weeks and invalidates its own revision cache', async () => {
  const forum = 'https://synthetic.invalid/forum';
  const discussion = 'https://synthetic.invalid/mod/forum/discuss.php?d=gc';
  const seen = new Map();
  const visited = [];
  let location;
  const page = {goto:async url => {location=url;visited.push(url);},waitForLoadState:async()=>{},waitForFunction:async()=>{},
    locator:() => ({evaluateAll:async () => location===forum ? [{href:discussion,text:'Week 9 Attendance Codes'}] : []}),evaluate:async()=>[]};
  const pool = {query:async () => fixture.query_result,connect:async()=>({release:()=>{}})};
  const targets = [{courseCode:'SYN1001',period:'S2 2026',forumUrl:forum}];
  const options = {page, now:Date.parse('2026-10-03T00:00:00Z'),lastCaptured:seen};
  const first = await captureAttendanceTargets(null,pool,targets,options);
  assert.equal(first.currentWeek,9);
  assert.equal(first.discussions,1);
  assert.equal((await captureAttendanceTargets(null,pool,targets,{...options,now:options.now+1000})).discussions,0);
  const changed = structuredClone(fixture.query_result); changed.rows[1].source='synthetic_corrected';
  pool.query=async()=>changed;
  assert.equal((await captureAttendanceTargets(null,pool,targets,{...options,now:options.now+2000})).discussions,1);
  seen.set('gc',options.now-4_000_000);
  const unknown = await captureAttendanceTargets(null,pool,targets,{...options,now:Date.parse('2026-10-12T00:00:00Z')});
  assert.equal(unknown.currentWeek,null);
  assert.equal(unknown.discussions,1);
});

test('capture unknown retains explicit null, unavailable never falls back, legacy is opt-in', async (t) => {
  const previous = process.env.ATTENDANCE_CALENDAR_SOURCE;
  t.after(() => { if (previous === undefined) delete process.env.ATTENDANCE_CALENDAR_SOURCE; else process.env.ATTENDANCE_CALENDAR_SOURCE=previous; });
  const page = {goto:async()=>{},waitForLoadState:async()=>{},locator:()=>({evaluateAll:async()=>[]})};
  const pool = {query:async()=>{throw new Error('synthetic unavailable');}};
  const targets = [{courseCode:'SYN1001',period:'S2 2026',forumUrl:'https://synthetic.invalid/forum'}];
  const options = {page,now:Date.parse('2026-10-03T00:00:00Z'),lastCaptured:new Map()};
  delete process.env.ATTENDANCE_CALENDAR_SOURCE;
  assert.equal((await captureAttendanceTargets(null,pool,targets,options)).currentWeek,null);
  process.env.ATTENDANCE_CALENDAR_SOURCE='legacy';
  assert.equal((await captureAttendanceTargets(null,pool,targets,options)).currentWeek,10);
  assert.equal((await captureAttendanceTargets(null,pool,targets,{...options,currentWeek:null})).currentWeek,null);
});
