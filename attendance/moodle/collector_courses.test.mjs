import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import vm from "node:vm";

// Exercise the production function without collector startup/browser/DB I/O.
const source = await fs.readFile(new URL("./collector.mjs", import.meta.url), "utf8");
const start = source.indexOf("async function getCourses() {");
assert.notEqual(start, -1);
const end = source.indexOf("\n}", start);
assert.notEqual(end, -1);
const getCoursesSource = source.slice(start, end + 2);
const fallbackSQL = 'SELECT c.name, c.url, c.external_course_id AS "externalId" ' +
  "FROM courses c JOIN sources s ON s.id=c.source_id WHERE s.kind='moodle'";

function fixture(latestCourses, rows) {
  const queries = [];
  const getCourses = vm.runInNewContext(`(${getCoursesSource})`, {
    latestCourses,
    pool: { query: async (sql) => {
      queries.push(sql);
      assert.equal(sql.replace(/\s+/g, " ").trim(), fallbackSQL);
      return { rows };
    } },
  });
  return { getCourses, queries };
}

test("empty scrape uses the unchanged Moodle-scoped DB fallback", async () => {
  const emptyCache = [];
  const stored = [{ name: "Stored Moodle course", url: "fixture-course", externalId: "fixture" }];
  const { getCourses, queries } = fixture(emptyCache, stored);
  assert.equal(await getCourses(), stored);
  assert.equal(queries.length, 1);
  assert.deepEqual(emptyCache, []);
});

test("nonempty scrape stays authoritative and never merges persisted courses", async () => {
  const current = [{ name: "Current Moodle course", url: "current-course", externalId: "current" }];
  const { getCourses, queries } = fixture(current, [{ externalId: "old-course-must-not-reappear" }]);
  assert.equal(await getCourses(), current);
  assert.equal(queries.length, 0);
});

test("startup and empty DB fallback preserve an empty result without inventing courses", async () => {
  for (const cache of [null, []]) {
    const rows = [];
    const { getCourses, queries } = fixture(cache, rows);
    assert.equal(await getCourses(), rows);
    assert.equal(queries.length, 1);
  }
});
