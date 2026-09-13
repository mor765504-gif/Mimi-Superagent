import crypto from "node:crypto";
import fs from "node:fs/promises";
import process from "node:process";
import { chromium } from "playwright";
import pg from "pg";
import { assignmentLinks, assignmentPageTitle, resolveAssignmentTitle } from "./assignment_titles.mjs";
import { captureAttendance } from "./attendance_capture.mjs";
import { isMoodleHost, isStrayPage, withSessionRestore } from "./attendance_helpers.mjs";

const { Pool } = pg;
const url = process.env.MOODLE_URL || "https://learning.monash.edu/my/courses.php";
const intervalMs = Number(process.env.MOODLE_SYNC_MINUTES || 15) * 60_000;
const healthPath = process.env.MOODLE_HEALTH_PATH || "/data/health.json";
const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 2 });

async function health(status, detail = {}) {
  const body = { status, at: new Date().toISOString(), ...detail };
  await fs.writeFile(`${healthPath}.tmp`, JSON.stringify(body), { mode: 0o600 });
  await fs.rename(`${healthPath}.tmp`, healthPath);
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

async function closeStrayPages(keep, loggedIn) {
  let closed = 0;
  for (const other of keep.context().pages()) {
    if (other === keep || !isStrayPage(other.url(), { loggedIn })) continue;
    await other.close().catch(() => {});
    closed += 1;
  }
  if (closed) console.log("closed_stray_pages", closed);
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
  await closeStrayPages(page, loggedIn);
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
  if (process.env.ATTENDANCE_CAPTURE_ENABLED !== "false") {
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
for (const signal of ["SIGTERM", "SIGINT"]) {
  process.on(signal, async () => {
    if (shuttingDown) return;
    shuttingDown = true;
    // Graceful close lets Chromium persist the session for restore on restart.
    await context.close().catch(() => {});
    await pool.end().catch(() => {});
    process.exit(0);
  });
}
const pages = context.pages();
const page = pages[0] || await context.newPage();

while (true) {
  let delay = intervalMs;
  try {
    const counts = await scrape(page);
    if (counts) await health("ready", counts);
    else delay = 10_000;
  } catch (error) {
    console.error("moodle_sync_failed", error.message);
    await health("error", { error: error.message.slice(0, 300) });
  }
  await new Promise((resolve) => setTimeout(resolve, delay));
}
