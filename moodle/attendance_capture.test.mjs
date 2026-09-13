import test from "node:test";
import assert from "node:assert/strict";
import { captureAttendanceTargets, normalizeAttendanceTargets } from "./attendance_capture.mjs";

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
