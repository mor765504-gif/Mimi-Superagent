// These callbacks execute in the browser, so keep them self-contained.
export function assignmentLinks(links) {
  const byId = new Map();
  const action = /^(?:add submission|edit submission|remove submission|view submission|view assignment|assignment)$/i;
  for (const link of links) {
    const url = new URL(link.href);
    const id = url.searchParams.get("id");
    if (!id) continue;
    // Activity names are authoritative; secondary action links often come first.
    const name = link.querySelector(".instancename, .activityname");
    const text = ((name || link).textContent || "").replace(/\s+/g, " ").trim();
    const title = url.searchParams.has("action") || action.test(text) ? "" : text;
    const rank = title ? (name ? 2 : 1) : 0;
    const key = `${url.origin}${url.pathname}?id=${id}`;
    const previous = byId.get(key);
    if (!previous || rank > previous.rank) byId.set(key, { title, url: key, rank });
  }
  // Keep unnamed assignments: their detail page may supply the missing name.
  return [...byId.values()].map(({ title, url }) => ({ title, url }));
}

export function assignmentPageTitle(body) {
  // Moodle's generic page h1 can be the course name. Only use activity headings.
  for (const selector of [".activity-header h1", ".activity-header h2", "#region-main [role='main'] > h2", "#region-main > h2"]) {
    const text = (body.querySelector(selector)?.textContent || "").replace(/\s+/g, " ").trim();
    if (text && !/^(?:add submission|edit submission|remove submission|view submission|view assignment|assignment)$/i.test(text)) return text;
  }
  return null;
}

export function resolveAssignmentTitle(pageTitle, linkTitle) {
  const usable = (value) => typeof value === "string" && value.trim() && !/^(?:add submission|edit submission|remove submission|view submission|view assignment|assignment)$/i.test(value.trim());
  if (usable(pageTitle)) return pageTitle.trim();
  if (usable(linkTitle)) return linkTitle.trim();
  return "Unknown assignment";
}
