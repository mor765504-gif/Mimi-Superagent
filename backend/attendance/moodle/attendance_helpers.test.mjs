import test from "node:test";
import assert from "node:assert/strict";
import {
  courseCodeFromName, currentTeachingWeek, imageLocator, isAttendanceCandidate, linkedDocuments,
  groupDiscussionLinks, isMoodleHost, isStrayPage, strayPagesToClose, postContentHash, withSessionRestore, selectContentImages, shouldCaptureDiscussion, shouldCaptureDiscussionRealtime, attendanceRecaptureDelayMs, teachingPeriodFromName, weekFromText,
} from "./attendance_helpers.mjs";

const TOKEN = "https://learning.monash.edu/tokenpluginfile.php/52be9b74/7244206/mod_forum/post/1694613";

test("detects the four units' attendance announcement titles", () => {
  for (const title of [
    "Week 7 International Students Attendance Codes",
    "WEEK 8 - ATTENDANCE CODE",
    "ATTENDANCE CODE - WEEK 4 - 17.8.2026 - 20.8.2026",
    "Weel 2 International Students' Attendance Codes",
    "Re: Weekly Attendance Codes for International Students",
    "Reminder on MGW3681 Attendance Codes",
    "MGW3681 International Management (Attendance Codes)",
  ]) assert.equal(isAttendanceCandidate(title), true, title);
  for (const title of ["Tutorial 17 - Replacement Classes (Malaysia Day)", "Week 7 Tutorial", "A2, Moodle groups are ready."]) {
    assert.equal(isAttendanceCandidate(title), false, title);
  }
  assert.equal(isAttendanceCandidate("Week 9 update", "Please find this week's attendance below"), true);
});

test("week, course code and teaching period parsing", () => {
  assert.equal(weekFromText("WEEK 8 - ATTENDANCE CODE"), 8);
  assert.equal(weekFromText("Weel 2 International Students"), 2);
  assert.equal(weekFromText("Weekly Attendance Codes"), null);
  assert.equal(courseCodeFromName("BTW3201  - MUM S2 2026"), "BTW3201");
  assert.equal(teachingPeriodFromName("MGW3681 - MUM S2 2026"), "S2 2026");
  assert.equal(currentTeachingWeek(new Date("2026-09-08T04:00:00Z"), "2026-07-27", { source: "legacy" }), 7);
  assert.equal(currentTeachingWeek(new Date("2026-09-14T01:00:00Z"), "2026-07-27", { source: "legacy" }), 8);
});

test("B: single tokenpluginfile image is selected", () => {
  const picked = selectContentImages([{ index: 0, src: `${TOKEN}/image.png`, className: "img-fluid", naturalWidth: 900, naturalHeight: 300 }]);
  assert.equal(picked.length, 1);
  assert.equal(imageLocator(picked[0]), "post:1694613/image.png");
});

test("C: several attendance images are all kept in order", () => {
  const picked = selectContentImages([
    { index: 0, src: `${TOKEN}/image.png`, className: "img-fluid", naturalWidth: 900, naturalHeight: 300 },
    { index: 1, src: `${TOKEN}/image%20%281%29.png`, className: "img-fluid", naturalWidth: 900, naturalHeight: 300 },
  ]);
  assert.deepEqual(picked.map(imageLocator), ["post:1694613/image.png", "post:1694613/image (1).png"]);
});

test("D: avatars, icons and emoji are excluded", () => {
  const picked = selectContentImages([
    { index: 0, src: "https://learning.monash.edu/pluginfile.php/425276/user/icon/monash/f2?rev=1", className: "userpicture", naturalWidth: 35, naturalHeight: 35 },
    { index: 1, src: "https://learning.monash.edu/theme/image.php/monash/core/1/i/emoji", className: "icon", naturalWidth: 16, naturalHeight: 16 },
    { index: 2, src: "https://learning.monash.edu/logo.png", className: "logo", naturalWidth: 400, naturalHeight: 100 },
    { index: 3, src: `${TOKEN}/codes.png`, className: "img-fluid", naturalWidth: 1200, naturalHeight: 400 },
  ]);
  assert.deepEqual(picked.map((i) => i.index), [3]);
});

test("linked Google Doc is discovered with its file id", () => {
  const docs = linkedDocuments([
    { href: "https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/edit", text: "link" },
    { href: "https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/edit#heading", text: "dup" },
    { href: "https://learning.monash.edu/user/view.php?id=1", text: "author" },
  ]);
  assert.equal(docs.length, 1);
  assert.equal(docs[0].fileId, "1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS");
});

test("J: editing a post (new image) changes the content hash", () => {
  const before = { title: "WEEK 8", text: "Enclosed", images: [{ src: `${TOKEN}/image.png` }] };
  const after = { ...before, images: [{ src: `${TOKEN}/image%20%282%29.png` }] };
  assert.notEqual(postContentHash(before), postContentHash(after));
  assert.equal(postContentHash(before), postContentHash({ ...before }));
});

