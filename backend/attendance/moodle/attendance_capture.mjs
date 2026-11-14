// Attendance evidence capture, run inside the existing authenticated
// Playwright context by the attendance watcher (or after a full sync). It only discovers and stores
// evidence (post text/tables/links + image bytes). Vision/DOCX extraction runs
// on the host (extractor/), never here.
import fs from "node:fs/promises";
import {
  courseCodeFromName, currentTeachingWeek, imageLocator, isAttendanceCandidate, linkedDocuments,
  groupDiscussionLinks, postContentHash, selectContentImages, sha256, shouldCaptureDiscussion, teachingPeriodFromName, weekFromText,
} from "./attendance_helpers.mjs";
import { loadTeachingCalendar, weekFor } from "./calendar.mjs";

const periodFilter = process.env.ATTENDANCE_TEACHING_PERIOD || "S2 2026";
const recaptureMs = Number(process.env.ATTENDANCE_RECAPTURE_MINUTES || 60) * 60_000;
const debugDir = process.env.ATTENDANCE_DEBUG_DIR || "";
const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

const lastCaptured = new Map(); // discussionId -> epoch ms (process lifetime)
const calendarRevisions = new WeakMap(); // recapture map -> last period/revision

async function settle(page, timeout = 15_000) {
  await page.waitForLoadState("networkidle", { timeout }).catch(() => {});
}

async function forumLinks(page) {
  return page.locator('a[href*="/mod/forum/view.php"]').evaluateAll((links) => {
    const seen = new Set();
    return links.map((a) => ({ href: a.href, text: (a.textContent || "").replace(/\s+/g, " ").trim() }))
      .filter((l) => l.href && !seen.has(l.href) && seen.add(l.href));
  });
}

async function discussionLinks(page) {
  const raw = await page.locator('a[href*="/mod/forum/discuss.php?d="]').evaluateAll((links) => links.map((a) => ({
    href: a.href, text: (a.getAttribute("title") || a.textContent || "").replace(/\s+/g, " ").trim(),
  })));
  return groupDiscussionLinks(raw);
}

// Runs in the browser: snapshot every post on a discussion page.
function snapshotPosts() {
  const nodes = [...document.querySelectorAll("[data-post-id], article[id^='p'], div.forumpost[id^='p']")];
  const seen = new Set();
  let imageCounter = 0;
  const posts = [];
  for (const el of nodes) {
    const postId = el.getAttribute("data-post-id") || (el.id || "").replace(/^p/, "");
    if (!postId || seen.has(postId)) continue;
    seen.add(postId);
    const content = el.querySelector(".post-content-container, [data-region-content='forum-post-core-content'], .posting, .content") || el;
    const subjectEl = el.querySelector("[data-region-content='forum-post-core-subject'], .subject, h3, h4");
    const authorEl = el.querySelector("[data-region-content='forum-post-core-author'], .author a, header a[href*='/user/view.php']");
    const timeEl = el.querySelector("time[datetime]");
    const images = [...content.querySelectorAll("img")].map((img, index) => {
      const tag = `ah-${imageCounter++}`;
      img.setAttribute("data-ah-img", tag);
      return {
        index, tag, src: img.currentSrc || img.src, className: img.className || "", alt: img.alt || "",
        width: img.width, height: img.height, naturalWidth: img.naturalWidth, naturalHeight: img.naturalHeight,
        complete: img.complete, inHeader: Boolean(img.closest("header, .picture, .author")),
      };
    });
    const links = [...content.querySelectorAll("a[href]")].map((a) => ({ href: a.href, text: (a.textContent || "").trim() }));
    const tables = [...content.querySelectorAll("table")].map((t) =>
      [...t.querySelectorAll("tr")].map((tr) => [...tr.querySelectorAll("th,td")].map((c) => (c.textContent || "").replace(/\s+/g, " ").trim())));
    const attachments = [...el.querySelectorAll("a[href*='/mod_forum/attachment/']")].map((a) => ({ href: a.href, text: (a.textContent || "").trim() }));
    posts.push({
      postId, title: (subjectEl?.textContent || "").replace(/\s+/g, " ").trim(),
      author: (authorEl?.textContent || "").replace(/\s+/g, " ").trim(),
      postedAt: timeEl?.getAttribute("datetime") || null,
      text: (content.innerText || content.textContent || "").trim(), html: content.innerHTML,
      images, links, tables, attachments,
    });
  }
  return posts;
}

