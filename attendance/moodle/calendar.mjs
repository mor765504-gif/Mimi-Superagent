// Read-only G0 TeachingCalendar provider. No inferred weeks or break intervals.
import { createHash } from 'node:crypto';
import { TeachingCalendar } from './gateway/contracts.mjs';

const TIMEZONE = 'Asia/Kuala_Lumpur';
// Cast PG dates to text so node-pg's host-local Date parser cannot shift days.
const SQL = 'SELECT teaching_period, week, starts_on::text AS starts_on, ends_on::text AS ends_on, source FROM teaching_weeks WHERE teaching_period=$1 ORDER BY week';

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === 'object') return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
  return value;
}
const encode = value => JSON.stringify(canonical(value));
const digest = value => createHash('sha256').update(encode(value), 'utf8').digest('hex');
const sorted = values => values.map(canonical).sort((a,b) => encode(a) < encode(b) ? -1 : encode(a) > encode(b) ? 1 : 0);
function snapshot(calendar) {
  const checked = TeachingCalendar(calendar);
  return {
    period: checked.period, timezone: checked.timezone,
    weeks: [...checked.weeks].sort((a,b) => a.start_date.localeCompare(b.start_date)),
    explicit_breaks: checked.explicit_breaks.map(entry => ({...entry, evidence_refs:sorted(entry.evidence_refs)}))
      .sort((a,b) => a.start_date.localeCompare(b.start_date)),
    evidence_refs: sorted(checked.evidence_refs),
  };
}

export function calendarRevision(calendar) {
  return digest(snapshot(calendar));
}

/** query(sql, params) returns node-pg {rows}, optionally enriched by a trusted
 * provider with timezone/explicit_breaks/evidence_refs. Plain teaching_weeks
 * cannot prove breaks: gaps stay unknown. No credentials or DB client owned here.
 * Loader revisions additionally bind PG source text (not a fabricated EvidenceRef).
 * Recompute a loaded revision by reloading; calendarRevision hashes snapshot only.
 */
export async function loadTeachingCalendar(period, {query} = {}) {
  if (typeof query !== 'function') throw new TypeError('calendar query is required');
  const result = await query(SQL, [period]);
  const rows = Array.isArray(result) ? result : result?.rows;
  if (!Array.isArray(rows)) throw new TypeError('calendar query must return rows');
  const sources = rows.map(row => {
    if (row.teaching_period != null && row.teaching_period !== period) throw new TypeError('calendar period mismatch');
    return {week:row.week, start_date:row.starts_on, end_date:row.ends_on, source:row.source ?? null};
  }).sort((a,b) => String(a.start_date).localeCompare(String(b.start_date)));
  const calendar = {
    period, timezone:result.timezone ?? TIMEZONE, revision:'pending',
    weeks:sources.map(({week,start_date,end_date}) => ({week,start_date,end_date})),
    explicit_breaks:result.explicit_breaks ?? [], evidence_refs:result.evidence_refs ?? [],
  };
  calendar.revision = digest({calendar:snapshot(calendar), sources});
  return TeachingCalendar(calendar);
}

function localDate(value, timezone) {
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const date = new Date(`${value}T00:00:00Z`);
    if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0,10) !== value || value.startsWith('0000')) throw new TypeError('invalid ISO date');
    return value;
  }
  if (!(value instanceof Date) && !(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value))) {
    throw new TypeError('date or timezone-aware timestamp required');
  }
  if (typeof value === 'string') {
    localDate(value.slice(0,10), timezone);
    if (+value.slice(11,13) > 23 || +value.slice(14,16) > 59 || +value.slice(17,19) > 59 ||
        (!value.endsWith('Z') && (+value.slice(-5,-3) > 23 || +value.slice(-2) > 59))) throw new TypeError('invalid timestamp');
  }
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) throw new TypeError('invalid timestamp');
  const parts = new Intl.DateTimeFormat('en', {timeZone:timezone, year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(date);
  const get = name => parts.find(part => part.type === name).value;
  return `${get('year').padStart(4,'0')}-${get('month')}-${get('day')}`;
}

export function weekFor(date, calendar) {
  const checked = calendar == null ? null : TeachingCalendar(calendar);
  const day = localDate(date, checked?.timezone ?? TIMEZONE);
  const result = {week:null, reason:'unknown', calendar_revision:checked?.revision ?? null};
  if (!checked) return result;
  for (const entry of checked.weeks) if (entry.start_date <= day && day <= entry.end_date) return {...result,week:entry.week,reason:'teaching'};
  for (const entry of checked.explicit_breaks) if (entry.start_date <= day && day <= entry.end_date) return {...result,reason:'break'};
  return result;
}