test("I: recapture policy avoids re-opening old weeks every poll", () => {
  const now = Date.parse("2026-09-14T02:00:00Z");
  const hour = 3_600_000;
  assert.equal(shouldCaptureDiscussion({ weekHint: 3, lastCapturedAt: null, now, currentWeek: 8, recaptureMs: hour }), true);
  assert.equal(shouldCaptureDiscussion({ weekHint: 3, lastCapturedAt: now - 5 * hour, now, currentWeek: 8, recaptureMs: hour }), false);
  assert.equal(shouldCaptureDiscussion({ weekHint: 8, lastCapturedAt: now - 5 * hour, now, currentWeek: 8, recaptureMs: hour }), true);
  assert.equal(shouldCaptureDiscussion({ weekHint: 8, lastCapturedAt: now - 10_000, now, currentWeek: 8, recaptureMs: hour }), false);
  assert.equal(shouldCaptureDiscussion({ weekHint: null, lastCapturedAt: now - 2 * hour, now, currentWeek: 8, recaptureMs: hour }), true);
});

test("forum list: subject wins over longer last-post date link (BTW3201 week 8)", () => {
  const href = "https://learning.monash.edu/mod/forum/discuss.php?d=797732";
  const got = groupDiscussionLinks([
    { href, text: "WEEK 8 - ATTENDANCE CODE" },
    { href: `${href}&parent=1694613`, text: "Sat, 12 Sept 2026, 5:36 PM" },
    { href: "https://learning.monash.edu/mod/forum/discuss.php?d=729283", text: "Mon, 27 July 2026, 5:40 AM" },
    { href: "https://learning.monash.edu/mod/forum/discuss.php?d=729283#p1", text: "WEEK 1 - ATTENDANCE CODE" },
  ]);
  assert.deepEqual(got.map((d) => [d.id, d.title]), [["797732", "WEEK 8 - ATTENDANCE CODE"], ["729283", "WEEK 1 - ATTENDANCE CODE"]]);
  assert.ok(got.every((d) => isAttendanceCandidate(d.title)));
});

test("stray pages: blank tabs always, login tabs only after login", () => {
  assert.equal(isStrayPage("about:blank", { loggedIn: false }), true);
  assert.equal(isStrayPage("chrome://newtab/", { loggedIn: false }), true);
  assert.equal(isStrayPage("https://monashuni.okta.com/app/x", { loggedIn: false }), false);
  assert.equal(isStrayPage("https://monashuni.okta.com/app/x", { loggedIn: true }), true);
  assert.equal(isStrayPage("https://learning.monash.edu/my/courses.php", { loggedIn: true }), false);
  assert.equal(isMoodleHost("https://learning.monash.edu/my/"), true);
  assert.equal(isMoodleHost("https://monashuni.okta.com/"), false);
});

test("session restore preference is set without dropping existing prefs", () => {
  const out = withSessionRestore({ session: { startup_urls: ["x"] }, profile: { name: "p" } });
  assert.deepEqual(out, { session: { startup_urls: ["x"], restore_on_startup: 1 }, profile: { name: "p" } });
  assert.deepEqual(withSessionRestore(null), { session: { restore_on_startup: 1 } });
});

const ACTIVE = 90_000;
const PREVIOUS = 15 * 60_000;
const NOW = Date.parse("2026-09-14T02:00:00Z");
const realtime = (weekHint, agoMs) => shouldCaptureDiscussionRealtime({
  weekHint, lastCapturedAt: agoMs == null ? undefined : NOW - agoMs, now: NOW, currentWeek: 8, activeMs: ACTIVE, previousMs: PREVIOUS,
});

test("realtime watcher recaptures current and persistent threads quickly", () => {
  assert.equal(realtime(8, 91_000), true);
  assert.equal(realtime(8, 30_000), false);
  assert.equal(realtime(null, 91_000), true);
  assert.equal(realtime(null, 30_000), false);
});

test("realtime watcher throttles previous week and ignores old or future known weeks", () => {
  assert.equal(realtime(7, 16 * 60_000), true);
  assert.equal(realtime(7, 5 * 60_000), false);
  assert.equal(realtime(5, 24 * 3600_000), false);
  assert.equal(realtime(9, 24 * 3600_000), false);
});

test("realtime watcher captures any unseen discussion once", () => {
  for (const week of [null, 3, 7, 8, 9]) assert.equal(realtime(week, null), true, String(week));
});

test("recapture delay per week class", () => {
  const delay = (weekHint) => attendanceRecaptureDelayMs({ weekHint, currentWeek: 8, activeMs: ACTIVE, previousMs: PREVIOUS });
  assert.equal(delay(8), ACTIVE);
  assert.equal(delay(null), ACTIVE);
  assert.equal(delay(7), PREVIOUS);
  assert.equal(delay(6), null);
  assert.equal(delay(9), null);
});

test("A1: protected pages (full sync + watcher) are never closed as stray", () => {
  const page = (u) => ({ url: () => u });
  const main = page("https://learning.monash.edu/my/courses.php");
  const watcher = page("about:blank");
  const watcherOnLogin = page("https://monash.okta.com/login");
  const blank = page("about:blank");
  const login = page("https://monash.okta.com/app");
  const other = page("https://learning.monash.edu/mod/forum/view.php?id=1");
  const all = [main, watcher, blank, login, other, watcherOnLogin];
  assert.deepEqual(strayPagesToClose(all, new Set([main, watcher, watcherOnLogin]), { loggedIn: true }), [blank, login]);
  assert.deepEqual(strayPagesToClose(all, new Set([main, watcher, watcherOnLogin]), { loggedIn: false }), [blank]);
});