async function waitForImages(page) {
  await page.waitForFunction(() => [...document.images].every((img) => img.complete), null, { timeout: 20_000 }).catch(() => {});
}

// Pixels via the authenticated context: original bytes first (stable hash),
// element screenshot as fallback. Returns {bytes, mime, method} or {error}.
async function fetchImage(page, img) {
  try {
    const response = await page.context().request.get(img.src, { timeout: 30_000, maxRedirects: 3 });
    const mime = (response.headers()["content-type"] || "").split(";")[0];
    if (response.ok() && mime.startsWith("image/")) {
      const bytes = await response.body();
      if (bytes.length > 0 && bytes.length <= MAX_IMAGE_BYTES) return { bytes, mime, method: "authenticated_request" };
    }
  } catch { /* fall back to screenshot */ }
  try {
    const locator = page.locator(`img[data-ah-img="${img.tag}"]`);
    await locator.scrollIntoViewIfNeeded({ timeout: 10_000 });
    const ok = await locator.evaluate((el) => el.complete && el.naturalWidth > 0);
    if (!ok) return { error: "image_not_loaded" };
    const bytes = await locator.screenshot({ type: "png", timeout: 20_000 });
    return { bytes, mime: "image/png", method: "element_screenshot" };
  } catch (error) {
    return { error: `image_fetch_failed:${String(error.message).slice(0, 160)}` };
  }
}

async function upsertPost(client, meta, post) {
  const result = await client.query(
    `INSERT INTO attendance_posts(teaching_period,course_code,moodle_course_id,discussion_id,post_id,post_url,title,author,
       posted_at,body_text,body_html,links,tables,attachments,week_hint,content_sha256)
     VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
     ON CONFLICT(post_id) DO UPDATE SET title=EXCLUDED.title,author=EXCLUDED.author,posted_at=EXCLUDED.posted_at,
       body_text=EXCLUDED.body_text,body_html=EXCLUDED.body_html,links=EXCLUDED.links,tables=EXCLUDED.tables,
       attachments=EXCLUDED.attachments,week_hint=EXCLUDED.week_hint,content_sha256=EXCLUDED.content_sha256,
       last_seen_at=now(),captured_at=CASE WHEN attendance_posts.content_sha256<>EXCLUDED.content_sha256 THEN now() ELSE attendance_posts.captured_at END
     RETURNING id`,
    [meta.period, meta.courseCode, meta.courseId, meta.discussionId, post.postId, meta.postUrl, post.title, post.author,
      post.postedAt, post.text, post.html, JSON.stringify(post.links), JSON.stringify(post.tables),
      JSON.stringify(post.attachments), post.weekHint, post.contentSha256],
  );
  return result.rows[0].id;
}

