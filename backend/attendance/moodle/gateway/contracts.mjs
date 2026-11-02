/** Offline Moodle gateway v1 JSON contracts. No transport or authority checks.
 * ObjectRef is the F0 five-field identity; the independent module IDs live on
 * EvidenceRef. Unknown scalars must be explicit null, never omitted or blank.
 * Coverage: {scope, items:[{name,status}], complete_within_scope}.
 * Components: {name,status,data,evidence_refs}. Calendar intervals are inclusive
 * {week,start_date,end_date} / {start_date,end_date,evidence_refs}.
 * Constructors return independent JSON objects, suitable for JSONL serialization.
 */
export const PROTOCOL_VERSION = 'moodle-gateway/v1';
export const OUTCOMES = Object.freeze(['ok', 'partial', 'empty', 'login_required', 'denied', 'unavailable']);
export const OPERATIONS = Object.freeze(['probe', 'catalog', 'read', 'bundle', 'changes']);
export const COVERAGE_STATUSES = Object.freeze(['fetched', 'explicitly_absent', 'inaccessible', 'not_checked', 'budget_exceeded', 'parse_failed', 'external_handoff']);
export const CAPABILITY_OUTCOMES = Object.freeze(['supported', 'unsupported', 'denied', 'login_required', 'transient', 'unverified']);
export class ContractError extends TypeError {}
const require = (condition, message) => { if (!condition) throw new ContractError(message); };
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype;
function json(value) {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return;
  if (typeof value === 'number') { require(Number.isFinite(value), 'nonfinite JSON number'); return; }
  if (Array.isArray(value)) { for (let i = 0; i < value.length; i++) { require(i in value, 'sparse array'); json(value[i]); } return; }
  require(object(value), 'value must be JSON');
  for (const child of Object.values(value)) json(child);
}
function shape(value, required, optional = []) {
  require(object(value), 'expected object');
  require(required.every(key => Object.hasOwn(value, key)) && Object.keys(value).every(key => [...required, ...optional].includes(key)), 'fields mismatch');
}
function text(value, nullable = false) {
  require((nullable && value === null) || (typeof value === 'string' && value.trim().length > 0), 'expected nonblank text or explicit null');
}
function id(value) { require((Number.isSafeInteger(value) && value > 0) || (typeof value === 'string' && value.trim().length > 0), 'invalid object ID'); }
function positive(value) { require(Number.isSafeInteger(value) && value > 0, 'expected positive integer'); }
function array(value, check) { require(Array.isArray(value), 'expected array'); if (check) value.forEach(check); }
function oneOf(value, values) { require(typeof value === 'string' && values.includes(value), 'unknown enum value'); }
function date(value) {
  require(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value), 'expected ISO date');
  const parsed = new Date(`${value}T00:00:00Z`);
  require(Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value && !value.startsWith('0000'), 'invalid date');
}
function timestamp(value, nullable = false) {
  if (value === null && nullable) return;
  require(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value), 'expected timestamp with timezone');
  date(value.slice(0, 10));
  require(+value.slice(11, 13) < 24 && +value.slice(14, 16) < 60 && +value.slice(17, 19) < 60 && Number.isFinite(Date.parse(value)), 'invalid timestamp');
  if (!value.endsWith('Z')) require(+value.slice(-5, -3) < 24 && +value.slice(-2) < 60, 'invalid timezone offset');
}
function locator(value) {
  require(object(value), 'unknown locator uses empty array');
  const shapes = {page:['page'], paragraph:['paragraph'], table_cell:['table','row','column'], time_range:['start_s','end_s'], bbox:['x','y','width','height'], dom_path:['path']};
  require(Object.hasOwn(shapes, value.kind), 'unknown locator kind');
  shape(value, ['kind', ...shapes[value.kind]]);
  if (value.kind === 'dom_path') text(value.path);
  else if (['page','paragraph','table_cell'].includes(value.kind)) shapes[value.kind].forEach(key => positive(value[key]));
  else {
    shapes[value.kind].forEach(key => require(typeof value[key] === 'number' && Number.isFinite(value[key]) && value[key] >= 0, 'invalid locator coordinate'));
    if (value.kind === 'time_range') require(value.end_s > value.start_s, 'invalid time range');
    else require(value.width > 0 && value.height > 0, 'invalid bbox');
  }
}
function safeUrl(value) {
  if (value === null) return;
  text(value);
  let url;
  try { url = new URL(value); } catch { throw new ContractError('invalid URL'); }
  require(['https:', 'http:'].includes(url.protocol) && !!url.hostname && !url.username && !url.password, 'URL must be credential-free HTTP(S)');
  const secret = /^(sesskey|wstoken|token|access_token|refresh_token|authorization|cookie|password|api_key|key|signature|sig|x-amz-.+|x-goog-.+)$/i;
  require(![...url.searchParams.keys()].some(key => secret.test(key)) && !url.hash, 'URL must be stripped of credentials/fragments');
}
function objectRef(value) {
  shape(value, ['site_ref','account_ref','course_id','kind','object_id']);
  ['site_ref','account_ref','kind'].forEach(key => text(value[key]));
  id(value.course_id); id(value.object_id);
}
function evidenceRef(value) {
  shape(value, ['source_ref','revision','sha256','mime','original_name','blob_ref','fetched_at','locators','kind','cmid','module_instance_id','url','parser_version']);
  objectRef(value.source_ref);
  ['revision','original_name'].forEach(key => text(value[key], true));
  ['mime','blob_ref'].forEach(key => text(value[key]));
  require(typeof value.sha256 === 'string' && /^[a-fA-F0-9]{64}$/.test(value.sha256), 'invalid sha256');
  timestamp(value.fetched_at); array(value.locators, locator); oneOf(value.kind, ['original','web_snapshot']);
  for (const key of ['cmid','module_instance_id']) if (Object.hasOwn(value,key) && value[key] !== null) positive(value[key]);
  const expected = value.source_ref.kind === 'course_module' ? 'cmid' : value.source_ref.kind === 'assignment' ? 'module_instance_id' : null;
  if (expected) {
    const other = expected === 'cmid' ? 'module_instance_id' : 'cmid';
    if (value[expected] != null) require(String(value.source_ref.object_id) === String(value[expected]), 'object_id disagrees with module namespace');
    require(value[expected] != null || value[other] == null, 'cannot substitute cmid and module_instance_id');
  }
  if (Object.hasOwn(value,'url')) safeUrl(value.url);
  if (Object.hasOwn(value,'parser_version')) text(value.parser_version, true);
}
function interval(value) { date(value.start_date); date(value.end_date); require(value.start_date <= value.end_date, 'reversed calendar interval'); }
function teachingCalendar(value) {
  shape(value, ['period','timezone','revision','weeks','explicit_breaks','evidence_refs']);
  ['period','timezone','revision'].forEach(key => text(value[key]));
  try { new Intl.DateTimeFormat('en', {timeZone:value.timezone}); } catch { throw new ContractError('unknown timezone'); }
  array(value.weeks, week => { shape(week, ['week','start_date','end_date']); positive(week.week); interval(week); });
  array(value.explicit_breaks, entry => { shape(entry,['start_date','end_date','evidence_refs']); interval(entry); array(entry.evidence_refs,evidenceRef); require(entry.evidence_refs.length > 0, 'break requires evidence'); });
  require(new Set(value.weeks.map(week => week.week)).size === value.weeks.length, 'duplicate teaching week');
  const intervals = [...value.weeks, ...value.explicit_breaks].sort((a,b) => a.start_date.localeCompare(b.start_date));
  for (let i=1; i<intervals.length; i++) require(intervals[i-1].end_date < intervals[i].start_date, 'overlapping calendar intervals');
  array(value.evidence_refs,evidenceRef);
}
function coverageEntry(value) { shape(value,['name','status']); text(value.name); oneOf(value.status,COVERAGE_STATUSES); }
const resolved = value => ['fetched','explicitly_absent'].includes(value.status);
function coverage(value) {
  shape(value,['scope','items','complete_within_scope']); text(value.scope); array(value.items,coverageEntry);
  require(typeof value.complete_within_scope === 'boolean', 'complete flag must be boolean');
  require(new Set(value.items.map(item => item.name)).size === value.items.length, 'duplicate coverage item');
  require(!value.complete_within_scope || (value.items.length > 0 && value.items.every(resolved)), 'coverage gaps prevent complete');
}
function assignmentRef(value) {
  objectRef(value); oneOf(value.kind,['assignment','course_module']);
}
function bundle(value) {
  shape(value,['assignment_ref','components','evidence_refs','attachments','rubric','related_notices','conflicts','missing_items','coverage','as_of'],['identity_note']);
  assignmentRef(value.assignment_ref);
  if (value.assignment_ref.kind === 'course_module') require(value.identity_note === 'module_instance_id_unresolved', 'module identity requires unresolved instance note');
  else require(!Object.hasOwn(value,'identity_note'), 'instance identity cannot carry unresolved module note');
  array(value.components, item => {
    shape(item,['name','status','data','evidence_refs']); text(item.name); oneOf(item.status,COVERAGE_STATUSES); array(item.evidence_refs,evidenceRef);
    require(item.status !== 'fetched' || item.evidence_refs.length > 0, 'fetched requires material evidence');
    require(item.status !== 'explicitly_absent' || (item.data === null && item.evidence_refs.length === 0), 'absent component cannot contain material');
  });
  array(value.evidence_refs,evidenceRef); array(value.attachments,evidenceRef);
  require(value.rubric === null || object(value.rubric), 'rubric must be structured object or null');
  array(value.related_notices); array(value.conflicts); array(value.missing_items); coverage(value.coverage); timestamp(value.as_of,true);
  require(new Set(value.components.map(item => item.name)).size === value.components.length, 'duplicate component');
  for (const item of value.components) require(value.coverage.items.some(entry => entry.name === item.name && entry.status === item.status), 'component coverage mismatch');
  require(!value.coverage.complete_within_scope || value.coverage.items.every(entry => value.components.some(item => item.name === entry.name)), 'complete coverage requires every source component');
  require(!value.coverage.complete_within_scope || (value.conflicts.length === 0 && value.missing_items.length === 0), 'unresolved missing/conflicting items prevent complete');
}
function capabilityRecord(value) {
  shape(value,['site_ref','account_ref','surface','transport','function_or_route','outcome','observed_at','parser_version','evidence_ref']);
  ['site_ref','account_ref','surface','transport','function_or_route'].forEach(key => text(value[key]));
  oneOf(value.outcome,CAPABILITY_OUTCOMES); timestamp(value.observed_at,true); text(value.parser_version,true);
  if (value.evidence_ref !== null) evidenceRef(value.evidence_ref);
  require(value.outcome === 'unverified' || value.observed_at !== null, 'observed outcome requires timestamp');
}
function header(value) { require(value.protocol_version === PROTOCOL_VERSION, 'unknown protocol version'); text(value.request_id); }
function embedded(value) {
  if (Array.isArray(value)) { value.forEach(embedded); return; }
  if (!object(value)) return;
  if (Object.hasOwn(value,'assignment_ref') && Object.hasOwn(value,'components')) { bundle(value); return; }
  for (const [key, child] of Object.entries(value)) {
    if (child !== null && key === 'assignment_ref') assignmentRef(child);
    else if (child !== null && ['object_ref','source_ref'].includes(key)) objectRef(child);
    else if (child !== null && key === 'bundle') bundle(child);
    else if (child !== null && key === 'calendar') teachingCalendar(child);
    else embedded(child);
  }
}
function gatewayRequest(value) {
  shape(value,['protocol_version','request_id','operation','params']); header(value); oneOf(value.operation,OPERATIONS); require(object(value.params),'params must be object'); embedded(value.params);
}
function gatewayResult(value) {
  shape(value,['protocol_version','request_id','outcome','data','coverage_gaps','evidence','error']); header(value); oneOf(value.outcome,OUTCOMES);
  array(value.coverage_gaps,item => { coverageEntry(item); require(!resolved(item), 'resolved entry is not a gap'); });
  array(value.evidence,evidenceRef); embedded(value.data);
  if (value.error !== null) { shape(value.error,['code','message'],['details']); text(value.error.code); text(value.error.message); }
  const success = ['ok','empty','partial'].includes(value.outcome);
  require(!success || value.error === null, 'success/empty cannot conceal error');
  require(success || (value.data === null && value.error !== null), 'failure must carry error and null data');
  require(!['ok','empty'].includes(value.outcome) || value.coverage_gaps.length === 0, 'ok/empty cannot carry coverage gaps');
  require(value.outcome !== 'partial' || value.coverage_gaps.length > 0, 'partial requires coverage gap');
  require(value.outcome !== 'empty' || value.data === null || (Array.isArray(value.data) && value.data.length === 0) || (object(value.data) && Object.keys(value.data).length === 0), 'empty cannot carry content');
  function checkComplete(data) {
    if (Array.isArray(data)) { data.forEach(checkComplete); return; }
    if (!object(data)) return;
    if (Object.hasOwn(data,'assignment_ref') && Object.hasOwn(data,'components')) require(value.outcome !== 'ok' || data.coverage.complete_within_scope, 'incomplete bundle cannot be ok');
    Object.values(data).forEach(checkComplete);
  }
  checkComplete(value.data);
}
const validators = {ObjectRef:objectRef,EvidenceRef:evidenceRef,TeachingCalendar:teachingCalendar,Bundle:bundle,CapabilityRecord:capabilityRecord,GatewayRequest:gatewayRequest,GatewayResult:gatewayResult};
export function validateContract(type, payload) {
  require(Object.hasOwn(validators,type), 'unknown contract type'); json(payload); validators[type](payload); return structuredClone(payload);
}
export const ObjectRef = payload => validateContract('ObjectRef',payload);
export const EvidenceRef = payload => validateContract('EvidenceRef',payload);
export const TeachingCalendar = payload => validateContract('TeachingCalendar',payload);
export const Bundle = payload => validateContract('Bundle',payload);
export const CapabilityRecord = payload => validateContract('CapabilityRecord',payload);
export const GatewayRequest = payload => validateContract('GatewayRequest',payload);
export const GatewayResult = payload => validateContract('GatewayResult',payload);
