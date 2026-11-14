import crypto from "node:crypto";
import fs from "node:fs/promises";
import process from "node:process";
import { chromium } from "playwright";
import pg from "pg";
import { assignmentLinks, assignmentPageTitle, resolveAssignmentTitle } from "./assignment_titles.mjs";
import { captureAttendance } from "./attendance_capture.mjs";
import { isMoodleHost, strayPagesToClose, withSessionRestore } from "./attendance_helpers.mjs";
import { ensureMoodleSession, runAttendanceWatchLoop, watchConfig } from "./attendance_watch.mjs";
import { createLoginMonitor } from "./login_monitor.mjs";
import { createAssignmentSpooler } from "./lean_mapping.mjs";
import { createSyncBridge } from "./gateway/sync_bridge.mjs";
import { refreshGatewaySession } from "./gateway/session_export.mjs";

const { Pool } = pg;
const url = process.env.MOODLE_URL || "https://learning.monash.edu/my/courses.php";
const intervalMs = Number(process.env.MOODLE_SYNC_MINUTES || 15) * 60_000;
const healthPath = process.env.MOODLE_HEALTH_PATH || "/data/health.json";
const captureEnabled = process.env.ATTENDANCE_CAPTURE_ENABLED !== "false";
const watchEnabled = captureEnabled && process.env.ATTENDANCE_WATCH_ENABLED !== "false";
const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 3 });
const loginMonitor = createLoginMonitor({ pool });
// Lean Core spool append, flag-guarded: lean_spool.mjs is loaded (dynamic
// import, load failure caught) only when ASSISTHUB_SPOOL_DIR is set. Postgres
// stays the primary write; spool errors are logged and never fail a sync.
const assignmentSpooler = createAssignmentSpooler({
  spoolDir: process.env.ASSISTHUB_SPOOL_DIR,
  importSpool: () => import("./lean_spool.mjs"),
});
let latestBrowserResult = null;
const syncBridge = createSyncBridge({
  env: { ...process.env, MOODLE_GATEWAY_EXPORT_DIR: process.env.MOODLE_GATEWAY_EXPORT_DIR || "/data/gateway-staging" },
  browserScrape: scrape, browserResult: () => latestBrowserResult, saveSnapshot, assignmentSpooler, attendancePool: pool, captureEnabled, watchEnabled,
  shadowAppend: async (dir, entries) => {
    const mod = await import("./lean_spool.mjs");
    for (const entry of entries) await mod.appendEnvelope(dir, "moodle", mod.makeEnvelope(entry));
  },
});

// Top-level status/at belong to the full sync (the Docker healthcheck reads
// `at`); the watcher only fills its own block. Writes are serialized.
let fullSyncHealth = { status: "starting", at: new Date().toISOString() };
let watchHealth = null;
let healthWrite = Promise.resolve();

function writeHealth() {
  const body = { ...fullSyncHealth, ...(watchHealth ? { attendance_watch: watchHealth } : {}) };
  healthWrite = healthWrite.then(async () => {
    await fs.writeFile(`${healthPath}.tmp`, JSON.stringify(body), { mode: 0o600 });
    await fs.rename(`${healthPath}.tmp`, healthPath);
  }).catch((error) => console.error("health_write_failed", error.message));
  return healthWrite;
}

async function health(status, detail = {}) {
  fullSyncHealth = { status, at: new Date().toISOString(), ...detail };
  await writeHealth();
}

function hash(value) {
  return crypto.createHash("sha256").update(JSON.stringify(value)).digest("hex");
}

function idFromUrl(value, fallback) {
  try {
    return new URL(value).searchParams.get("id") || fallback;
  } catch {
    return fallback;
  }
}

