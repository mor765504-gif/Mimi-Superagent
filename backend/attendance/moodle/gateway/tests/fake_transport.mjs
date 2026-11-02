import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { GatewayResult, PROTOCOL_VERSION } from '../contracts.mjs';

export const baseUrl = 'https://moodle.example.test/learning/';
export const scope = { site_ref: 'synthetic-site', account_ref: 'synthetic-account', url: `${baseUrl}my/courses.php` };
export const ref = (kind, object_id, course_id = 41) => ({ site_ref: scope.site_ref, account_ref: scope.account_ref, course_id, kind, object_id });
export const fixture = (group, name) => readFileSync(new URL(`./fixtures/${group}/${name}.html`, import.meta.url), 'utf8');
export const jsonFixture = name => JSON.parse(readFileSync(new URL(`./fixtures/catalog/${name}.json`, import.meta.url), 'utf8'));
export const timelineMethod = 'core_course_get_enrolled_courses_by_timeline_classification';
export const stateMethod = 'core_courseformat_get_state';

// Strict G1-shaped AJAX port; synthetic replies only, never network fallback.
export function ajaxTransport(timeline, states, {policy={}, pages={}}={}) {
  const html = fakeTransport(pages, {policy});
  return {...html, async ajax(calls) {
    return calls.map(call => {
      html.calls.push({methodname:call.methodname,args:structuredClone(call.args)});
      const key=call.methodname===timelineMethod ? call.args.offset : call.args.courseid;
      const reply=(call.methodname===timelineMethod ? timeline : states)[key];
      if (reply === undefined) throw new Error(`Missing synthetic AJAX fixture: ${call.methodname}:${key}`);
      if (call.methodname===timelineMethod) {
        if (JSON.stringify(Object.keys(call.args).sort())!==JSON.stringify(['classification','limit','offset','sort']) || call.args.classification!=='all' || call.args.limit!==0) throw new Error('Unexpected timeline args');
      } else if (call.methodname!==stateMethod || JSON.stringify(Object.keys(call.args))!==JSON.stringify(['courseid'])) throw new Error('Unexpected state args');
      return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:`fake-${html.calls.length}`,outcome:reply.outcome ?? 'ok',data:reply.outcome ? null : reply,coverage_gaps:[],evidence:[],error:reply.outcome ? {code:reply.code ?? reply.outcome,message:'Synthetic failure'} : null});
    });
  }};
}

// Catalog uses the strict G1 named-route port. Content retains its host-owned
// object port: an initial url=null asks the host to resolve ObjectRef.
// HTML bytes have a fixture-backed blob reference; there is no network fallback.
export function fakeTransport(pages, { policy = {} } = {}) {
  const calls = [];
  return {
    policy, calls,
    async read(route, args) {
      calls.push({ route, args: structuredClone(args) });
      const routePaths={catalog:'my/courses.php',course:'course/view.php',section:'course/section.php'};
      const routeURL=routePaths[route] ? new URL(routePaths[route],baseUrl) : null;
      if (routeURL) for (const [key,value] of Object.entries(args)) routeURL.searchParams.set(key,String(value));
      const key = args.url ?? routeURL?.href ?? `${args.object_ref.kind}:${args.object_ref.object_id}`;
      const page = pages[key];
      if (page instanceof Error) throw page;
      const request_id = `fake-${calls.length}`;
      if (!page) return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: 'unavailable', data: null, coverage_gaps: [], evidence: [], error: {code: 'missing_fixture', message: `Missing synthetic page: ${key}`} });
      if (page.outcome) return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: page.outcome, data: null, coverage_gaps: [], evidence: [], error: {code: page.outcome, message: 'Synthetic transport failure'} });
      const html = typeof page === 'string' ? page : page.html;
      const url = typeof page === 'string' ? (args.url ?? routeURL?.href ?? `${baseUrl}mod/${args.object_ref.kind}/view.php?id=${args.object_ref.object_id}`) : page.url;
      const hash = createHash('sha256').update(html).digest('hex');
      return GatewayResult({ protocol_version: PROTOCOL_VERSION, request_id, outcome: 'ok', data: {html, url, fetched_at: '2026-10-03T03:00:00Z', blob_ref: `fixture:sha256:${hash}`}, coverage_gaps: [], evidence: [], error: null });
    },
  };
}
