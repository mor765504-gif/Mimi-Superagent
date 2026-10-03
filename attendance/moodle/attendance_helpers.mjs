// Pure helpers for attendance discovery/capture. No Playwright or DB here so
// they can be unit-tested with plain objects (see attendance_helpers.test.mjs).
import crypto from "node:crypto";
import { weekFor } from "./calendar.mjs";

export function sha256(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

const WEEK_RE = /\bwee[kl]\s*[-:#]?\s*(\d{1,2})\b/i; // "Weel 2" typo seen in MGM3782

export function weekFromText(text) {
  const match = String(text || "").match(WEEK_RE);
  if (!match) return null;
  const week = Number(match[1]);
  return week >= 1 && week <= 20 ? week : null;
}

// Title/body looks like an attendance announcement. The code itself is NOT
// required to be present in the text (it is usually inside an image).
export function isAttendanceCandidate(title, body = "") {
  const text = `${title || ""}\n${body || ""}`.toLowerCase();
  if (/attendance\s*codes?\b/.test(text)) return true;
  if (/weekly\s+attendance/.test(text)) return true;
  if (/international\s+students?'?\s+attendance/.test(text)) return true;
  return WEEK_RE.test(text) && /\battendance\b/.test(text);
}

export function courseCodeFromName(name) {
  const match = String(name || "").match(/\b([A-Z]{3}\d{4})\b/);
  return match ? match[1] : null;
}

export function teachingPeriodFromName(name) {
  const match = String(name || "").match(/\b(S[12]|Summer|Winter)\s+(20\d\d)\b/i);
  return match ? `${match[1].toUpperCase()} ${match[2]}` : null;
}

export function currentTeachingWeek(now, calendar, { source = process.env.ATTENDANCE_CALENDAR_SOURCE || "calendar" } = {}) {
  if (source === "legacy") {
    const week1Start = typeof calendar === "string" ? calendar : process.env.ATTENDANCE_WEEK1_START || "2026-07-27";
    const start = Date.parse(`${week1Start}T00:00:00+08:00`);
    const days = Math.floor((now.getTime() - start) / 86_400_000);
    return days < 0 ? 0 : Math.floor(days / 7) + 1;
  }
  return weekFor(now, typeof calendar === "string" ? null : calendar).week;
}

const EXCLUDED_IMAGE_CLASS = /\b(userpicture|icon|emoji|logo|avatar|smallicon|activityicon)\b/i;
const EXCLUDED_IMAGE_SRC = /\/(user\/icon|theme\/image\.php|pix\/|core\/emoji)|gravatar|\/f[123]\?rev/i;

// Decide which <img> inside a post body are content images worth reading.
// Input items are the attribute snapshot produced in the browser.
export function selectContentImages(images) {
  return images
    .filter((img) => img && img.src && /^https?:/i.test(img.src))
    .filter((img) => !EXCLUDED_IMAGE_CLASS.test(img.className || ""))
    .filter((img) => !EXCLUDED_IMAGE_SRC.test(img.src))
    .filter((img) => !img.inHeader)
    .filter((img) => {
      const w = img.naturalWidth || img.width || 0;
      const h = img.naturalHeight || img.height || 0;
      return !(w && h && (w < 64 || h < 24)); // unknown size is kept
    })
    .map((img) => ({ ...img, priority: /tokenpluginfile\.php|pluginfile\.php/i.test(img.src) ? 0 : 1 }))
    .sort((a, b) => a.priority - b.priority || a.index - b.index);
}

// Stable per-post locator for an image: the filename part of a Moodle
// pluginfile URL (tokens/revisions stripped), else the ordinal position.
export function imageLocator(img) {
  try {
    const url = new URL(img.src);
    const match = url.pathname.match(/\/mod_forum\/post\/(\d+)\/(.+)$/);
    if (match) return `post:${match[1]}/${decodeURIComponent(match[2])}`;
    return `img:${img.index}:${url.pathname.split("/").pop()}`;
  } catch {
    return `img:${img.index}`;
  }
}

// Google Docs / Drive / DOCX links that may hold a persistent code document.
export function linkedDocuments(links) {
  const out = [];
  const seen = new Set();
  for (const link of links || []) {
    const href = String(link.href || "");
    let doc = null;
    let m = href.match(/docs\.google\.com\/(document|spreadsheets|presentation)\/d\/([A-Za-z0-9_-]{20,})/);
    if (m) doc = { kind: `google_${m[1]}`, fileId: m[2] };
    m = !doc && href.match(/drive\.google\.com\/(?:file\/d\/|open\?id=|uc\?(?:export=download&)?id=)([A-Za-z0-9_-]{20,})/);
    if (m) doc = { kind: "google_drive_file", fileId: m[1] };
    if (!doc && /\.docx(\?|$)/i.test(href) && /pluginfile\.php/i.test(href)) doc = { kind: "moodle_docx", fileId: null };
    if (!doc) continue;
    const key = doc.fileId || href;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ ...doc, href, text: link.text || "" });
  }
  return out;
}

export function postContentHash(post) {
  return sha256(JSON.stringify({
    title: post.title || "",
    text: post.text || "",
    images: (post.images || []).map((img) => img.src),
    links: (post.links || []).map((link) => link.href),
    tables: post.tables || [],
  }));
}

// Whether a discussion must be (re)opened this cycle.
export function shouldCaptureDiscussion({ weekHint, lastCapturedAt, now, currentWeek, recaptureMs }) {
  if (!lastCapturedAt) return true;
  const stale = now - lastCapturedAt >= recaptureMs;
  if (weekHint == null) return stale; // persistent threads (MKW1120) / linked-doc reminders
  return stale && weekHint >= currentWeek - 1;
}

// Realtime watcher: how long a seen discussion waits before it is reopened.
// null = never (old or future known week; codes there no longer change).
export function attendanceRecaptureDelayMs({ weekHint, currentWeek, activeMs, previousMs }) {
  if (weekHint == null || weekHint === currentWeek) return activeMs;
  if (weekHint === currentWeek - 1) return previousMs;
  return null;
}

export function shouldCaptureDiscussionRealtime({ weekHint, lastCapturedAt, now, currentWeek, activeMs, previousMs }) {
  if (!lastCapturedAt) return true;
  const delay = attendanceRecaptureDelayMs({ weekHint, currentWeek, activeMs, previousMs });
  return delay != null && now - lastCapturedAt >= delay;
}

const DATE_LIKE = /^(mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+\d{1,2}\s+[a-z]{3,9}\.?\s+\d{4}|^\d{1,2}\s+[a-z]{3,9}\s+\d{4}|^(reply|replies|\d+ repl)/i;

// A discussion appears in several links (title, last-post date, author...).
// Keep the real subject: the first non-date text for each discussion id.
export function groupDiscussionLinks(links) {
  const byId = new Map();
  for (const link of links) {
    let id;
    try { id = new URL(link.href).searchParams.get("d"); } catch { continue; }
    const text = String(link.text || "").trim();
    if (!id || !text) continue;
    const entry = byId.get(id) || { id, href: `${new URL(link.href).origin}/mod/forum/discuss.php?d=${id}`, texts: [] };
    entry.texts.push(text);
    byId.set(id, entry);
  }
  return [...byId.values()].map((e) => {
    const subjects = e.texts.filter((t) => !DATE_LIKE.test(t));
    return { id: e.id, href: e.href, title: subjects[0] || e.texts[0] };
  });
}

const BLANK_PAGE = /^(about:blank|chrome:\/\/(newtab|new-tab-page)\/?|chrome-search:\/\/local-ntp)/i;
const LOGIN_HOSTS = /(^|\.)okta\.com$|(^|\.)microsoftonline\.com$|^login\.monash\.edu$|^sso\.monash\.edu$/i;

// Pages the collector may close. Blank tabs always; leftover login tabs only
// once the main page is confirmed logged in (never while the user is typing).
export function isStrayPage(pageUrl, { loggedIn }) {
  const value = String(pageUrl || "");
  if (!value || BLANK_PAGE.test(value)) return true;
  if (!loggedIn) return false;
  try { return LOGIN_HOSTS.test(new URL(value).hostname); } catch { return false; }
}

// Pages in `protectedPages` (the full-sync page and the watcher page) are
// never closed, even while blank or sitting on the login host.
export function strayPagesToClose(pages, protectedPages, { loggedIn }) {
  return pages.filter((p) => !protectedPages.has(p) && isStrayPage(p.url(), { loggedIn }));
}

export function isMoodleHost(pageUrl) {
  try { return ["learning.monash.edu", "lms.monash.edu"].includes(new URL(pageUrl).hostname); } catch { return false; }
}

// Chromium only restores session cookies (MoodleSession is one) across a
// restart when "continue where you left off" is on (restore_on_startup = 1).
export function withSessionRestore(preferences) {
  const prefs = preferences && typeof preferences === "object" ? { ...preferences } : {};
  prefs.session = { ...(prefs.session || {}), restore_on_startup: 1 };
  return prefs;
}
