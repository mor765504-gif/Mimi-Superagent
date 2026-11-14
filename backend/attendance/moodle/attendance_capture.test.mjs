import test from "node:test";
import assert from "node:assert/strict";
import { captureAttendanceTargets, normalizeAttendanceTargets, upsertAsset } from "./attendance_capture.mjs";

const FORUM = "https://learning.monash.edu/mod/forum/view.php?id=1";
const target = (over = {}) => ({ courseCode: "MGW3681", period: "S2 2026", courseId: "44468", forumUrl: FORUM, forumTitle: "Announcements", ...over });

test("targets are deduped by forum url, incomplete ones dropped, order kept", () => {
  const out = normalizeAttendanceTargets([
    target(),
    target(),
    target({ courseCode: "BTW3201", forumUrl: "https://learning.monash.edu/mod/forum/view.php?id=2" }),
    target({ forumUrl: "" }),
    target({ courseCode: null, forumUrl: "https://learning.monash.edu/mod/forum/view.php?id=3" }),
  ]);
  assert.deepEqual(out.map((t) => t.courseCode), ["MGW3681", "BTW3201"]);
  assert.deepEqual(Object.keys(out[0]).sort(), ["courseCode", "courseId", "forumTitle", "forumUrl", "period"]);
});

// Minimal Playwright page double: forum pages list discussions, discussion
// pages have no posts (so no DB writes happen).
function fakePage(discussionsByForum) {
  const visited = [];
  let current = "about:blank";
  const page = {
    visited,
    closed: false,
    url: () => current,
    goto: async (href) => { visited.push(href); current = href; },
    waitForLoadState: async () => {},
    waitForFunction: async () => {},
    evaluate: async () => [],
    close: async () => { page.closed = true; },
    locator: () => ({ evaluateAll: async () => discussionsByForum[current] || [] }),
    context: () => ({ request: {} }),
  };
  return page;
}

const fakePool = { connect: async () => ({ query: async () => ({ rows: [] }), release: () => {} }) };

test("scanning starts from cached forum urls and applies the injected policy", async () => {
  const d = (id, title) => ({ href: `https://learning.monash.edu/mod/forum/discuss.php?d=${id}`, text: title });
  const page = fakePage({ [FORUM]: [d(10, "Week 8 International Students Attendance Codes"), d(11, "Week 5 International Students Attendance Codes"), d(12, "Tutorial swap")] });
  const lastCaptured = new Map([["11", 1]]);
  const seen = [];
  const stats = await captureAttendanceTargets(null, fakePool, [target()], {
    page, now: 1000, currentWeek: 8, lastCaptured,
    shouldCapture: (ctx) => { seen.push([ctx.discussion.id, ctx.weekHint, ctx.lastCapturedAt]); return ctx.lastCapturedAt == null; },
  });
  assert.deepEqual(page.visited, [FORUM, "https://learning.monash.edu/mod/forum/discuss.php?d=10"]);
  assert.deepEqual(seen, [["10", 8, undefined], ["11", 5, 1]]);
  assert.equal(lastCaptured.get("10"), 1000);
  assert.equal(stats.forums, 1);
  assert.equal(stats.discussions, 1);
  assert.equal(stats.courses, 1);
  assert.equal(page.closed, false, "caller-owned page must stay open");
});

test("a failing forum is recorded and does not stop other targets", async () => {
  const other = "https://learning.monash.edu/mod/forum/view.php?id=9";
  const page = fakePage({});
  const goto = page.goto;
  page.goto = async (href) => { if (href === FORUM) throw new Error("timeout"); return goto(href); };
  const stats = await captureAttendanceTargets(null, fakePool, [target(), target({ courseCode: "MKW1120", forumUrl: other })], {
    page, now: 1, currentWeek: 8, lastCaptured: new Map(), shouldCapture: () => true,
  });
  assert.equal(stats.forums, 1);
  assert.match(stats.errors[0], /^MGW3681:/);
  assert.deepEqual(page.visited, [other]);
});

// Fake pg client: the UPSERT returns the row state the database would.
function fakeClient(row) {
  const calls = [];
  return {
    calls,
    query: async (sql, params) => {
      calls.push({ sql, params });
      if (/INSERT INTO attendance_assets/.test(sql)) return { rows: [row] };
      return { rows: [] };
    },
  };
}
const notifies = (client) => client.calls.filter((c) => /pg_notify/.test(c.sql));
const asset = (over = {}) => ({ postId: 1, period: "S2 2026", courseCode: "MGW3681", kind: "moodle_image", url: "u", locator: "post:1/a.png",
  bytes: Buffer.from("x"), mime: "image/png", sha: "abc", fetchStatus: "fetched", ...over });

test("T4: new fetched pending asset wakes the worker once, on the asset channel", async () => {
  const client = fakeClient({ id: 42, inserted: true, fetch_status: "fetched", extraction_status: "pending" });
  const r = await upsertAsset(client, asset());
  assert.deepEqual(r, { id: 42, isNew: true, extractionStatus: "pending", wakeRequested: true });
  assert.equal(notifies(client).length, 1);
  assert.match(notifies(client)[0].sql, /pg_notify\('assisthub_attendance_ready', \$1\)/);
  assert.deepEqual(notifies(client)[0].params, ["42"]);
});

test("T4: already extracted asset seen again does not wake", async () => {
  const client = fakeClient({ id: 7, inserted: false, fetch_status: "fetched", extraction_status: "extracted" });
  const r = await upsertAsset(client, asset());
  assert.equal(r.wakeRequested, false);
  assert.equal(notifies(client).length, 0);
});

test("T4: unreadable asset does not wake", async () => {
  const client = fakeClient({ id: 8, inserted: true, fetch_status: "unreadable", extraction_status: "resource_unreadable" });
  const r = await upsertAsset(client, asset({ bytes: null, sha: "", fetchStatus: "unreadable", fetchError: "image_not_loaded" }));
  assert.equal(r.wakeRequested, false);
  assert.equal(notifies(client).length, 0);
});

test("T4: resource_unreadable row refetched into pending wakes once", async () => {
  const client = fakeClient({ id: 9, inserted: false, fetch_status: "fetched", extraction_status: "pending" });
  const r = await upsertAsset(client, asset());
  assert.equal(r.isNew, false);
  assert.equal(r.wakeRequested, true);
  assert.equal(notifies(client).length, 1);
});

test("T4: upsert returns the resulting fetch and extraction status", async () => {
  const client = fakeClient({ id: 1, inserted: true, fetch_status: "fetched", extraction_status: "pending" });
  await upsertAsset(client, asset());
  assert.match(client.calls.find(c => /INSERT INTO attendance_assets/.test(c.sql)).sql, /RETURNING id, \(xmax = 0\) AS inserted, fetch_status, extraction_status/);
});

test('G5 injected HTTP forum failure is an error while other forums continue', async () => {
  const { reply, ref, transport } = await import('./gateway/tests/changes_fakes.mjs');
  const { captureHttpTargets } = await import('./gateway/sync_bridge.mjs');
  const targets = [target({object_ref:ref('forum',1)}),target({object_ref:ref('forum',2),forumUrl:'https://moodle.example.test/mod/forum/view.php?id=2'})];
  const stats = await captureAttendanceTargets(null,{},targets,{transport:transport(),httpCapture:captureHttpTargets,readObject:async(_t,r)=>r.object_id===1?reply(null,'login_required'):reply({posts:[],documents:[],links:[]}),currentWeek:null});
  assert.equal(stats.forums,1);assert.equal(stats.outcome,'login_required');assert.ok(stats.errors.some(e=>e.includes('login_required')));
});
