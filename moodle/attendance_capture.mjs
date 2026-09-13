// Attendance evidence capture, run inside the existing authenticated
// Playwright context after each collector cycle. It only discovers and stores
// evidence (post text/tables/links + image bytes). Vision/DOCX extraction runs
// on the host (extractor/), never here.
import fs from "node:fs/promises";
import {
  courseCodeFromName, currentTeachingWeek, imageLocator, isAttendanceCandidate, linkedDocuments,
  postContentHash, selectContentImages, sha256, shouldCaptureDiscussion, teachingPeriodFromName, weekFromText,
} from "./attendance_helpers.mjs";

const week1Start = process.env.ATTENDANCE_WEEK1_START || "2026-07-27";
const periodFilter = process.env.ATTENDANCE_TEACHING_PERIOD || "S2 2026";
const recaptureMs = Number(process.env.ATTENDANCE_RECAPTURE_MINUTES || 60) * 60_000;
const debugDir = process.env.ATTENDANCE_DEBUG_DIR || "";
const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

const lastCaptured = new Map(); // discussionId -> epoch ms (process lifetime)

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
  return page.locator('a[href*="/mod/forum/discuss.php?d="]').evaluateAll((links) => {
    const byId = new Map();
    for (const a of links) {
      const id = new URL(a.href).searchParams.get("d");
      const text = (a.getAttribute("title") || a.textContent || "").replace(/\s+/g, " ").trim();
      if (!id || !text) continue;
      const prev = byId.get(id);
      if (!prev || text.length > prev.title.length) byId.set(id, { id, title: text, href: `${new URL(a.href).origin}/mod/forum/discuss.php?d=${id}` });
    }
    return [...byId.values()];
  });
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

// Insert an asset version; identical (url, locator, sha) is a no-op touch.
// A new sha for the same (post, locator) supersedes older versions (test J).
async function upsertAsset(client, asset) {
  const inserted = await client.query(
    `INSERT INTO attendance_assets(post_id,teaching_period,course_code,source_kind,source_url,locator,week_hint,week_hint_source,
       mime,bytes,sha256,byte_length,fetch_status,fetch_error,extraction_status)
     VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)
     ON CONFLICT(source_url,locator,sha256) DO UPDATE SET last_seen_at=now(),week_hint=COALESCE(EXCLUDED.week_hint,attendance_assets.week_hint),
       extraction_status=CASE WHEN attendance_assets.extraction_status='resource_unreadable' AND EXCLUDED.fetch_status='fetched' THEN 'pending' ELSE attendance_assets.extraction_status END
     RETURNING id, (xmax = 0) AS inserted`,
    [asset.postId, asset.period, asset.courseCode, asset.kind, asset.url, asset.locator, asset.weekHint, asset.weekHintSource,
      asset.mime || null, asset.bytes || null, asset.sha || "", asset.bytes ? asset.bytes.length : null,
      asset.fetchStatus, asset.fetchError || null, asset.fetchStatus === "fetched" ? "pending" : "resource_unreadable"],
  );
  const { id, inserted: isNew } = inserted.rows[0];
  if (isNew && asset.sha) {
    await client.query(
      `UPDATE attendance_assets SET extraction_status='superseded'
       WHERE post_id=$1 AND locator=$2 AND id<>$3 AND sha256<>'' AND extraction_status<>'superseded'`,
      [asset.postId, asset.locator, id],
    );
  }
  return { id, isNew };
}

async function captureDiscussion(page, pool, meta, discussion, stats) {
  await page.goto(discussion.href, { waitUntil: "domcontentloaded", timeout: 60_000 });
  await settle(page);
  await waitForImages(page);
  const posts = await page.evaluate(snapshotPosts);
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
        for (const img of selectContentImages(post.images)) {
          const locator = imageLocator(img);
          const got = await fetchImage(page, img);
          if (got.error) stats.unreadable += 1; else stats.images += 1;
          const r = await upsertAsset(client, { ...base, postId, kind: "moodle_image", url: img.src.replace(/tokenpluginfile\.php\/[0-9a-f]+\//, "tokenpluginfile.php/<token>/"),
            locator, bytes: got.bytes, mime: got.mime, sha: got.bytes ? sha256(got.bytes) : "",
            fetchStatus: got.error ? "unreadable" : "fetched", fetchError: got.error });
          if (r.isNew) stats.newAssets += 1;
        }
        for (const doc of linkedDocuments(post.links)) {
          await upsertAsset(client, { ...base, postId, kind: "linked_document", url: doc.href.split("#")[0], locator: `${doc.kind}:${doc.fileId || ""}`,
            sha: "", fetchStatus: "fetched" });
        }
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

export async function captureAttendance(context, pool, courses) {
  const stats = { courses: 0, discussions: 0, posts: 0, images: 0, unreadable: 0, newAssets: 0, errors: [] };
  const now = Date.now();
  const currentWeek = currentTeachingWeek(new Date(now), week1Start);
  const page = await context.newPage();
  try {
    for (const course of courses) {
      const courseCode = courseCodeFromName(course.name);
      const period = teachingPeriodFromName(course.name);
      if (!courseCode || period !== periodFilter) continue;
      stats.courses += 1;
      try {
        await page.goto(course.url, { waitUntil: "domcontentloaded", timeout: 60_000 });
        await settle(page);
        const forums = await forumLinks(page);
        const chosen = forums.filter((f) => /announcement|attendance|news/i.test(f.text));
        for (const forum of (chosen.length ? chosen : forums).slice(0, 3)) {
          await page.goto(forum.href, { waitUntil: "domcontentloaded", timeout: 60_000 });
          await settle(page);
          const allDiscussions = await discussionLinks(page);
          if (debugDir) {
            await fs.mkdir(debugDir, { recursive: true }).catch(() => {});
            await fs.writeFile(`${debugDir}/forum-${courseCode}.json`, JSON.stringify({ forums, forum, allDiscussions, url: page.url() }, null, 1)).catch(() => {});
          }
          const discussions = allDiscussions.filter((d) => isAttendanceCandidate(d.title));
          for (const discussion of discussions) {
            const weekHint = weekFromText(discussion.title);
            if (!shouldCaptureDiscussion({ weekHint, lastCapturedAt: lastCaptured.get(discussion.id), now, currentWeek, recaptureMs })) continue;
            try {
              await captureDiscussion(page, pool, { period, courseCode, courseId: course.externalId }, discussion, stats);
              lastCaptured.set(discussion.id, now);
              stats.discussions += 1;
            } catch (error) {
              stats.errors.push(`${courseCode}:d${discussion.id}:${String(error.message).slice(0, 120)}`);
            }
          }
        }
      } catch (error) {
        stats.errors.push(`${courseCode}:${String(error.message).slice(0, 120)}`);
      }
    }
  } finally {
    await page.close();
  }
  return { ...stats, currentWeek, errors: stats.errors.slice(0, 5) };
}