async function saveSnapshot(courses, assignments) {
  const client = await pool.connect();
  let runId;
  try {
    await client.query("BEGIN");
    const source = await client.query(
      `INSERT INTO sources(kind, account_label, external_account_id)
       VALUES ('moodle','Monash LMS','lms.monash.edu')
       ON CONFLICT(kind, account_label) DO UPDATE SET enabled=true RETURNING id`,
    );
    const sourceId = source.rows[0].id;
    const run = await client.query(
      "INSERT INTO sync_runs(source_id,status) VALUES($1,'running') RETURNING id",
      [sourceId],
    );
    runId = run.rows[0].id;
    const courseIds = new Map();
    for (const course of courses) {
      const result = await client.query(
        `INSERT INTO courses(source_id,external_course_id,name,url,updated_at)
         VALUES($1,$2,$3,$4,now())
         ON CONFLICT(source_id,external_course_id)
         DO UPDATE SET name=EXCLUDED.name,url=EXCLUDED.url,updated_at=now() RETURNING id`,
        [sourceId, course.externalId, course.name, course.url],
      );
      courseIds.set(course.externalId, result.rows[0].id);
    }
    for (const item of assignments) {
      const courseId = courseIds.get(item.courseExternalId);
      if (!courseId) continue;
      await client.query(
        `INSERT INTO assignments(source_id,course_id,external_assignment_id,title,due_at,submission_status,content_hash,raw_json)
         VALUES($1,$2,$3,$4,$5,$6,$7,$8)
         ON CONFLICT(source_id,external_assignment_id) DO UPDATE SET
           course_id=EXCLUDED.course_id,title=EXCLUDED.title,due_at=EXCLUDED.due_at,
           submission_status=EXCLUDED.submission_status,content_hash=EXCLUDED.content_hash,
           raw_json=EXCLUDED.raw_json,updated_at=now()`,
        [sourceId, courseId, item.externalId, item.title, item.dueAt, item.submissionStatus, hash(item), item],
      );
    }
    await client.query(
      "UPDATE sync_runs SET status='success',finished_at=now(),items_seen=$2 WHERE id=$1",
      [runId, courses.length + assignments.length],
    );
    await client.query("COMMIT");
    return { courses: courses.length, assignments: assignments.length };
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    client.release();
  }
}

// Full-sync page + watcher page; never closed as stray (spec A1).
const protectedPages = new Set();
let latestCourses = null;
// Last login state seen by the full sync. While logged out the watcher does
// not navigate (a fresh Okta flow could disturb the user's login in noVNC).
let sessionLoggedIn = null;
let wakeFullSync = () => {};

async function closeStrayPages(context, loggedIn) {
  const stray = strayPagesToClose(context.pages(), protectedPages, { loggedIn });
  for (const other of stray) await other.close().catch(() => {});
  if (stray.length) console.log("closed_stray_pages", stray.length);
}

// Watcher course list: the latest full-sync scrape, else what the previous
// run stored (so the watcher does not wait for a full sync after restart).
async function getCourses() {
  if (latestCourses?.length) return latestCourses;
  const result = await pool.query(
    `SELECT c.name, c.url, c.external_course_id AS "externalId"
     FROM courses c JOIN sources s ON s.id=c.source_id WHERE s.kind='moodle'`,
  );
  return result.rows;
}

async function scrape(page) {
  if (page.url() === "about:blank") {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 90_000 });
  }
  if (!isMoodleHost(page.url())) {
    // The user may have logged in from another tab: re-check by navigating.
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 90_000 }).catch(() => {});
    await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
  }
  const loggedIn = isMoodleHost(page.url());
  sessionLoggedIn = loggedIn;
  await loginMonitor.observe(loggedIn, "full_sync");
  await closeStrayPages(page.context(), loggedIn);
  if (!loggedIn) {
    await health("login_required", { page: new URL(page.url()).hostname });
    return null;
  }
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: 90_000 });
  await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
  await page.waitForTimeout(2_000);
  const courses = await page.locator('a[href*="/course/view.php?id="]').evaluateAll((links) => {
    const seen = new Set();
    return links.map((link) => ({ name: (link.textContent || "").trim(), url: link.href }))
      .filter((item) => item.name && !seen.has(item.url) && seen.add(item.url));
  });
  for (const course of courses) course.externalId = idFromUrl(course.url, hash(course.url));

  const assignments = [];
  for (const course of courses) {
    const detail = await page.context().newPage();
    try {
      await detail.goto(course.url, { waitUntil: "domcontentloaded", timeout: 60_000 });
      await detail.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
      await detail.waitForTimeout(1_000);
      const found = await detail.locator('a[href*="/mod/assign/view.php?id="]').evaluateAll(assignmentLinks);
      for (const item of found) {
        item.externalId = idFromUrl(item.url, hash(item.url));
        item.courseExternalId = course.externalId;
        await detail.goto(item.url, { waitUntil: "domcontentloaded", timeout: 60_000 });
        await detail.waitForLoadState("networkidle", { timeout: 10_000 }).catch(() => {});
        const pageTitle = await detail.locator("body").evaluate(assignmentPageTitle);
        item.title = resolveAssignmentTitle(pageTitle, item.title);
        const metadata = await detail.locator("body").evaluate((body) => {
          const result = {};
          for (const row of body.querySelectorAll("tr")) {
            const cells = [...row.querySelectorAll("th,td")].map((cell) => (cell.textContent || "").trim());
            if (cells.length < 2) continue;
            const key = cells[0].toLowerCase().replace(/:$/, "");
            if (key === "due date") result.dueText = cells.slice(1).join(" ");
            if (key === "submission status") result.submissionStatus = cells.slice(1).join(" ");
          }
          if (!result.dueText) {
            const dates = body.querySelector('[data-region="activity-dates"], .activity-dates');
            const text = (dates?.textContent || "").replace(/\s+/g, " ").trim();
            const match = text.match(/\bDue:\s*(.+?)(?=\s+(?:Opened|Modified|Closes):|$)/i);
            if (match) result.dueText = match[1].trim();
          }
          return result;
        });
        const parsedDue = metadata.dueText ? Date.parse(metadata.dueText) : NaN;
        item.dueAt = Number.isNaN(parsedDue) ? null : new Date(parsedDue).toISOString();
        item.dueText = metadata.dueText || null;
        item.submissionStatus = metadata.submissionStatus || null;
        assignments.push(item);
      }
    } finally {
      await detail.close();
    }
  }
  const counts = await saveSnapshot(courses, assignments);
  if (assignmentSpooler.enabled) {
    // Only rows saveSnapshot() actually wrote (it skips unknown courses).
    const savedCourses = new Set(courses.map((course) => course.externalId));
    await assignmentSpooler.append(assignments.filter((item) => savedCourses.has(item.courseExternalId)))
      .catch((error) => console.error("moodle_spool_append_failed", error.message));
  }
  latestCourses = courses;
  latestBrowserResult = { courses, assignments };
  // With the watcher on, it owns attendance capture (spec A7).
  if (captureEnabled && !watchEnabled) {
    try {
      counts.attendance = await captureAttendance(page.context(), pool, courses);
    } catch (error) {
      console.error("attendance_capture_failed", error.message);
      counts.attendance = { error: String(error.message).slice(0, 300) };
    }
  }
  return counts;
}

