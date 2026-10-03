import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { GatewayResult, PROTOCOL_VERSION } from '../contracts.mjs';

export const baseUrl = 'https://moodle.example.test/learning/';
export const scope = { site_ref: 'synthetic-site', account_ref: 'synthetic-account', url: `${baseUrl}my/courses.php` };
export const ref = (kind, object_id, course_id = 41) => ({ site_ref: scope.site_ref, account_ref: scope.account_ref, course_id, kind, object_id });
export const fixture = (group, name) => readFileSync(new URL(`./fixtures/${group}/${name}.html`, import.meta.url), 'utf8');

// Host-owned offline port: read('catalog'|'object', {scope|object_ref, url}).
// An initial object read has url=null: the host resolves ObjectRef to a route.
// HTML bytes have a fixture-backed blob reference; there is no network fallback.
export function fakeTransport(pages, { policy = {} } = {}) {
  const calls = [];
  return {
    policy, calls,
    async read(route, args) {
      calls.push({ route, args: structuredClone(args) });
      const key = args.url ?? `${args.object_ref.kind}:${args.object_ref.object_id}`;
      const page = pages[key];
      if (page instanceof Error) throw page;
      const request_id = `fake-${calls.length}`;
      if (!page) return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: 'unavailable', data: null, coverage_gaps: [], evidence: [], error: {code: 'missing_fixture', message: `Missing synthetic page: ${key}`} });
      if (page.outcome) return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: page.outcome, data: null, coverage_gaps: [], evidence: [], error: {code: page.outcome, message: 'Synthetic transport failure'} });
      const html = typeof page === 'string' ? page : page.html;
      const url = typeof page === 'string' ? (args.url ?? `${baseUrl}mod/${args.object_ref.kind}/view.php?id=${args.object_ref.object_id}`) : page.url;
      const hash = createHash('sha256').update(html).digest('hex');
      return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: 'ok', data: {html, url, fetched_at: '2026-10-03T03:00:00Z', blob_ref: `fixture:sha256:${hash}`}, coverage_gaps: [], evidence: [], error: null });
    },
  };
}