// Activate the observed asset version while retaining historical rows and attempts.
// A new sha for the same (post, locator) supersedes older versions (test J).
// A resulting fetched+pending row wakes the extractor: pg_notify inside the
// caller's transaction is delivered on COMMIT. The row is the durable queue;
// the notification is only a hint.
export async function upsertAsset(client, asset) {
  // The caller owns the transaction. Serialize versions through their post,
  // including a previously seen hash becoming current again.
  await client.query("SELECT id FROM attendance_posts WHERE id=$1 FOR UPDATE", [asset.postId]);
  const inserted = await client.query(
    `INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,week_hint_source,
       mime,bytes,sha256,byte_length,fetch_status,fetch_error,extraction_status)
     VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
     ON CONFLICT(source_url,locator,sha256) DO UPDATE SET last_seen_at=now(),week_hint=EXCLUDED.week_hint,week_hint_source=EXCLUDED.week_hint_source,
       fetch_status=EXCLUDED.fetch_status,fetch_error=EXCLUDED.fetch_error,
       bytes=COALESCE(EXCLUDED.bytes,attendance_assets.bytes),mime=COALESCE(EXCLUDED.mime,attendance_assets.mime),
       byte_length=COALESCE(EXCLUDED.byte_length,attendance_assets.byte_length),
       extraction_status=CASE WHEN attendance_assets.extraction_status IN ('superseded','resource_unreadable')
         OR attendance_assets.week_hint IS DISTINCT FROM EXCLUDED.week_hint
         OR attendance_assets.week_hint_source IS DISTINCT FROM EXCLUDED.week_hint_source
         THEN EXCLUDED.extraction_status ELSE attendance_assets.extraction_status END
     RETURNING id, (xmax = 0) AS inserted, fetch_status, extraction_status`,
    [asset.postId, asset.period, asset.courseCode, asset.kind, asset.url, asset.locator, asset.weekHint, asset.weekHintSource,
      asset.mime || null, asset.bytes || null, asset.sha || "", asset.bytes ? asset.bytes.length : null,
      asset.fetchStatus, asset.fetchError || null, asset.fetchStatus === "fetched" ? "pending" : "resource_unreadable"],
  );
  const { id, inserted: isNew, fetch_status: fetchStatus, extraction_status: extractionStatus } = inserted.rows[0];
  if (asset.sha || asset.fetchStatus === "unreadable") {
    await client.query(
      `UPDATE attendance_assets SET extraction_status='superseded'
       WHERE post_id=$1 AND locator=$2 AND id<>$3 AND extraction_status<>'superseded'`,
      [asset.postId, asset.locator, id],
    );
  }
  const wakeRequested = fetchStatus === "fetched" && extractionStatus === "pending";
  if (wakeRequested) await client.query("SELECT pg_notify('assisthub_attendance_ready', $1)", [String(id)]);
  return { id, isNew, extractionStatus, wakeRequested };
}