await health("starting");
try {
  const prefsPath = "/data/profile/Default/Preferences";
  const prefs = JSON.parse(await fs.readFile(prefsPath, "utf8"));
  await fs.writeFile(prefsPath, JSON.stringify(withSessionRestore(prefs)));
} catch { /* first run: no profile yet */ }
const context = await chromium.launchPersistentContext("/data/profile", {
  headless: false,
  viewport: { width: 1360, height: 780 },
  args: ["--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check", "--restore-last-session"],
});
let shuttingDown = false;
const watchAbort = new AbortController();
for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, async () => {
    if (shuttingDown) return;
    shuttingDown = true;
    watchAbort.abort();
    // Graceful close lets Chromium persist the session for restore on restart.
    await context.close().catch(() => {});
    await pool.end().catch(() => {});
    process.exit(0);
  });
}
const pages = context.pages();
const page = pages[0] || await context.newPage();
protectedPages.add(page);

if (watchEnabled) {
  const attendancePage = await context.newPage();
  protectedPages.add(attendancePage);
  runAttendanceWatchLoop({
    context, pool, page: attendancePage, getCourses, signal: watchAbort.signal, config: watchConfig(),
    onNewPage: (replacement) => protectedPages.add(replacement),
    deps: {
      ensureSession: async (watcherPage) => {
        if (sessionLoggedIn === false) return false; // full sync owns re-checks while logged out
        const ok = await ensureMoodleSession(watcherPage, url);
        await loginMonitor.observe(ok, "watcher");
        if (!ok) {
          // Session lost between full syncs: re-check now instead of in up to 15 min.
          sessionLoggedIn = false;
          wakeFullSync();
        }
        return ok;
      },
      ...syncBridge.watcherDeps,
    },
    healthSink: (block) => {
      watchHealth = block;
      if (block.status !== "ok" || block.new_assets || block.errors?.length) console.log("attendance_watch", JSON.stringify(block));
      writeHealth();
    },
  }).catch((error) => console.error("attendance_watch_stopped", error.message));
}

while (true) {
  let delay = intervalMs;
  try {
    const counts = await syncBridge.scrape(page);
    // Optional passive export: keep browser transport and all sync results intact.
    const gatewaySession = await refreshGatewaySession({context,page,
      baseUrl:new URL(url).origin,outRef:process.env.MOODLE_GATEWAY_SESSION_EXPORT,
      loginMonitor});
    if (gatewaySession !== 'disabled') console.log('moodle_gateway_session', gatewaySession);
    if (counts?.coursesData) latestCourses = counts.coursesData;
    if (counts) await health("ready", counts);
    else delay = 10_000;
  } catch (error) {
    console.error("moodle_sync_failed", error.message);
    await health("error", { error: error.message.slice(0, 300) });
  }
  await new Promise((resolve) => {
    const timer = setTimeout(resolve, delay);
    wakeFullSync = () => { clearTimeout(timer); resolve(); };
  });
  wakeFullSync = () => {};
}
