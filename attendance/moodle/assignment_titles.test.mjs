import test from "node:test";
import assert from "node:assert/strict";
import { assignmentLinks, assignmentPageTitle, resolveAssignmentTitle } from "./assignment_titles.mjs";

// Minimal DOM fixtures mirror the anchor/heading interface used by evaluateAll.
const anchor = (textContent, query = "", activityName = null) => ({
  textContent,
  href: `https://learning.monash.edu/mod/assign/view.php?id=42${query}`,
  querySelector: () => activityName === null ? null : { textContent: activityName },
});

test("action anchor preceding activity link cannot become the assignment title", () => {
  const links = [anchor("Add submission"), anchor("Assignment 1: Research", "", "Assignment 1: Research")];
  assert.deepEqual(assignmentLinks(links), [{ title: "Assignment 1: Research", url: links[0].href }]);
});

test("same id with submission actions is one canonical read-only view", () => {
  for (const links of [
    [anchor("Submit your work", "&action=editsubmission"), anchor("Research report", "&forceview=1")],
    [anchor("Research report"), anchor("Edit submission", "&action=editsubmission")],
  ]) {
    assert.deepEqual(assignmentLinks(links), [{ title: "Research report", url: "https://learning.monash.edu/mod/assign/view.php?id=42" }]);
  }
});

test("action-only activity survives discovery and can obtain its real page name", () => {
  const [item] = assignmentLinks([anchor("Add submission", "&action=editsubmission")]);
  const body = { querySelector: (selector) => selector === ".activity-header h2" ? { textContent: "  Final  report " } : null };
  assert.equal(item.title, "");
  assert.equal(resolveAssignmentTitle(assignmentPageTitle(body), item.title), "Final report");
});

test("course heading and action labels are never guessed to be an activity title", () => {
  const body = { querySelector: (selector) => selector === "h1" ? { textContent: "Course 101" } : selector === ".activity-header h2" ? { textContent: "Add submission" } : null };
  assert.equal(assignmentPageTitle(body), null);
  assert.equal(resolveAssignmentTitle(null, "Research report"), "Research report");
  assert.equal(resolveAssignmentTitle(null, "Add submission"), "Unknown assignment");
});