async function captureDiscussion(page, pool, meta, discussion, stats, injected = {}) {
  let posts = injected.posts;
  if (!posts) {
  await page.goto(discussion.href, { waitUntil: "domcontentloaded", timeout: 60_000 });
  await settle(page);
  await waitForImages(page);
  posts = await page.evaluate(snapshotPosts);
  }
  if (debugDir && !stats.dumped) {
    stats.dumped = true;
    await fs.mkdir(debugDir, { recursive: true }).catch(() => {});
    await fs.writeFile(`${debugDir}/discussion-${discussion.id}.json`, JSON.stringify(posts.map((p) => ({ ...p, html: p.html.slice(0, 4000) })), null, 1)).catch(() => {});
  }
  const threadIsCandidate = isAttendanceCandidate(discussion.title);
  const client = await pool.connect();
  try {
    for (const post of posts) {
      if (!threadIsCandidate && !isAttendanceCandidate(post.title, post.text)) continue;
      const titleWeek = weekFromText(post.title) ?? weekFromText(discussion.title);
      const bodyWeek = weekFromText(post.text);
      post.weekHint = titleWeek ?? bodyWeek ?? null;
      const weekHintSource = titleWeek != null ? "post_title" : bodyWeek != null ? "post_body" : null;
      post.contentSha256 = postContentHash(post);
      const postUrl = `${discussion.href}#p${post.postId}`;
      const base = { period: meta.period, courseCode: meta.courseCode, weekHint: post.weekHint, weekHintSource };
      await client.query("BEGIN");
      try {
        const postId = await upsertPost(client, { ...meta, discussionId: discussion.id, postUrl }, post);
        const textPayload = JSON.stringify({ text: post.text, tables: post.tables });
        await upsertAsset(client, { ...base, postId, kind: "moodle_text", url: postUrl, locator: "body",
          bytes: Buffer.from(textPayload), mime: "application/json", sha: sha256(textPayload), fetchStatus: "fetched" });
        const observedLocators = ["body"];
        for (const img of selectContentImages(post.images)) {
          const locator = imageLocator(img);
          observedLocators.push(locator);
          const got = injected.fetchImage ? await injected.fetchImage(img) : await fetchImage(page, img);
          if (got.error) stats.unreadable += 1; else stats.images += 1;
          const r = await upsertAsset(client, { ...base, postId, kind: "moodle_image", url: img.src.replace(/tokenpluginfile\.php\/[0-9a-f]+\//, "tokenpluginfile.php/<token>/"),
            locator, bytes: got.bytes, mime: got.mime, sha: got.bytes ? sha256(got.bytes) : "",
            fetchStatus: got.error ? "unreadable" : "fetched", fetchError: got.error });
          if (r.isNew) stats.newAssets += 1;
        }
        for (const doc of linkedDocuments(post.links)) {
          observedLocators.push(`${doc.kind}:${doc.fileId || ""}`);
          await upsertAsset(client, { ...base, postId, kind: "linked_document", url: doc.href.split("#")[0], locator: `${doc.kind}:${doc.fileId || ""}`,
            sha: "", fetchStatus: "fetched" });
        }
        // The complete post snapshot also proves previously listed resources
        // were removed. Retain their rows while retiring their current support.
        await client.query(
          `UPDATE attendance_assets SET extraction_status='superseded'
           WHERE post_id=$1 AND source_kind IN ('moodle_text','moodle_image','linked_document')
             AND locator<>ALL($2::text[]) AND extraction_status<>'superseded'`,
          [postId, observedLocators],
        );
        await client.query("COMMIT");
        stats.posts += 1;
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    }
  } finally {
    client.release();
  }
}

export function normalizeAttendanceTargets(targets) {
  const seen = new Set();
  const out = [];
  for (const t of targets || []) {
    if (!t || !t.courseCode || !t.period || !t.forumUrl || seen.has(t.forumUrl)) continue;
    seen.add(t.forumUrl);
    out.push({ courseCode: t.courseCode, period: t.period, courseId: t.courseId ?? null, forumUrl: t.forumUrl, forumTitle: t.forumTitle || "" });
  }
  return out;
}

// Slow path (every ~30 min): open course pages and pick the forums that carry
// attendance announcements. The result is cached by the watcher.
export async function discoverAttendanceTargets(page, courses) {
  const targets = [];
  const errors = [];
  for (const course of courses) {
    const courseCode = courseCodeFromName(course.name);
    const period = teachingPeriodFromName(course.name);
    if (!courseCode || period !== periodFilter) continue;
    try {
      await page.goto(course.url, { waitUntil: "domcontentloaded", timeout: 60_000 });
      await settle(page);
      const forums = await forumLinks(page);
      const chosen = forums.filter((f) => /announcement|attendance|news/i.test(f.text));
      for (const forum of (chosen.length ? chosen : forums).slice(0, 3)) {
        targets.push({ courseCode, period, courseId: course.externalId, forumUrl: forum.href, forumTitle: forum.text });
      }
    } catch (error) {
      errors.push(`${courseCode}:discover:${String(error.message).slice(0, 120)}`);
    }
  }
  const result = normalizeAttendanceTargets(targets);
  result.errors = errors;
  return result;
}

const legacyPolicy = ({ weekHint, lastCapturedAt, now, currentWeek }) =>
  shouldCaptureDiscussion({ weekHint: currentWeek == null ? null : weekHint, lastCapturedAt, now, currentWeek, recaptureMs });

// Fast path: scan cached forum targets only; open a discussion when the
// policy says so. options.page reuses a caller-owned page (left open).
export async function captureAttendanceTargets(context, pool, targets, options = {}) {
  const stats = { courses: 0, forums: 0, discussions: 0, posts: 0, images: 0, unreadable: 0, newAssets: 0, errors: [] };
  const now = options.now ?? Date.now();
  const calendarSource = process.env.ATTENDANCE_CALENDAR_SOURCE || "calendar";
  const calendar = Object.hasOwn(options, "calendar") ? options.calendar : calendarSource === "legacy" ? null : await loadTeachingCalendar(
    targets[0]?.period || periodFilter, { query: pool.query?.bind(pool) },
  ).catch(() => null);
  const calendarWeek = calendarSource === "legacy"
    ? { week: currentTeachingWeek(new Date(now), undefined, { source: "legacy" }), calendar_revision: "legacy" }
    : weekFor(new Date(now), calendar);
  const currentWeek = Object.hasOwn(options, "currentWeek") ? options.currentWeek : calendarWeek.week;
  const seenMap = options.lastCaptured || lastCaptured;
  const calendarRevision = options.calendarRevision ?? calendarWeek.calendar_revision;
  if (calendarRevisions.has(seenMap) && calendarRevisions.get(seenMap) !== calendarRevision) seenMap.clear();
  calendarRevisions.set(seenMap, calendarRevision);
  if (options.transport) {
    const httpCapture = options.httpCapture || (await import("./gateway/sync_bridge.mjs")).captureHttpTargets;
    return httpCapture(options.transport, pool, targets, { ...options, now, currentWeek, calendar, calendarRevision, lastCaptured: seenMap,
      persistDiscussion: async (meta, discussion, posts, stats) => captureDiscussion(null, pool, meta, discussion, stats, {
        posts,
        fetchImage: async (img) => {
          try {
            if (!options.fetchAsset) return { error: "http_asset_unbound" };
            const fetched = await options.fetchAsset(options.transport, { source_ref: meta.object_ref, url: img.src,
              original_name: decodeURIComponent(new URL(img.src).pathname.split("/").pop()), cmid: null, module_instance_id: null }, options.limits || {}, options.staging);
            const proof = fetched.evidence_ref || (fetched.blob_ref ? fetched : null);
            const bytes = fetched.bytes || (proof && options.readAssetBytes ? await options.readAssetBytes(proof) : null);
            return bytes ? { bytes, mime: proof?.mime || fetched.mime } : { error: "http_asset_unavailable" };
          } catch { return { error: "http_asset_failed" }; }
        },
      }),
    });
  }
  const shouldCapture = options.shouldCapture || legacyPolicy;
  const dumpDir = options.debugDir ?? debugDir;
  const ownPage = !options.page;
  const page = options.page || await context.newPage();
  const courses = new Set();
  try {
    for (const target of targets) {
      const { courseCode, period, courseId } = target;
      courses.add(courseCode);
      try {
        await page.goto(target.forumUrl, { waitUntil: "domcontentloaded", timeout: 60_000 });
        await settle(page);
        const allDiscussions = await discussionLinks(page);
        stats.forums += 1;
        if (dumpDir) {
          await fs.mkdir(dumpDir, { recursive: true }).catch(() => {});
          await fs.writeFile(`${dumpDir}/forum-${courseCode}.json`, JSON.stringify({ target, allDiscussions, url: page.url() }, null, 1)).catch(() => {});
        }
        for (const discussion of allDiscussions.filter((d) => isAttendanceCandidate(d.title))) {
          const weekHint = weekFromText(discussion.title);
          if (!shouldCapture({ discussion, weekHint, lastCapturedAt: seenMap.get(discussion.id), now, currentWeek })) continue;
          try {
            await captureDiscussion(page, pool, { period, courseCode, courseId }, discussion, stats);
            seenMap.set(discussion.id, now);
            stats.discussions += 1;
          } catch (error) {
            stats.errors.push(`${courseCode}:d${discussion.id}:${String(error.message).slice(0, 120)}`);
          }
        }
      } catch (error) {
        stats.errors.push(`${courseCode}:${String(error.message).slice(0, 120)}`);
      }
    }
  } finally {
    if (ownPage) await page.close();
  }
  stats.courses = courses.size;
  return { ...stats, outcome: stats.errors.length || stats.unreadable ? "partial" : "ok", currentWeek, errors: stats.errors.slice(0, 5) };
}

// Compatibility wrapper: one discovery + one scan with the legacy policy.
export async function captureAttendance(context, pool, courses) {
  const page = await context.newPage();
  try {
    const targets = await discoverAttendanceTargets(page, courses);
    const stats = await captureAttendanceTargets(context, pool, targets, { page });
    return { ...stats, outcome: targets.errors.length ? "partial" : stats.outcome, errors: [...targets.errors, ...stats.errors].slice(0, 5) };
  } finally {
    await page.close();
  }
}
