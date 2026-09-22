import test from "node:test";
import assert from "node:assert/strict";
import { createLoginMonitor, loginAlertStep, loginAlertMessage } from "./login_monitor.mjs";

const MIN = 60_000;
const T0 = Date.parse("2026-09-14T01:00:00Z");

test("step: short blips never alert; 3 minutes logged out alerts once", () => {
  let s = {};
  let r = loginAlertStep(s, { loggedIn: false, now: T0, graceMs: 3 * MIN });
  assert.equal(r.action, null);
  r = loginAlertStep(r.state, { loggedIn: false, now: T0 + 2 * MIN, graceMs: 3 * MIN });
  assert.equal(r.action, null);
  r = loginAlertStep(r.state, { loggedIn: false, now: T0 + 3 * MIN, graceMs: 3 * MIN });
  assert.equal(r.action, "alert");
  assert.equal(r.state.downSince, T0);
  r = loginAlertStep({ ...r.state, alerted: true }, { loggedIn: false, now: T0 + 10 * MIN, graceMs: 3 * MIN });
  assert.equal(r.action, null);
});

test("step: logging back in resolves an alert; a blip that recovered does not", () => {
  let r = loginAlertStep({ downSince: T0, alerted: true, checked: true }, { loggedIn: true, now: T0 + 20 * MIN, graceMs: 3 * MIN });
  assert.equal(r.action, "resolve");
  assert.deepEqual(r.state, { checked: true });
  r = loginAlertStep({ downSince: T0, checked: true }, { loggedIn: true, now: T0 + MIN, graceMs: 3 * MIN });
  assert.equal(r.action, null);
});

test("step: first logged-in observation after a restart resolves stale open alerts", () => {
  const r = loginAlertStep({}, { loggedIn: true, now: T0, graceMs: 3 * MIN });
  assert.equal(r.action, "resolve");
  assert.equal(loginAlertStep(r.state, { loggedIn: true, now: T0 + MIN, graceMs: 3 * MIN }).action, null);
});

test("message tells the user how to log in, in MYT", () => {
  const m = loginAlertMessage(T0);
  assert.match(m, /2026-09-14 09:00 MYT/);
  assert.match(m, /ssh -N -L 6080:127\.0\.0\.1:6080 -p 2222 root@23\.27\.96\.243/);
  assert.match(m, /http:\/\/127\.0\.0\.1:6080\/vnc\.html/);
});

function fakePool({ insertReturns = [{ id: 1 }] } = {}) {
  const calls = [];
  return {
    calls,
    query: async (sql, params) => {
      calls.push({ sql, params });
      if (/INSERT INTO attendance_notifications/.test(sql)) return { rows: insertReturns };
      return { rows: [] };
    },
  };
}

test("monitor writes one action_required row per outage and resolves on login", async () => {
  let clock = T0;
  const pool = fakePool();
  const logs = [];
  const monitor = createLoginMonitor({ pool, graceMs: 3 * MIN, now: () => clock, period: "S2 2026", log: (...a) => logs.push(a) });
  await monitor.observe(true, "full_sync");          // startup: resolve stale
  await monitor.observe(false, "watcher");
  clock += 4 * MIN;
  await monitor.observe(false, "full_sync");
  await monitor.observe(false, "watcher");
  const inserts = pool.calls.filter((c) => /INSERT/.test(c.sql));
  assert.equal(inserts.length, 1);
  assert.match(inserts[0].sql, /'action_required'/);
  assert.match(inserts[0].sql, /NOT EXISTS/);
  assert.equal(inserts[0].params[0], "moodle_login_required:2026-09-14T01:00:00.000Z");
  assert.equal(inserts[0].params[1], "S2 2026");
  assert.equal(JSON.parse(inserts[0].params[3]).detected_by, "watcher");
  clock += MIN;
  await monitor.observe(true, "full_sync");
  const resolves = pool.calls.filter((c) => /UPDATE attendance_notifications/.test(c.sql));
  assert.equal(resolves.length, 2);
  assert.match(resolves[1].sql, /resolved_at/);
  assert.equal(monitor.status().loggedIn, true);
});

test("monitor serializes concurrent observations (no double insert)", async () => {
  let clock = T0;
  const pool = fakePool();
  const monitor = createLoginMonitor({ pool, graceMs: 0, now: () => clock, period: "S2 2026", log: () => {} });
  await Promise.all([monitor.observe(false, "a"), monitor.observe(false, "b"), monitor.observe(false, "c")]);
  assert.equal(pool.calls.filter((c) => /INSERT/.test(c.sql)).length, 1);
});

test("database errors are logged and retried on the next observation", async () => {
  let fail = true;
  const calls = [];
  const pool = { query: async (sql) => { calls.push(sql); if (fail) throw new Error("neon down"); return { rows: [{ id: 1 }] }; } };
  const logs = [];
  const monitor = createLoginMonitor({ pool, graceMs: 0, now: () => T0, period: "S2 2026", log: (...a) => logs.push(a) });
  await monitor.observe(false, "full_sync");
  assert.equal(logs.length, 1);
  fail = false;
  await monitor.observe(false, "full_sync");
  assert.equal(calls.filter((s) => /INSERT/.test(s)).length, 2);
});
