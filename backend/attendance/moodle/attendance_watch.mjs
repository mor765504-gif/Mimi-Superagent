// Low-latency attendance watcher. Runs next to the 15-minute full sync in the
// same persistent Chromium context, on its own page: forum targets are
// discovered every ~30 min (or when the course set changes) and scanned every
// ~90 s with the realtime recapture policy. Evidence only; no model calls.
import { captureAttendanceTargets, discoverAttendanceTargets } from "./attendance_capture.mjs";
import { currentTeachingWeek, isMoodleHost, shouldCaptureDiscussionRealtime } from "./attendance_helpers.mjs";
import { loadTeachingCalendar, weekFor } from "./calendar.mjs";

export function watchConfig(env = process.env) {
  const num = (name, fallback) => {
    const value = Number(env[name]);
    return Number.isFinite(value) && value > 0 ? value : fallback;
  };
  return {
    intervalMs: num("ATTENDANCE_WATCH_SECONDS", 90) * 1000,
    jitterMs: (env.ATTENDANCE_WATCH_JITTER_SECONDS === "0" ? 0 : num("ATTENDANCE_WATCH_JITTER_SECONDS", 15)) * 1000,
    refreshMs: num("ATTENDANCE_TARGET_REFRESH_MINUTES", 30) * 60_000,
    activeMs: num("ATTENDANCE_ACTIVE_RECAPTURE_SECONDS", 90) * 1000,
    previousMs: num("ATTENDANCE_PREVIOUS_WEEK_RECAPTURE_MINUTES", 15) * 60_000,
  };
}

export function nextWatchDelayMs(config, random = Math.random) {
  return Math.max(5_000, Math.round(config.intervalMs + (random() * 2 - 1) * config.jitterMs));
}

export function courseSetKey(courses) {
  return (courses || []).map((c) => c.url).sort().join("\n");
}

function abortableSleep(ms, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal?.removeEventListener("abort", done);
      resolve();
    }
    signal?.addEventListener("abort", done, { once: true });
  });
}

// Logged in = the watcher page is (or, after one navigation, lands) on Moodle.
// Login itself stays with the user via noVNC; the full sync reports it.
export async function ensureMoodleSession(page, url = process.env.MOODLE_URL || "https://learning.monash.edu/my/courses.php") {
  if (isMoodleHost(page.url())) return true;
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: 90_000 }).catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
  return isMoodleHost(page.url());
}

export async function runAttendanceWatchLoop({
  context, pool, page, getCourses, signal, healthSink = () => {}, config = watchConfig(), deps = {}, onNewPage = () => {},
}) {
  const now = deps.now || Date.now;
  const random = deps.random || Math.random;
  const sleep = deps.sleep || abortableSleep;
  const ensureSession = deps.ensureSession || ensureMoodleSession;
  const discover = deps.discover || discoverAttendanceTargets;
  const capture = deps.capture || captureAttendanceTargets;
  const lastCaptured = new Map();
  let calendarRevision; // revision changes invalidate week-based recapture timestamps
  let targets = null;
  let targetsKey = "";
  let discoveredAt = 0;
  let lastSuccess = null;

  while (!signal?.aborted) {
    const startedAt = now();
    const report = (status, extra = {}) => healthSink({
      status, at: new Date(startedAt).toISOString(), last_success: lastSuccess, targets: targets ? targets.length : 0, ...extra,
    });
    try {
      if (!page || page.isClosed()) {
        page = await context.newPage();
        onNewPage(page);
      }
      const courses = await getCourses();
      if (!courses || courses.length === 0) {
        report("waiting_for_courses");
      } else if (!(await ensureSession(page))) {
        report("login_required");
      } else {
        const key = courseSetKey(courses);
        const errors = [];
        if (!targets || key !== targetsKey || startedAt - discoveredAt >= config.refreshMs) {
          targets = await discover(page, courses);
          if (targets.outcome === "login_required" || targets.outcome === "denied" || targets.outcome === "unavailable") {
            const error = new Error(`discover:${targets.outcome}`);
            error.outcome = targets.outcome;
            targets = null;
            throw error;
          }
          targetsKey = key;
          discoveredAt = startedAt;
          errors.push(...(targets.errors || []));
        }
        const calendarSource = process.env.ATTENDANCE_CALENDAR_SOURCE || "calendar";
        const calendar = calendarSource === "legacy" ? null : await loadTeachingCalendar(
          process.env.ATTENDANCE_TEACHING_PERIOD || "S2 2026", { query: pool.query?.bind(pool) },
        ).catch(() => null); // unavailable is unknown, never the legacy arithmetic
        const calendarWeek = calendarSource === "legacy"
          ? { week: currentTeachingWeek(new Date(startedAt), undefined, { source: "legacy" }), reason: "teaching", calendar_revision: "legacy" }
          : weekFor(new Date(startedAt), calendar);
        if (calendarWeek.calendar_revision !== calendarRevision) lastCaptured.clear();
        calendarRevision = calendarWeek.calendar_revision;
        const currentWeek = calendarWeek.week;
        const stats = await capture(context, pool, targets, {
          page, now: startedAt, currentWeek, calendar, calendarRevision, lastCaptured,
          shouldCapture: (ctx) => shouldCaptureDiscussionRealtime({ ...ctx, weekHint: ctx.currentWeek == null ? null : ctx.weekHint, activeMs: config.activeMs, previousMs: config.previousMs }),
        });
        const incomplete = targets.outcome === "partial" || targets.errors?.length || stats.errors?.length || stats.unreadable;
        const captureOutcome = stats.outcome && stats.outcome !== "ok" && stats.outcome !== "empty"
          ? stats.outcome : incomplete ? "partial" : "ok";
        if (captureOutcome === "ok") lastSuccess = new Date(now()).toISOString();
        report(captureOutcome, {
          last_success: lastSuccess, current_week: currentWeek, calendar_reason: calendarWeek.reason, calendar_revision: calendarRevision, discussions: stats.discussions || 0,
          new_assets: stats.newAssets || 0, errors: [...errors, ...(stats.errors || [])].slice(0, 5),
          duration_ms: now() - startedAt,
        });
      }
    } catch (error) {
      report(error?.outcome || "error", { errors: [String(error?.message || error).slice(0, 200)] });
    }
    await sleep(nextWatchDelayMs(config, random), signal);
  }
}
