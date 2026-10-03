import test from "node:test";
import assert from "node:assert/strict";
import { courseSetKey, nextWatchDelayMs, runAttendanceWatchLoop, watchConfig } from "./attendance_watch.mjs";

const MIN = 60_000;
const COURSES = [{ name: "MGW3681 - MUM S2 2026", url: "https://learning.monash.edu/course/view.php?id=1", externalId: "1" }];

// Drives the loop pass by pass: each sleep advances the fake clock by
// `advanceMs[i]` and the loop is aborted after `passes` sleeps.
function harness({ passes, advanceMs = [], courses = () => COURSES, loggedIn = () => true, capture, discover, page } = {}) {
  const controller = new AbortController();
  const log = { discover: 0, capture: 0, sleeps: [], health: [], targetsSeen: [], newPages: 0 };
  let clock = Date.parse("2026-09-14T02:00:00Z");
  const fakePage = page || { isClosed: () => false };
  const deps = {
    now: () => clock,
    random: () => 0.5,
    sleep: async (ms) => {
      log.sleeps.push(ms);
      clock += advanceMs[log.sleeps.length - 1] ?? 90_000;
      if (log.sleeps.length >= passes) controller.abort();
    },
    ensureSession: async () => loggedIn(),
    discover: discover || (async () => { log.discover += 1; return [{ courseCode: "MGW3681", forumUrl: `f${log.discover}` }]; }),
    capture: capture || (async (_ctx, _pool, targets, options) => {
      log.capture += 1;
      log.targetsSeen.push(targets.map((t) => t.forumUrl));
      log.lastOptions = options;
      return { discussions: 1, newAssets: 0, errors: [] };
    }),
  };
  const run = runAttendanceWatchLoop({
    context: { newPage: async () => { log.newPages += 1; return { isClosed: () => false }; } },
    pool: {}, page: fakePage, getCourses: async () => courses(),
    signal: controller.signal, healthSink: (h) => log.health.push(h), config: watchConfig({}), deps,
    onNewPage: () => {},
  });
  return { run, log };
}

test("config defaults match the spec", () => {
  assert.deepEqual(watchConfig({}), { intervalMs: 90_000, jitterMs: 15_000, refreshMs: 30 * MIN, activeMs: 90_000, previousMs: 15 * MIN });
  assert.equal(watchConfig({ ATTENDANCE_WATCH_SECONDS: "120" }).intervalMs, 120_000);
});

test("first pass discovers and captures; later passes reuse cached targets", async () => {
  const { run, log } = harness({ passes: 3 });
  await run;
  assert.equal(log.discover, 1);
  assert.equal(log.capture, 3);
  assert.deepEqual(log.targetsSeen, [["f1"], ["f1"], ["f1"]]);
  assert.equal(log.health.at(-1).status, "ok");
  assert.equal(log.health.at(-1).targets, 1);
});

test("targets are rediscovered after the refresh interval", async () => {
  const { run, log } = harness({ passes: 3, advanceMs: [29 * MIN, 2 * MIN, 90_000] });
  await run;
  assert.equal(log.discover, 2);
  assert.deepEqual(log.targetsSeen, [["f1"], ["f1"], ["f2"]]);
});

test("a change in the course set forces discovery", async () => {
  let n = 0;
  const { run, log } = harness({ passes: 2, courses: () => (n++ === 0 ? COURSES : [...COURSES, { name: "BTW3201 - MUM S2 2026", url: "u2" }]) });
  await run;
  assert.equal(log.discover, 2);
});

test("jitter keeps every delay within ±15s of 90s", () => {
  const cfg = watchConfig({});
  for (const r of [0, 0.25, 0.5, 0.999999]) {
    const ms = nextWatchDelayMs(cfg, () => r);
    assert.ok(ms >= 75_000 && ms <= 105_000, String(ms));
  }
  assert.equal(nextWatchDelayMs(cfg, () => 0), 75_000);
});

test("capture uses the realtime policy and the watcher page", async () => {
  const { readFile } = await import("node:fs/promises");
  const fixture = JSON.parse(await readFile(new URL("./fixtures/calendar/s2_2026_synthetic.json", import.meta.url), "utf8"));
  const page = { isClosed: () => false };
  const controller = new AbortController();
  const now = Date.parse("2026-10-03T02:00:00Z"); // synthetic calendar: week 9 after the break
  let options;
  await runAttendanceWatchLoop({
    context: {}, pool: { query: async () => fixture.query_result }, page,
    getCourses: async () => COURSES, signal: controller.signal, config: watchConfig({}),
    deps: {
      now: () => now, random: () => 0.5,
      ensureSession: async () => true,
      discover: async () => [{ courseCode: "MGW3681", period: "S2 2026", forumUrl: "synthetic:forum" }],
      capture: async (_context, _pool, _targets, supplied) => { options = supplied; return { discussions: 1 }; },
      sleep: async () => controller.abort(),
    },
  });
  const { shouldCapture, page: used, currentWeek } = options;
  assert.equal(used, page);
  assert.equal(currentWeek, 9);
  assert.equal(options.calendarRevision, fixture.loaded_revision);
  assert.equal(shouldCapture({ weekHint: 9, lastCapturedAt: now - 91_000, now, currentWeek }), true);
  assert.equal(shouldCapture({ weekHint: 6, lastCapturedAt: now - 3600_000, now, currentWeek }), false);
});

test("logged-out pass neither discovers nor captures", async () => {
  const { run, log } = harness({ passes: 2, loggedIn: () => false });
  await run;
  assert.equal(log.discover + log.capture, 0);
  assert.equal(log.health.at(-1).status, "login_required");
});

test("no courses yet: pass is skipped without discovery", async () => {
  const { run, log } = harness({ passes: 1, courses: () => [] });
  await run;
  assert.equal(log.discover + log.capture, 0);
  assert.equal(log.health.at(-1).status, "waiting_for_courses");
});

test("a failing pass is reported and the loop keeps running", async () => {
  let calls = 0;
  const { run, log } = harness({
    passes: 2,
    capture: async () => { calls += 1; if (calls === 1) throw new Error("boom"); return { discussions: 0, newAssets: 2, errors: [] }; },
  });
  await run;
  assert.equal(calls, 2);
  assert.equal(log.health[0].status, "error");
  assert.match(log.health[0].errors[0], /boom/);
  assert.equal(log.health[1].status, "ok");
  assert.equal(log.health[1].new_assets, 2);
  assert.ok(log.health[1].last_success);
});

test("a closed watcher page is replaced", async () => {
  const { run, log } = harness({ passes: 1, page: { isClosed: () => true } });
  await run;
  assert.equal(log.newPages, 1);
  assert.equal(log.capture, 1);
});

test("abort before start exits immediately", async () => {
  const controller = new AbortController();
  controller.abort();
  await runAttendanceWatchLoop({ context: {}, pool: {}, page: {}, getCourses: async () => { throw new Error("must not run"); }, signal: controller.signal, deps: {} });
});

test("course set key ignores order", () => {
  assert.equal(courseSetKey([{ url: "b" }, { url: "a" }]), courseSetKey([{ url: "a" }, { url: "b" }]));
});

test('G5 HTTP login_required cannot be reported as an empty successful capture', async () => {
  const { run, log } = harness({passes:1,capture:async()=>({outcome:'login_required',errors:['forum:login_required'],discussions:0})});
  await run;assert.equal(log.health[0].status,'login_required');assert.equal(log.health[0].last_success,null);
});
