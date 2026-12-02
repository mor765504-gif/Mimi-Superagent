// VNext16 W10 · Native Tool Template Data Mappers (SEAM-V16 S3/S4)
// Pure, deterministic, zero-I/O mappers for real wired AssistHub tool results.
// Preserves raw units, ISO timestamps, Decimal strings, and explicit UNKNOWN / unavailable states.

export const LIFE_TOOL_TEMPLATE_ID = 'life_apple_cloud';
const WEATHER_TOOLS = new Set(['weather', 'get_weather', 'forecast_weather', 'weatherkit']);
const LIFE_TOOLS = new Set(['mimi_life', 'mimi_life_search', 'mimi_life_compare', 'search_life_offers', 'compare_life_offers', 'ride_options', 'fare_compare']);
const MAP_PROVIDERS = new Set(['apple_maps', 'tencent_maps', 'google_maps', 'amap', 'amap_maps', 'gaode_maps']);
const LIFE_TOOL_TAGS = new Set(['ProductCarousel', 'ProductCompare', 'RideOptions', 'FareCompare', 'Weather', 'HourlyForecast', 'DailyForecast']);

export const TEMPLATE_IDS = Object.freeze([
  'schedule_itinerary',
  'task_board',
  'inbox_digest',
  'finance_metrics',
  'compute_table',
  'github_check_summary',
  'map_route',
]);

export const TEMPLATE_METADATA = Object.freeze({
  schedule_itinerary: Object.freeze({
    id: 'schedule_itinerary',
    family: 'workspace_records',
    label_zh: '日程与排期',
    label_en: 'Schedule & Itinerary',
    tools: Object.freeze([
      'get_schedule',
      'record_event',
      'confirm_event',
      'cancel_event',
      'plan_schedule',
      'move_day_plan',
      'mimi_calendar_features',
      'ui26.calendar_projection',
      'calendar_projection',
      'get_attendance',
      'teaching_calendar',
    ]),
  }),
  task_board: Object.freeze({
    id: 'task_board',
    family: 'workspace_records',
    label_zh: '待办与跟进',
    label_en: 'Tasks & Waiting',
    tools: Object.freeze([
      'get_tasks',
      'record_task',
      'complete_task',
      'reopen_task',
      'snooze',
      'reschedule_task',
      'update_task',
      'get_task_tracking',
      'mimi_tasks',
      'get_waiting',
      'record_waiting',
      'update_waiting',
      'manage_event_tracking',
    ]),
  }),
  inbox_digest: Object.freeze({
    id: 'inbox_digest',
    family: 'workspace_records',
    label_zh: '收件箱与邮件摘要',
    label_en: 'Inbox & Mail Digest',
    tools: Object.freeze([
      'mimi_inbox_features',
      'notifications',
      'local_inbox',
      'get_inbox',
      'get_email_thread',
      'get_brief',
    ]),
  }),
  finance_metrics: Object.freeze({
    id: 'finance_metrics',
    family: 'compute_and_verification',
    label_zh: '财务指标与溯源计算',
    label_en: 'Financial Facts & Lineage',
    tools: Object.freeze([
      'enterprise_finance',
      'mimi_enterprise_finance',
      'calculate_with_lineage',
      'finance_calculate',
      'finance_answer',
      'finance_revision',
      'finance_materials',
      'finance_import',
    ]),
  }),
  compute_table: Object.freeze({
    id: 'compute_table',
    family: 'compute_and_verification',
    label_zh: '计量统计与数据表',
    label_en: 'Metrics & Data Table',
    tools: Object.freeze([
      'get_ai_cost',
      'get_system_overview',
      'get_source_health',
      'get_subscriptions',
      'compute_table',
      'metrics_table',
    ]),
  }),
  github_check_summary: Object.freeze({
    id: 'github_check_summary',
    family: 'compute_and_verification',
    label_zh: 'GitHub 检查与项目摘要',
    label_en: 'GitHub Check & Repo Summary',
    tools: Object.freeze([
      'github',
      'github_check',
      'github_checks',
      'github_pr',
      'github_repo',
      'search_repositories',
      'read_repository',
      'read_file',
    ]),
  }),
  map_route: Object.freeze({
    id: 'map_route',
    family: 'workspace_records',
    label_zh: '地图与路线',
    label_en: 'Maps & Route',
    tools: Object.freeze([
      'map_route',
      'apple_maps',
      'amap',
      'tencent_maps',
      'google_maps',
    ]),
  }),
});

const TEMPLATE_ALIASES = Object.freeze({
  schedule_itinerary: 'schedule_itinerary',
  schedule: 'schedule_itinerary',
  calendar: 'schedule_itinerary',
  itinerary: 'schedule_itinerary',
  get_schedule: 'schedule_itinerary',
  calendar_projection: 'schedule_itinerary',
  mimi_calendar_features: 'schedule_itinerary',
  attendance: 'schedule_itinerary',
  get_attendance: 'schedule_itinerary',

  task_board: 'task_board',
  tasks: 'task_board',
  task: 'task_board',
  get_tasks: 'task_board',
  mimi_tasks: 'task_board',
  get_task_tracking: 'task_board',
  waiting: 'task_board',
  get_waiting: 'task_board',

  inbox_digest: 'inbox_digest',
  inbox: 'inbox_digest',
  mail: 'inbox_digest',
  email: 'inbox_digest',
  email_thread: 'inbox_digest',
  get_inbox: 'inbox_digest',
  get_email_thread: 'inbox_digest',
  mimi_inbox_features: 'inbox_digest',
  notifications: 'inbox_digest',

  finance_metrics: 'finance_metrics',
  finance: 'finance_metrics',
  enterprise_finance: 'finance_metrics',
  mimi_enterprise_finance: 'finance_metrics',
  calculate_with_lineage: 'finance_metrics',

  compute_table: 'compute_table',
  metrics: 'compute_table',
  table: 'compute_table',
  metrics_table: 'compute_table',
  ai_cost: 'compute_table',
  get_ai_cost: 'compute_table',
  system_overview: 'compute_table',
  get_system_overview: 'compute_table',
  source_health: 'compute_table',
  get_source_health: 'compute_table',
  subscriptions: 'compute_table',
  get_subscriptions: 'compute_table',

  github_check_summary: 'github_check_summary',
  github: 'github_check_summary',
  github_check: 'github_check_summary',
  github_checks: 'github_check_summary',
  github_pr: 'github_check_summary',
  github_repo: 'github_check_summary',
  search_repositories: 'github_check_summary',
  read_repository: 'github_check_summary',
  read_file: 'github_check_summary',

  map_route: 'map_route',
  tencent_maps: 'map_route',
  google_maps: 'map_route',
  apple_maps: 'map_route',
  amap: 'map_route',
});

// Explicitly unwired external providers: NEVER claim support or fabricate values.
const UNWIRED_PROVIDER_TOOLS = new Set([
  'openweather',
  'map',
  'maps',
  'baidu_map',
  'map_directions',
  'maps_search',
  'flight_status',
  'stock_live_quote',
]);

const TOOL_TO_TEMPLATE = (() => {
  const map = new Map();
  for (const [id, meta] of Object.entries(TEMPLATE_METADATA)) {
    for (const tool of meta.tools) {
      map.set(tool, id);
    }
  }
  return map;
})();

export function supportedTemplates() {
  return TEMPLATE_IDS;
}

export function supportedTools() {
  return Object.freeze([...TOOL_TO_TEMPLATE.keys(), ...WEATHER_TOOLS, ...LIFE_TOOLS]);
}

export function resolveTemplateId(rawTemplate) {
  if (typeof rawTemplate !== 'string') return null;
  const key = rawTemplate.trim().toLowerCase();
  if (!key || UNWIRED_PROVIDER_TOOLS.has(key)) return null;
  return Object.prototype.hasOwnProperty.call(TEMPLATE_ALIASES, key)
    ? TEMPLATE_ALIASES[key]
    : null;
}

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

/**
 * Preserve raw scalar or return explicit 'UNKNOWN' when missing/null/undefined.
 * Never coerces null/undefined to 0 or empty string when a value is expected.
 */
export function rawOrUnknown(value) {
  if (value === null || value === undefined || value === '') return 'UNKNOWN';
  if (typeof value === 'number') return Number.isFinite(value) ? String(value) : 'UNKNOWN';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  return String(value);
}

export function rawOptionalString(value) {
  if (value === null || value === undefined) return null;
  const str = String(value);
  return str === '' ? null : str;
}

function normalizeStringArray(arr) {
  if (!Array.isArray(arr)) return [];
  return arr
    .filter(item => item !== null && item !== undefined && String(item) !== '')
    .map(item => String(item));
}

function unwrapMcpJsonContent(input) {
  if (!isPlainObject(input)) return input;
  if (isPlainObject(input.result) && Array.isArray(input.result.content)) {
    const firstText = input.result.content.find(c => isPlainObject(c) && typeof c.text === 'string');
    if (firstText) {
      try {
        return JSON.parse(firstText.text);
      } catch {
        return input;
      }
    }
  }
  if (Array.isArray(input.content)) {
    const firstText = input.content.find(c => isPlainObject(c) && typeof c.text === 'string');
    if (firstText) {
      try {
        return JSON.parse(firstText.text);
      } catch {
        return input;
      }
    }
  }
  return input;
}

/**
 * Normalize Core NAMED_TOOLS envelope, C-F 1.0 envelope, or direct adapter response
 * without mutating or truncating any inner fields.
 */
export function normalizeEnvelope(toolName, rawInput) {
  let obj = rawInput;
  if (typeof rawInput === 'string') {
    const trimmed = rawInput.trim();
    if (!trimmed) return null;
    try {
      obj = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }
  obj = unwrapMcpJsonContent(obj);
  if (!isPlainObject(obj)) return null;

  const inferredTool = typeof toolName === 'string' && toolName.trim()
    ? toolName.trim()
    : (typeof obj.tool === 'string' ? obj.tool.trim() : '');

  // Enterprise Finance C-F envelope: { version: 'c-f/1.0', outcome, reason, payload }
  if (obj.version === 'c-f/1.0' || ('outcome' in obj && 'payload' in obj)) {
    const outcome = rawOptionalString(obj.outcome) || 'unknown';
    const statusMap = {
      success: 'ok',
      processing: 'running',
      denial: 'denied',
      failure: 'failed',
      conflict: 'conflict',
      unknown: 'unknown',
    };
    return {
      tool: inferredTool || 'enterprise_finance',
      status: statusMap[outcome] || outcome,
      raw_status: outcome,
      as_of: rawOptionalString(obj.as_of),
      freshness_s: typeof obj.freshness_s === 'number' ? obj.freshness_s : null,
      pending_count: typeof obj.pending_count === 'number' ? obj.pending_count : null,
      error: rawOptionalString(obj.reason || obj.error),
      coverage_gaps: normalizeStringArray(obj.coverage_gaps),
      version: rawOptionalString(obj.version),
      data: obj.payload !== undefined ? obj.payload : obj,
      envelope: obj,
    };
  }

  // Core NAMED_TOOLS envelope: { tool, status, as_of, data, coverage_gaps, error, freshness_s, pending_count }
  const hasCoreData = 'data' in obj && (isPlainObject(obj.data) || Array.isArray(obj.data) || obj.data === null);
  const rawStatus = rawOptionalString(obj.status);
  return {
    tool: inferredTool,
    status: rawStatus || 'ok',
    raw_status: rawStatus || null,
    as_of: rawOptionalString(obj.as_of || obj.evaluated_at || obj.observed_at),
    freshness_s: typeof obj.freshness_s === 'number' ? obj.freshness_s : null,
    pending_count: typeof obj.pending_count === 'number' ? obj.pending_count : null,
    error: rawOptionalString(obj.error),
    coverage_gaps: normalizeStringArray(obj.coverage_gaps || obj.gaps),
    version: rawOptionalString(obj.version || obj.revision),
    data: hasCoreData ? obj.data : obj,
    envelope: obj,
  };
}

/* ==========================================================================
 * 1. Schedule / Calendar / Itinerary (`schedule_itinerary`)
 * ========================================================================== */

export function mapScheduleResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'get_schedule', rawResult);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const gaps = [...env.coverage_gaps];

  // Command receipt variant: record_event / confirm_event / cancel_event
  const isEventReceipt = 'applied' in d && ('event' in d || toolName === 'record_event' || toolName === 'confirm_event' || toolName === 'cancel_event');
  // Planner patch receipt: plan_schedule
  const isPlanReceipt = ('noop' in d && ('inserts' in d || 'horizon_days' in d)) || toolName === 'plan_schedule';
  // Google Calendar projection state: ui26.calendar_projection / mimi_calendar_features
  const isGcalProjection = ('drift' in d || 'recovery' in d || ('binding' in d && 'events' in d)) && !('commitments' in d);
  // Attendance / TeachingCalendar variant
  const isAttendance = Array.isArray(d.courses) || ('calendar_revision' in d && 'week' in d);

  const commitments = [];
  const dayPlans = [];
  const unfinishedYesterday = [];
  const unplaced = [];
  const conflicts = [];
  const notices = [];
  const stats = [];
  const actions = [];

  let status = env.status;
  let title = '日程与时间安排';
  let windowFrom = rawOptionalString(d.from);
  let windowTo = rawOptionalString(d.to || d.horizon_end);

  if (isEventReceipt) {
    title = '日程变更回执';
    const applied = d.applied === true;
    const reason = rawOptionalString(d.reason);
    status = applied ? 'ok' : 'not_applied';
    stats.push({
      label: '写入状态',
      value: applied ? 'applied=true' : 'applied=false',
      sub: reason || null,
      tone: applied ? 'ok' : 'warn',
    });
    if (isPlainObject(d.event)) {
      const ev = d.event;
      commitments.push({
        event_id: rawOptionalString(ev.event_id) || 'UNKNOWN',
        title: rawOrUnknown(ev.title),
        starts_at: rawOrUnknown(ev.starts_at),
        ends_at: rawOrUnknown(ev.ends_at),
        kind: rawOrUnknown(ev.kind),
        status: rawOrUnknown(ev.status),
        source: rawOptionalString(ev.source),
        notes: rawOptionalString(ev.notes),
        version: ev.version !== undefined && ev.version !== null ? `v${ev.version}` : 'UNKNOWN',
      });
    }
    if (Array.isArray(d.conflicts)) {
      for (const c of d.conflicts) {
        if (isPlainObject(c)) {
          conflicts.push({
            id: rawOrUnknown(c.event_id),
            title: rawOrUnknown(c.title),
            reason: 'overlap_with_confirmed_commitment',
          });
        }
      }
    }
    if (conflicts.length > 0) {
      actions.push({
        id: 'resolve_conflict',
        kind: 'turn',
        label: '处理时间冲突',
        turn: `请帮我核对日程冲突（${conflicts.map(c => `${c.title} [${c.id}]`).join('、')}），给出调整建议并在执行修改前向我确认。`,
        confirm_required: true,
      });
    }
  } else if (isPlanReceipt) {
    title = '排期规划结果';
    const inserts = Array.isArray(d.inserts) ? d.inserts : [];
    const updates = Array.isArray(d.updates) ? d.updates : [];
    const retirements = Array.isArray(d.retirements) ? d.retirements : [];
    stats.push(
      { label: '规划窗口', value: d.horizon_days != null ? `${d.horizon_days} days` : 'UNKNOWN', tone: 'plain' },
      { label: '变更状态', value: d.noop === true ? 'noop' : `+$${inserts.length}/~$${updates.length}/-$${retirements.length}`.replace(/\$/g, ''), tone: d.noop ? 'plain' : 'ok' },
    );
    for (const item of [...inserts, ...updates]) {
      if (isPlainObject(item)) {
        dayPlans.push({
          date: rawOrUnknown(item.plan_date),
          plan_id: rawOptionalString(item.plan_id),
          task_id: rawOrUnknown(item.task_id),
          title: rawOrUnknown(item.title || item.task_id),
          minutes: item.minutes != null ? `${item.minutes} min` : 'UNKNOWN',
          raw_minutes: item.minutes ?? null,
          status: rawOrUnknown(item.status || 'planned'),
          manual: Boolean(item.manual),
        });
      }
    }
  } else if (isGcalProjection) {
    title = '日历投影同步状态';
    const eventsMap = isPlainObject(d.events) ? d.events : {};
    const driftMap = isPlainObject(d.drift) ? d.drift : {};
    const unknownMap = isPlainObject(d.unknown) ? d.unknown : {};
    const pendingMap = isPlainObject(d.pending) ? d.pending : {};
    const recovery = isPlainObject(d.recovery) ? d.recovery : null;
    const quarantined = recovery && Array.isArray(recovery.quarantined) ? recovery.quarantined : [];

    const unknownCount = Object.keys(unknownMap).length + quarantined.length;
    const driftCount = Object.keys(driftMap).length;
    const pendingCount = Object.keys(pendingMap).length;
    if (recovery?.status === 'unverified' || unknownCount > 0) {
      status = 'unknown';
    }

    stats.push(
      { label: '已投影事件', value: String(Object.keys(eventsMap).length), tone: 'ok' },
      { label: '外部手改偏离 (drift)', value: String(driftCount), tone: driftCount > 0 ? 'warn' : 'plain' },
      { label: '状态未知 / 待核验', value: String(unknownCount), sub: recovery?.status ? `recovery=${recovery.status}` : null, tone: unknownCount > 0 || recovery?.status === 'unverified' ? 'warn' : 'plain' },
    );
    if (pendingCount > 0) {
      stats.push({ label: '待同步 (pending)', value: String(pendingCount), tone: 'warn' });
    }

    for (const [key, ev] of Object.entries(eventsMap)) {
      if (!isPlainObject(ev)) continue;
      const startVal = isPlainObject(ev.start) ? (ev.start.dateTime || ev.start.date) : ev.start;
      const endVal = isPlainObject(ev.end) ? (ev.end.dateTime || ev.end.date) : ev.end;
      commitments.push({
        event_id: key,
        title: rawOrUnknown(ev.summary || ev.title || key),
        starts_at: rawOrUnknown(startVal),
        ends_at: rawOrUnknown(endVal),
        kind: driftMap[key] ? 'DRIFT' : (unknownMap[key] ? 'UNKNOWN' : 'PROJECTED'),
        status: rawOrUnknown(ev.status || 'confirmed'),
        source: 'gcal_projection',
        notes: null,
        version: rawOptionalString(ev.etag) || null,
      });
    }
    for (const key of Object.keys(driftMap)) {
      notices.push(`日历项 ${key} 在外部被手动修改（drift），秘书保持不覆盖`);
    }
    for (const key of Object.keys(unknownMap)) {
      gaps.push(`projection_unknown:${key}`);
    }
    for (const key of quarantined) {
      gaps.push(`quarantined:${String(key)}`);
    }
  } else if (isAttendance) {
    title = '课程与校历周次';
    const weekVal = d.week !== null && d.week !== undefined ? `Week ${d.week}` : 'UNKNOWN';
    if (d.week === null || d.reason === 'unknown') status = 'unknown';
    stats.push({
      label: '教学周',
      value: weekVal,
      sub: rawOptionalString(d.reason || d.calendar_revision),
      tone: weekVal === 'UNKNOWN' ? 'warn' : 'plain',
    });
    if (Array.isArray(d.courses)) {
      for (const c of d.courses) {
        if (!isPlainObject(c)) continue;
        commitments.push({
          event_id: rawOptionalString(c.course_code) || 'COURSE',
          title: [c.course_code, c.title].filter(Boolean).join(' · ') || 'UNKNOWN',
          starts_at: rawOrUnknown(c.starts_at || c.class_date),
          ends_at: rawOptionalString(c.ends_at) || '—',
          kind: c.is_today ? 'TODAY_CLASS' : 'COURSE',
          status: rawOrUnknown(c.attendance_status || c.status || 'scheduled'),
          source: rawOptionalString(c.location),
          notes: rawOptionalString(c.notes),
          version: null,
        });
      }
    }
  } else {
    // Standard get_schedule / brief.schedule_section
    const rawCommitments = Array.isArray(d.commitments)
      ? d.commitments
      : (Array.isArray(d.today_commitments) ? d.today_commitments : []);

    for (const item of rawCommitments) {
      if (!isPlainObject(item)) continue;
      commitments.push({
        event_id: rawOptionalString(item.event_id) || 'UNKNOWN',
        title: rawOrUnknown(item.title),
        starts_at: rawOrUnknown(item.starts_at),
        ends_at: rawOrUnknown(item.ends_at),
        kind: rawOrUnknown(item.kind),
        status: rawOrUnknown(item.status || 'confirmed'),
        source: rawOptionalString(item.source),
        notes: rawOptionalString(item.notes),
        version: item.version != null ? `v${item.version}` : null,
      });
    }

    if (isPlainObject(d.day_plans)) {
      for (const [day, plans] of Object.entries(d.day_plans)) {
        if (!Array.isArray(plans)) continue;
        for (const p of plans) {
          if (!isPlainObject(p)) continue;
          dayPlans.push({
            date: day,
            plan_id: rawOptionalString(p.plan_id),
            task_id: rawOrUnknown(p.task_id),
            title: rawOrUnknown(p.title),
            minutes: p.minutes != null ? `${p.minutes} min` : 'UNKNOWN',
            raw_minutes: p.minutes ?? null,
            status: rawOrUnknown(p.status),
            manual: Boolean(p.manual),
          });
        }
      }
    } else if (Array.isArray(d.today_work)) {
      for (const p of d.today_work) {
        if (!isPlainObject(p)) continue;
        dayPlans.push({
          date: rawOrUnknown(p.plan_date || 'today'),
          plan_id: rawOptionalString(p.plan_id),
          task_id: rawOrUnknown(p.task_id),
          title: rawOrUnknown(p.title),
          minutes: p.minutes != null ? `${p.minutes} min` : 'UNKNOWN',
          raw_minutes: p.minutes ?? null,
          status: rawOrUnknown(p.status),
          manual: Boolean(p.manual),
        });
      }
    }

    stats.push(
      { label: '固定/半固定日程', value: String(commitments.length), tone: 'plain' },
      { label: '日计划块', value: String(dayPlans.length), tone: 'plain' },
    );
  }

  if (Array.isArray(d.unfinished_yesterday)) {
    for (const u of d.unfinished_yesterday) {
      if (!isPlainObject(u)) continue;
      unfinishedYesterday.push({
        date: rawOrUnknown(u.plan_date),
        task_id: rawOrUnknown(u.task_id),
        title: rawOrUnknown(u.title || u.task_id),
        minutes: u.minutes != null ? `${u.minutes} min` : 'UNKNOWN',
      });
    }
  }

  if (Array.isArray(d.unplaced)) {
    for (const u of d.unplaced) {
      if (isPlainObject(u)) {
        unplaced.push({
          task_id: rawOrUnknown(u.task_id || u.id),
          title: rawOrUnknown(u.title || u.task_id || u.id),
          remaining_minutes: u.remaining_minutes != null ? `${u.remaining_minutes} min` : (u.minutes != null ? `${u.minutes} min` : null),
          reason: rawOptionalString(u.reason),
          due_at: rawOptionalString(u.due_at),
        });
      } else if (u != null) {
        unplaced.push({ task_id: String(u), title: String(u), remaining_minutes: null, reason: null, due_at: null });
      }
    }
  }

  if (Array.isArray(d.lock_conflicts)) {
    for (const c of d.lock_conflicts) {
      if (!isPlainObject(c)) continue;
      conflicts.push({
        id: rawOrUnknown(c.plan_id || c.task_id),
        title: `${rawOrUnknown(c.task_id)} @ ${rawOrUnknown(c.plan_date)}`,
        reason: rawOrUnknown(c.reason),
      });
    }
  }

  if (Array.isArray(d.changed_locked_days) && d.changed_locked_days.length > 0) {
    notices.push(`受新日程影响已重排锁定日：${d.changed_locked_days.join(', ')}`);
  }

  if (unplaced.length > 0) {
    stats.push({ label: '未能排入 (unplaced)', value: String(unplaced.length), tone: 'warn' });
    actions.push({
      id: 'replan_unplaced',
      kind: 'turn',
      label: '规划未排入事项',
      turn: `当前有 ${unplaced.length} 项任务未能排入日程（${unplaced.map(u => u.title).join('、')}），请帮我给出重排方案并待我确认后执行。`,
      confirm_required: true,
      primary: true,
    });
  }

  if (unfinishedYesterday.length > 0) {
    stats.push({ label: '昨日未完', value: String(unfinishedYesterday.length), tone: 'warn' });
    actions.push({
      id: 'move_unfinished',
      kind: 'turn',
      label: '顺延昨日未完任务',
      turn: `请帮我把昨日未完成的计划（${unfinishedYesterday.map(u => u.title).join('、')}）安排到合适日期，执行前请先向我确认。`,
      confirm_required: true,
    });
  }

  const lastPlanRun = isPlainObject(d.last_plan_run)
    ? {
        plan_run_id: rawOrUnknown(d.last_plan_run.plan_run_id),
        started_at: rawOrUnknown(d.last_plan_run.started_at),
      }
    : null;

  return {
    template: 'schedule_itinerary',
    title,
    status,
    tool: env.tool || 'get_schedule',
    as_of: env.as_of,
    error: env.error,
    data: {
      __normalized: 'schedule_itinerary',
      window_from: windowFrom,
      window_to: windowTo,
      as_of: env.as_of,
      freshness_s: env.freshness_s,
      error: env.error,
      stats,
      commitments,
      day_plans: dayPlans,
      unfinished_yesterday: unfinishedYesterday,
      unplaced,
      conflicts,
      notices,
      last_plan_run: lastPlanRun,
      coverage_gaps: gaps,
    },
    actions,
  };
}

/* ==========================================================================
 * 2. Tasks & Waiting (`task_board`)
 * ========================================================================== */

function normalizeTaskRow(row, bucket) {
  const record = isPlainObject(row.record) ? row.record : row;
  const dueAt = rawOptionalString(row.due_at ?? record.due_at ?? row.expect_by ?? row.renewal_at);
  const dueKind = rawOptionalString(row.due_kind ?? record.due_kind ?? row.expect_kind);
  const estMin = record.estimate_minutes;
  const snoozedUntil = rawOptionalString(row.snoozed_until ?? record.snoozed_until);
  const version = row.version ?? record.version;
  const domain = rawOptionalString(row.domain) || (row.waiting_id ? 'waiting' : 'task');
  const id = rawOrUnknown(row.task_id ?? row.waiting_id ?? row.original_id ?? row.id);
  const statusVal = row.done === true
    ? 'done'
    : rawOrUnknown(record.status ?? (snoozedUntil ? 'snoozed' : 'open'));

  return {
    id,
    domain,
    bucket,
    title: rawOrUnknown(row.title ?? row.subject ?? record.title ?? record.subject),
    status: statusVal,
    due_at: dueAt,
    due_kind: dueKind,
    snoozed_until: snoozedUntil,
    estimate_minutes: estMin !== null && estMin !== undefined ? `${estMin} min` : null,
    raw_estimate_minutes: estMin ?? null,
    kind: rawOptionalString(record.kind),
    earliest_start: rawOptionalString(record.earliest_start),
    counterparty: rawOptionalString(row.counterparty ?? record.counterparty),
    channel: rawOptionalString(row.channel ?? record.channel),
    notes: rawOptionalString(record.notes ?? record.note),
    origin: rawOptionalString(record.origin),
    version: version !== null && version !== undefined ? `v${version}` : null,
    raw_version: version ?? null,
    updated_at: rawOptionalString(row.updated_at ?? record.updated_at ?? record.last_event_at),
  };
}

export function mapTasksResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'get_tasks', rawResult);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const gaps = [...env.coverage_gaps];

  const isCommandReceipt = 'applied' in d && ('task' in d || 'waiting' in d || 'reason' in d);
  const groups = [];
  const stats = [];
  const actions = [];
  let status = env.status;
  let title = '待办与跟进清单';
  let receiptInfo = null;

  if (isCommandReceipt) {
    title = '任务操作回执';
    const applied = d.applied === true;
    const reason = rawOptionalString(d.reason);
    status = applied ? 'ok' : 'not_applied';
    receiptInfo = {
      applied,
      reason,
      restored_plan_ids: Array.isArray(d.restored_plan_ids) ? d.restored_plan_ids.map(String) : [],
    };
    stats.push({
      label: '执行回执',
      value: applied ? 'applied=true' : 'applied=false',
      sub: reason || null,
      tone: applied ? 'ok' : 'warn',
    });
    if (isPlainObject(d.task)) {
      const taskItem = normalizeTaskRow(d.task, applied ? 'updated' : 'current');
      groups.push({
        key: 'receipt_task',
        label_zh: applied ? '已更新记录' : '当前数据库记录（未变更）',
        label_en: applied ? 'Updated Record' : 'Current Unchanged Record',
        tone: applied ? 'ok' : 'warn',
        items: [taskItem],
      });
      if (taskItem.status === 'open' && taskItem.id !== 'UNKNOWN') {
        actions.push({
          id: `complete_${taskItem.id}`,
          kind: 'turn',
          label: '标记已完成',
          turn: `请将任务「${taskItem.title}」（task_id=${taskItem.id}${taskItem.raw_version != null ? `, expected_version=${taskItem.raw_version}` : ''}）标记为完成，执行前请先与我确认。`,
          confirm_required: true,
        });
      }
    }
  } else if (Array.isArray(d.items) && ('waiting_groups' in d || toolName === 'mimi_tasks' || toolName === 'get_task_tracking')) {
    title = '工作区任务与跟踪项';
    const openItems = [];
    const doneItems = [];
    for (const item of d.items) {
      if (!isPlainObject(item)) continue;
      const mapped = normalizeTaskRow(item, item.done ? 'done' : 'open');
      if (item.done) doneItems.push(mapped);
      else openItems.push(mapped);
    }
    stats.push(
      { label: '进行中', value: String(openItems.length), tone: openItems.length > 0 ? 'warn' : 'plain' },
      { label: '已完成/归档', value: String(doneItems.length), tone: 'ok' },
    );
    if (openItems.length > 0) {
      groups.push({ key: 'open', label_zh: '待处理事项', label_en: 'Open Items', tone: 'plain', items: openItems });
    }
    if (doneItems.length > 0) {
      groups.push({ key: 'done', label_zh: '已完成事项', label_en: 'Completed Items', tone: 'ok', items: doneItems });
    }
  } else {
    // Grouped get_tasks or get_waiting
    const bucketDefs = [
      ['overdue', '已逾期 (overdue)', 'Overdue', 'bad'],
      ['today', '今日到期 (today)', 'Due Today', 'warn'],
      ['needs_more', '需补充跟进 (needs_more)', 'Needs Follow-up', 'warn'],
      ['received', '已收到回复待确认 (received)', 'Reply Received', 'ok'],
      ['quiet', '静默待催办 (quiet)', 'Quiet', 'warn'],
      ['upcoming', '后续安排 (upcoming)', 'Upcoming', 'plain'],
      ['waiting', '等待对方 (waiting)', 'Waiting', 'plain'],
      ['undated', '未设期限 (undated)', 'Undated', 'plain'],
      ['snoozed', '已暂缓 (snoozed)', 'Snoozed', 'plain'],
    ];

    if ('waiting' in d || 'quiet' in d || toolName === 'get_waiting') {
      title = '等待他人回复与跟进';
    }

    for (const [key, zh, en, tone] of bucketDefs) {
      if (!Array.isArray(d[key]) || d[key].length === 0) continue;
      const items = d[key].filter(isPlainObject).map(row => normalizeTaskRow(row, key));
      groups.push({ key, label_zh: zh, label_en: en, tone, items });
      stats.push({
        label: key,
        value: String(items.length),
        tone: tone === 'bad' ? 'warn' : tone,
      });
    }

    // Count-only summary fields from brief.tasks_section / waiting_section
    for (const countField of ['upcoming_count', 'undated_count', 'snoozed_count', 'waiting_count', 'needs_more_count']) {
      if (typeof d[countField] === 'number') {
        stats.push({ label: countField, value: String(d[countField]), tone: 'plain' });
      }
    }

    const overdueGroup = groups.find(g => g.key === 'overdue');
    if (overdueGroup && overdueGroup.items.length > 0) {
      actions.push({
        id: 'review_overdue',
        kind: 'turn',
        label: '整理逾期事项',
        turn: `当前有 ${overdueGroup.items.length} 项逾期事项（${overdueGroup.items.map(i => i.title).join('、')}），请帮我逐项建议延期或完成处理，并在写入前向我确认。`,
        confirm_required: true,
        primary: true,
      });
    }
  }

  return {
    template: 'task_board',
    title,
    status,
    tool: env.tool || 'get_tasks',
    as_of: env.as_of,
    error: env.error,
    data: {
      __normalized: 'task_board',
      as_of: env.as_of,
      freshness_s: env.freshness_s,
      pending_count: env.pending_count,
      error: env.error,
      receipt: receiptInfo,
      stats,
      groups,
      coverage_gaps: gaps,
    },
    actions,
  };
}

/* ==========================================================================
 * 3. Inbox / Mail / Email Thread / Drive (`inbox_digest`)
 * ========================================================================== */

export function mapInboxResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'get_inbox', rawResult);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const gaps = [...env.coverage_gaps];

  const workspaceItems = [];
  const unreadMail = [];
  const noReplyThreads = [];
  const mailNotices = [];
  const mailConfirms = [];
  const emailThreads = [];
  const driveFiles = [];
  const stats = [];
  const actions = [];

  let status = env.status;
  let title = '收件箱与消息摘要';
  let unavailableCount = typeof d.unavailable_count === 'number' ? d.unavailable_count : null;
  let remoteError = rawOptionalString(d.remote_error || env.envelope?.remote_error);

  // Variant A: LocalInbox / C1LocalInbox list or submit/mark_read receipt
  const rawInboxItems = Array.isArray(d.items) && !('mail' in d)
    ? d.items
    : (isPlainObject(d.item) && d.item.notification_id ? [d.item] : null);

  if (rawInboxItems) {
    title = '工作区收件箱通知';
    for (const item of rawInboxItems) {
      if (!isPlainObject(item)) continue;
      const refObj = isPlainObject(item.reference) ? item.reference : {};
      const refLabel = refObj.content_id
        || (refObj.session_id && refObj.message_id ? `${refObj.session_id}#${refObj.message_id}` : null);
      workspaceItems.push({
        notification_id: rawOrUnknown(item.notification_id),
        channel_id: rawOrUnknown(item.channel_id),
        title: rawOrUnknown(item.title),
        content: rawOrUnknown(item.content),
        created_at: rawOrUnknown(item.created_at),
        read_at: rawOptionalString(item.read_at),
        status: rawOrUnknown(item.status),
        delivered: item.delivered === true,
        local_receipt: rawOptionalString(item.local_receipt),
        remote_receipt_id: rawOptionalString(item.remote_receipt_id),
        os_displayed: item.os_displayed === null || item.os_displayed === undefined ? 'UNKNOWN' : String(item.os_displayed),
        reference_label: refLabel,
      });
    }
    stats.push({ label: '可见通知', value: String(workspaceItems.length), tone: 'plain' });
    if (unavailableCount !== null) {
      stats.push({
        label: '不可访问/越权过滤 (unavailable_count)',
        value: String(unavailableCount),
        tone: unavailableCount > 0 ? 'warn' : 'plain',
      });
      if (unavailableCount > 0) {
        gaps.push(`unavailable_notifications:${unavailableCount}`);
      }
    }
    if (remoteError) {
      status = status === 'ok' ? 'partial' : status;
      gaps.push(`remote_error:${remoteError}`);
    }
    if (typeof d.replayed === 'boolean') {
      stats.push({ label: '幂等重放 (replayed)', value: String(d.replayed), tone: 'plain' });
    }
  }

  // Variant B: get_email_thread (`threads: [...]`)
  if (Array.isArray(d.threads)) {
    title = d.query ? `邮件会话检索：${d.query}` : '邮件会话详情';
    for (const th of d.threads) {
      if (!isPlainObject(th)) continue;
      const msgs = Array.isArray(th.messages) ? th.messages.filter(isPlainObject).map(m => ({
        message_id: rawOrUnknown(m.message_id),
        from: rawOrUnknown(m.from),
        to: rawOrUnknown(m.to),
        cc: rawOptionalString(m.cc),
        subject: rawOrUnknown(m.subject),
        sent_at: rawOrUnknown(m.sent_at),
        received_at: rawOptionalString(m.received_at),
        body_text: m.body_text !== null && m.body_text !== undefined ? String(m.body_text) : 'UNKNOWN',
        body_truncated: Boolean(m.body_truncated),
        attachments: normalizeStringArray(m.attachments),
      })) : [];
      emailThreads.push({
        thread_id: rawOrUnknown(th.thread_id),
        subject: rawOrUnknown(th.subject),
        message_count: typeof th.message_count === 'number' ? th.message_count : msgs.length,
        messages: msgs,
      });
    }
    stats.push({ label: '邮件会话数', value: String(emailThreads.length), tone: 'plain' });
  }

  // Variant C: get_inbox / get_brief (`mail` + `drive`)
  const mail = isPlainObject(d.mail) ? d.mail : null;
  const drive = isPlainObject(d.drive) ? d.drive : null;

  if (mail) {
    if (mail.status === 'unknown' || mail.status === 'unavailable') {
      if (status === 'ok') status = mail.status;
    }
    for (const g of normalizeStringArray(mail.gaps)) gaps.push(`mail: ${g}`);
    if (Array.isArray(mail.unread)) {
      for (const m of mail.unread) {
        if (!isPlainObject(m)) continue;
        unreadMail.push({
          from: rawOrUnknown(m.from),
          subject: rawOrUnknown(m.subject),
          snippet: m.snippet !== null && m.snippet !== undefined ? String(m.snippet) : '',
          at: rawOrUnknown(m.at),
          important: Boolean(m.important),
        });
      }
    }
    if (Array.isArray(mail.no_reply)) {
      for (const t of mail.no_reply) {
        if (!isPlainObject(t)) continue;
        noReplyThreads.push({
          to: rawOrUnknown(t.to),
          subject: rawOrUnknown(t.subject),
          last_at: rawOrUnknown(t.last_at),
        });
      }
    }
    if (Array.isArray(mail.notices)) {
      for (const n of mail.notices) {
        if (!isPlainObject(n)) continue;
        mailNotices.push({
          kind: rawOrUnknown(n.kind),
          title: rawOrUnknown(n.title),
          course: rawOptionalString(n.course),
          when: rawOrUnknown(n.when),
          evidence: rawOptionalString(n.evidence),
          subject: rawOptionalString(n.subject),
        });
      }
    }
    if (Array.isArray(mail.confirm)) {
      for (const c of mail.confirm) {
        if (!isPlainObject(c)) continue;
        mailConfirms.push({
          kind: 'confirm',
          title: rawOrUnknown(c.title),
          course: rawOptionalString(c.course),
          when: rawOrUnknown(c.when),
          evidence: rawOptionalString(c.evidence),
          subject: rawOptionalString(c.subject),
          mail_id: rawOptionalString(c.mail_id),
        });
      }
    }

    stats.push(
      {
        label: '重点未读邮件',
        value: String(unreadMail.length) + (mail.unread_more ? ` (+${mail.unread_more} more)` : ''),
        sub: typeof mail.bulk_unread === 'number' ? `分类推广/通知 ${mail.bulk_unread}` : null,
        tone: unreadMail.length > 0 ? 'warn' : 'plain',
      },
      {
        label: '发出未回 (no_reply)',
        value: String(noReplyThreads.length) + (mail.no_reply_more ? ` (+${mail.no_reply_more} more)` : ''),
        tone: noReplyThreads.length > 0 ? 'warn' : 'plain',
      },
    );

    if (mailConfirms.length > 0) {
      stats.push({ label: '待你确认邮件事项', value: String(mailConfirms.length), tone: 'warn' });
      actions.push({
        id: 'confirm_mail_items',
        kind: 'turn',
        label: '核对待确认邮件日程',
        turn: `请帮我逐条核对这 ${mailConfirms.length} 条待确认邮件事项（${mailConfirms.map(c => c.title).join('、')}），经我确认后再写入任务或日程。`,
        confirm_required: true,
        primary: true,
      });
    }
    if (noReplyThreads.length > 0) {
      actions.push({
        id: 'draft_followup_mail',
        kind: 'turn',
        label: '起草跟进草稿',
        turn: `请为尚未收到回复的邮件会话（${noReplyThreads.map(t => t.subject).join('、')}）起草礼貌的跟进草稿供我审阅，不要直接发送。`,
        confirm_required: true,
      });
    }
  }

  if (drive) {
    for (const g of normalizeStringArray(drive.gaps)) gaps.push(`drive: ${g}`);
    if (Array.isArray(drive.items)) {
      for (const f of drive.items) {
        if (!isPlainObject(f)) continue;
        driveFiles.push({
          name: rawOrUnknown(f.name),
          link: rawOptionalString(f.link),
          by: rawOrUnknown(f.by),
          at: rawOrUnknown(f.at),
          newly_shared: Boolean(f.newly_shared),
        });
      }
    }
    stats.push({
      label: 'Drive 协作变更',
      value: String(driveFiles.length) + (drive.more ? ` (+${drive.more} more)` : ''),
      tone: 'plain',
    });
  }

  return {
    template: 'inbox_digest',
    title,
    status,
    tool: env.tool || 'get_inbox',
    as_of: env.as_of,
    error: env.error,
    data: {
      __normalized: 'inbox_digest',
      as_of: env.as_of,
      query: rawOptionalString(d.query),
      unavailable_count: unavailableCount,
      remote_error: remoteError,
      error: env.error,
      stats,
      workspace_items: workspaceItems,
      unread_mail: unreadMail,
      no_reply_threads: noReplyThreads,
      mail_notices: mailNotices,
      mail_confirms: mailConfirms,
      email_threads: emailThreads,
      drive_files: driveFiles,
      coverage_gaps: [...new Set(gaps)],
    },
    actions,
  };
}

/* ==========================================================================
 * 4. Enterprise Finance Facts, Lineage & Citations (`finance_metrics`)
 * ========================================================================== */

function normalizeFinancialFact(rawFact, label = null) {
  if (!isPlainObject(rawFact)) return null;
  // NEVER parse Decimal string into JS float; preserve exact string or explicit 'UNKNOWN' for null.
  const isUnknown = rawFact.value === null || rawFact.value === undefined || rawFact.value === '';
  return {
    label: label || null,
    value: isUnknown ? 'UNKNOWN' : String(rawFact.value),
    is_unknown: isUnknown,
    currency: rawOrUnknown(rawFact.currency),
    unit: rawOrUnknown(rawFact.unit),
    period: rawOrUnknown(rawFact.period),
  };
}

function normalizeFinancialCell(cell) {
  if (!isPlainObject(cell)) return null;
  return {
    document_id: rawOrUnknown(cell.document_id),
    revision: rawOrUnknown(cell.revision),
    page: cell.page != null ? String(cell.page) : 'UNKNOWN',
    table: cell.table != null ? String(cell.table) : 'UNKNOWN',
    row: cell.row != null ? String(cell.row) : 'UNKNOWN',
    column: cell.column != null ? String(cell.column) : 'UNKNOWN',
    text: cell.text !== null && cell.text !== undefined ? String(cell.text) : 'UNKNOWN',
    verification_status: rawOrUnknown(cell.verification_status || 'unverified'),
  };
}

export function mapFinanceResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'enterprise_finance', rawResult);
  if (!env) return null;
  const d = env.data;
  const gaps = [...env.coverage_gaps];
  const actions = [];
  const facts = [];
  const inputs = [];
  const citations = [];
  const materials = [];
  let formula = null;
  let rounding = null;
  let answerText = null;
  let revision = null;
  let documentId = null;
  let importState = null;
  let title = '企业财务数据与溯源';
  let status = env.status;

  if (Array.isArray(d)) {
    // list_materials payload: [{ document_id, revision, title, reauthorize? }]
    title = '授权财报资料目录';
    for (const item of d) {
      if (!isPlainObject(item)) continue;
      materials.push({
        document_id: rawOrUnknown(item.document_id),
        revision: rawOrUnknown(item.revision),
        title: rawOrUnknown(item.title || item.document_id),
        needs_reauthorize: isPlainObject(item.reauthorize),
      });
    }
  } else if (isPlainObject(d)) {
    revision = rawOptionalString(d.revision);
    documentId = rawOptionalString(d.document_id);

    // calculate_with_lineage: { result, inputs, formula, rounding }
    if (isPlainObject(d.result) && ('currency' in d.result || 'unit' in d.result)) {
      title = '财务指标确定性计算与溯源';
      const mainFact = normalizeFinancialFact(d.result, '计算结果 (result)');
      if (mainFact) {
        if (mainFact.is_unknown && status === 'ok') status = 'unknown';
        facts.push(mainFact);
      }
      if (isPlainObject(d.formula)) {
        formula = {
          operation: rawOrUnknown(d.formula.operation),
          operands: Array.isArray(d.formula.operands) ? d.formula.operands.map(String).join(', ') : 'UNKNOWN',
        };
      }
      if (isPlainObject(d.rounding)) {
        rounding = {
          precision: d.rounding.precision != null ? String(d.rounding.precision) : 'UNKNOWN',
          mode: rawOrUnknown(d.rounding.mode),
        };
      }
      if (Array.isArray(d.inputs)) {
        for (const inp of d.inputs) {
          if (!isPlainObject(inp)) continue;
          const f = normalizeFinancialFact(inp.fact, rawOptionalString(inp.fact_ref) || 'input');
          const c = normalizeFinancialCell(inp.cell);
          inputs.push({
            fact_ref: rawOrUnknown(inp.fact_ref),
            fact: f,
            cell: c,
          });
          if (c) citations.push(c);
        }
      }
    } else if ('currency' in d && 'unit' in d && 'period' in d) {
      // Bare FinancialFact wire shape
      title = '财务事实记录';
      const f = normalizeFinancialFact(d, '财务数值');
      if (f) {
        if (f.is_unknown && status === 'ok') status = 'unknown';
        facts.push(f);
      }
    }

    // Q&A answer payload: { revision, answer, citations }
    if (typeof d.answer === 'string') {
      title = '财报问答与单元格引证';
      answerText = d.answer;
      if (Array.isArray(d.citations)) {
        for (const c of d.citations) {
          const norm = normalizeFinancialCell(c);
          if (norm) citations.push(norm);
        }
      }
      if (revision) {
        actions.push({
          id: 'export_finance_revision',
          kind: 'turn',
          label: '申请导出当前版本',
          turn: `请为财报版本 revision=${revision} 发起合规导出操作，执行前请向我确认授权。`,
          confirm_required: true,
        });
      }
    }

    // get_revision payload: { document_id, revision, cells }
    if (Array.isArray(d.cells)) {
      title = '财报版本单元格快照';
      for (const c of d.cells) {
        const norm = normalizeFinancialCell(c);
        if (norm) citations.push(norm);
      }
    }

    // Import / approval state payload: { request_id, state, document_id, revision, attempt, digest }
    if ('request_id' in d && 'state' in d) {
      title = '财报导入与审批状态';
      importState = {
        request_id: rawOrUnknown(d.request_id),
        state: rawOrUnknown(d.state),
        document_id: rawOptionalString(d.document_id),
        revision: rawOptionalString(d.revision),
        attempt: d.attempt != null ? String(d.attempt) : null,
        digest: rawOptionalString(d.digest),
      };
      if (d.state === 'UNKNOWN') status = 'unknown';
      else if (d.state === 'DENIED') status = 'denied';
      else if (d.state === 'AWAITING_READ' || d.state === 'AWAITING_PROCESSING') {
        status = 'waiting_user';
        actions.push({
          id: 'approve_finance_import',
          kind: 'turn',
          label: d.state === 'AWAITING_READ' ? '确认读取授权' : '确认解析处理授权',
          turn: `请协助核对财报导入请求 request_id=${d.request_id}（当前状态 ${d.state}），待我在授权界面确认后继续。`,
          confirm_required: true,
          primary: true,
        });
      }
    }
  }

  return {
    template: 'finance_metrics',
    title,
    status,
    tool: env.tool || 'enterprise_finance',
    as_of: env.as_of,
    error: env.error,
    data: {
      __normalized: 'finance_metrics',
      protocol_version: env.version || 'c-f/1.0',
      outcome: env.raw_status || status,
      error: env.error,
      document_id: documentId,
      revision,
      answer: answerText,
      formula,
      rounding,
      facts,
      inputs,
      citations,
      materials,
      import_state: importState,
      coverage_gaps: gaps,
    },
    actions,
  };
}

/* ==========================================================================
 * 5. Compute / AI Cost / System Health / Generic Data Table (`compute_table`)
 * ========================================================================== */

export function mapMetricsCostResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'compute_table', rawResult);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const gaps = [...env.coverage_gaps];
  const metrics = [];
  let columns = [];
  let rows = [];
  const actions = [];
  let status = env.status;
  let title = '计量统计与数据明细';

  // Variant A: get_ai_cost (`known_cost_usd`, `estimated_cost_usd`, `unknown_cost_calls`)
  if ('known_cost_usd' in d || 'unknown_cost_calls' in d || ('cost_usd' in d && 'call_count' in d)) {
    title = 'AI 调用用量与费用账本';
    const ledgerEverUsed = d.ledger_ever_used !== false;
    const unknownCalls = typeof d.unknown_cost_calls === 'number' ? d.unknown_cost_calls : 0;
    const callCount = d.call_count !== null && d.call_count !== undefined ? String(d.call_count) : 'UNKNOWN';

    if (!ledgerEverUsed || status === 'unknown') {
      status = 'unknown';
      metrics.push(
        { label: '统计调用数 (call_count)', value: callCount, unit: 'calls', tone: 'plain' },
        { label: '实际费用状态', value: 'UNKNOWN', unit: 'USD', sub: '账本尚未接入或成本未知，绝不记为 0', tone: 'warn' },
      );
    } else {
      const knownStr = d.known_cost_usd !== null && d.known_cost_usd !== undefined
        ? `${d.known_cost_usd} USD`
        : (d.cost_usd !== null && d.cost_usd !== undefined ? `${d.cost_usd} USD` : 'UNKNOWN');
      const estStr = d.estimated_cost_usd !== null && d.estimated_cost_usd !== undefined
        ? `${d.estimated_cost_usd} USD`
        : (d.estimated_part_usd !== null && d.estimated_part_usd !== undefined ? `${d.estimated_part_usd} USD` : '0 USD');
      metrics.push(
        { label: '总调用次数', value: callCount, unit: 'calls', tone: 'plain' },
        { label: '已知费用 (known)', value: knownStr, unit: null, tone: 'ok' },
        { label: '估算费用 (estimated)', value: estStr, unit: null, tone: 'plain' },
        {
          label: '费用未知调用 (unknown_cost_calls)',
          value: unknownCalls > 0 ? `${unknownCalls} (UNKNOWN)` : '0',
          unit: 'calls',
          sub: unknownCalls > 0 ? '未知费用独立计数，不折算为 0 USD' : null,
          tone: unknownCalls > 0 ? 'warn' : 'plain',
        },
      );
    }

    if (Array.isArray(d.groups) && d.groups.length > 0) {
      const groupCol = rawOptionalString(d.group_by) || 'group';
      columns = [groupCol, 'call_count', 'known_cost_usd', 'estimated_cost_usd', 'unknown_cost_calls'];
      rows = d.groups.filter(isPlainObject).map(g => [
        rawOrUnknown(g.key),
        rawOrUnknown(g.call_count),
        g.known_cost_usd != null ? `${g.known_cost_usd} USD` : 'UNKNOWN',
        g.estimated_cost_usd != null ? `${g.estimated_cost_usd} USD` : 'UNKNOWN',
        g.unknown_cost_calls != null
          ? (g.unknown_cost_calls > 0 ? `${g.unknown_cost_calls} (UNKNOWN)` : '0')
          : 'UNKNOWN',
      ]);
    }
  } else if ('parent_color' in d || ('sources' in d && isPlainObject(d.sources))) {
    // Variant B: get_system_overview / get_source_health
    title = '系统与数据源健康概览';
    if (d.parent_color) {
      metrics.push({
        label: '总体状态 (parent_color)',
        value: String(d.parent_color),
        tone: d.parent_color === 'green' ? 'ok' : 'warn',
      });
    }
    if (isPlainObject(d.pending_counts)) {
      for (const [k, v] of Object.entries(d.pending_counts)) {
        metrics.push({ label: `待处理 ${k}`, value: rawOrUnknown(v), tone: Number(v) > 0 ? 'warn' : 'plain' });
      }
    }
    columns = ['component', 'color / health', 'reason_code', 'latest_data_at / observed_at'];
    if (isPlainObject(d.sources)) {
      for (const [name, entry] of Object.entries(d.sources)) {
        if (!isPlainObject(entry)) continue;
        rows.push([
          `source:${name}`,
          rawOrUnknown(entry.color || entry.health),
          rawOptionalString(entry.reason_code || entry.summary) || '—',
          rawOrUnknown(entry.latest_data_at || entry.observed_at),
        ]);
      }
    }
    if (isPlainObject(d.engineering)) {
      for (const [cid, entry] of Object.entries(d.engineering)) {
        if (!isPlainObject(entry)) continue;
        rows.push([
          `eng:${cid}`,
          rawOrUnknown(entry.color || entry.health),
          rawOptionalString(entry.summary || entry.reason_code) || '—',
          rawOrUnknown(entry.observed_at),
        ]);
      }
    }
  } else if (Array.isArray(d.assets)) {
    // Variant C: get_subscriptions (`assets`)
    title = '订阅与周期资产台账';
    metrics.push({ label: '已记录订阅', value: String(d.assets.length), tone: 'plain' });
    columns = ['service_name', 'amount', 'billing_cycle', 'renewal_at', 'status'];
    rows = d.assets.filter(isPlainObject).map(a => [
      rawOrUnknown(a.service_name || a.name || a.asset_id),
      a.amount != null ? `${a.amount} ${rawOrUnknown(a.currency)}`.trim() : 'UNKNOWN',
      rawOrUnknown(a.billing_cycle || a.cycle),
      rawOrUnknown(a.renewal_at),
      rawOrUnknown(a.status || 'active'),
    ]);
  } else {
    // Variant D: Generic structured compute/metrics/table payload
    if (typeof d.title === 'string' && d.title.trim()) title = d.title.trim();
    if (Array.isArray(d.metrics)) {
      for (const m of d.metrics) {
        if (!isPlainObject(m)) continue;
        const val = m.value === null || m.value === undefined || m.value === '' ? 'UNKNOWN' : String(m.value);
        metrics.push({
          label: rawOrUnknown(m.label || m.name),
          value: val,
          unit: rawOptionalString(m.unit),
          sub: rawOptionalString(m.sub || m.note),
          tone: val === 'UNKNOWN' ? 'warn' : (rawOptionalString(m.tone) || 'plain'),
        });
      }
    }
    if (Array.isArray(d.columns)) {
      columns = d.columns.map(c => (isPlainObject(c) ? rawOrUnknown(c.label || c.key) : String(c)));
    }
    if (Array.isArray(d.rows)) {
      rows = d.rows.map(r => {
        if (Array.isArray(r)) {
          return r.map(cell => (cell === null || cell === undefined ? 'UNKNOWN' : String(cell)));
        }
        if (isPlainObject(r)) {
          const keys = Array.isArray(d.columns) && d.columns.length > 0
            ? d.columns.map(c => (isPlainObject(c) ? (c.key || c.label) : c))
            : Object.keys(r);
          if (columns.length === 0) columns = keys.map(String);
          return keys.map(k => (r[k] === null || r[k] === undefined ? 'UNKNOWN' : String(r[k])));
        }
        return [rawOrUnknown(r)];
      });
    }
  }

  return {
    template: 'compute_table',
    title,
    status,
    tool: env.tool || 'compute_table',
    as_of: env.as_of,
    error: env.error,
    data: {
      __normalized: 'compute_table',
      as_of: env.as_of,
      since: rawOptionalString(d.since),
      until: rawOptionalString(d.until),
      group_by: rawOptionalString(d.group_by),
      error: env.error,
      metrics,
      columns,
      rows,
      coverage_gaps: gaps,
    },
    actions,
  };
}

/* ==========================================================================
 * 6. GitHub Repo / PR / Check Summary (`github_check_summary`)
 * ========================================================================== */

export function mapGithubResult(toolName, rawResult) {
  const env = normalizeEnvelope(toolName || 'github', rawResult);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const gaps = [...env.coverage_gaps];
  const actions = [];

  let status = env.status;
  if (d.unsupported) {
    status = 'unknown';
    if (!gaps.includes(String(d.unsupported))) gaps.push(String(d.unsupported));
  }

  const meta = isPlainObject(d.metadata) ? d.metadata : {};
  const prObj = isPlainObject(d.pull_request) ? d.pull_request : null;
  const rawChecks = Array.isArray(d.checks)
    ? d.checks
    : (Array.isArray(d.check_runs) ? d.check_runs : []);

  const checks = rawChecks.filter(isPlainObject).map(c => {
    const rawConcl = rawOptionalString(c.conclusion || c.status || c.state) || 'UNKNOWN';
    return {
      name: rawOrUnknown(c.name || c.context || c.title),
      status: rawOrUnknown(c.status || c.state || rawConcl),
      conclusion: rawConcl,
      duration: rawOptionalString(c.duration),
      started_at: rawOptionalString(c.started_at),
      completed_at: rawOptionalString(c.completed_at),
      url: rawOptionalString(c.details_url || c.html_url || c.url),
      required: Boolean(c.required),
      summary: isPlainObject(c.output) ? rawOptionalString(c.output.title || c.output.summary) : rawOptionalString(c.summary),
    };
  });

  const repositories = Array.isArray(d.repositories)
    ? d.repositories.filter(isPlainObject).map(r => ({
        full_name: rawOrUnknown(r.full_name),
        url: rawOptionalString(r.url || r.html_url),
        description: rawOptionalString(r.description),
      }))
    : [];

  const files = Array.isArray(d.files)
    ? d.files.filter(isPlainObject).map(f => ({
        path: rawOrUnknown(f.path),
        ref: rawOrUnknown(f.ref),
        blob_sha: rawOrUnknown(f.blob_sha || f.sha),
        text: f.text !== null && f.text !== undefined ? String(f.text) : null,
      }))
    : [];

  let kind = rawOptionalString(d.kind);
  if (!kind) {
    if (checks.length > 0 || toolName === 'github_check' || toolName === 'github_checks') kind = 'check';
    else if (prObj || d.number != null || toolName === 'github_pr') kind = 'pr';
    else kind = 'repo';
  }

  const repoName = rawOptionalString(
    d.repo || d.full_name || meta.full_name || prObj?.base?.repo?.full_name || (repositories.length === 1 ? repositories[0].full_name : null)
  );
  const numberVal = d.number ?? prObj?.number ?? null;
  const branchVal = rawOptionalString(d.branch || prObj?.head?.ref || meta.default_branch);
  const baseBranchVal = rawOptionalString(d.base_branch || prObj?.base?.ref);
  const headSha = rawOptionalString(d.head_sha || d.sha || prObj?.head?.sha || (files.length === 1 ? files[0].blob_sha : null));

  const primarySource = Array.isArray(d.sources) && isPlainObject(d.sources[0]) ? d.sources[0] : null;
  const sourceRef = rawOptionalString(d.source_ref || primarySource?.source_ref || primarySource?.ref);
  const imageRef = rawOptionalString(d.image_ref);
  const urlVal = rawOptionalString(
    d.url || d.html_url || prObj?.html_url || (repoName && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repoName) ? `https://github.com/${repoName}` : null)
  );

  const cardStatus = rawOptionalString(d.conclusion || prObj?.state || (prObj?.merged ? 'merged' : null)) || status;
  const cardTitle = rawOptionalString(d.title || prObj?.title)
    || (files.length === 1 ? `${repoName || ''} · ${files[0].path}`.replace(/^ · /, '') : null)
    || (repositories.length > 0 && !repoName ? `GitHub 仓库检索（${repositories.length} 条）` : null)
    || repoName
    || 'GitHub 摘要';

  const summaryVal = rawOptionalString(d.summary || d.description || meta.description || prObj?.body);

  const failedChecks = checks.filter(c =>
    ['failure', 'failed', 'fail', 'error', 'timed_out', 'action_required', 'cancelled'].includes(c.conclusion.toLowerCase())
  );
  if (failedChecks.length > 0) {
    actions.push({
      id: 'inspect_failed_checks',
      kind: 'turn',
      label: '排查失败检查项',
      turn: `请帮我分析 ${repoName || cardTitle}${numberVal != null ? `#${numberVal}` : ''} 中失败的检查项（${failedChecks.map(c => c.name).join('、')}），定位原因并给出修复建议。`,
      confirm_required: false,
      primary: true,
    });
  }

  return {
    template: 'github_check_summary',
    title: cardTitle,
    status: cardStatus,
    ref: sourceRef || undefined,
    tool: env.tool || 'github',
    as_of: env.as_of || rawOptionalString(meta.updated_at || d.observed_at),
    error: env.error,
    data: {
      __normalized: 'github_check_summary',
      // W09 GithubCard shared primitive contract fields:
      github_card: {
        kind,
        title: cardTitle,
        repo: repoName,
        number: numberVal !== null && numberVal !== undefined ? String(numberVal) : null,
        status: cardStatus,
        branch: branchVal,
        base_branch: baseBranchVal,
        sha: headSha,
        url: urlVal,
        source_ref: sourceRef,
        image_ref: imageRef,
        summary: summaryVal,
        checks: checks.map(c => ({
          name: c.name,
          status: c.conclusion !== 'UNKNOWN' ? c.conclusion : c.status,
          url: c.url,
        })),
      },
      as_of: env.as_of || rawOptionalString(meta.updated_at || d.observed_at),
      private_visibility: meta.private === undefined ? null : meta.private,
      total_count: d.total_count !== undefined ? d.total_count : null,
      next_page: d.next_page !== undefined ? d.next_page : null,
      unsupported: rawOptionalString(d.unsupported),
      error: env.error,
      checks,
      repositories,
      files,
      coverage_gaps: gaps,
    },
    actions,
  };
}

export function mapMapRouteResult(toolName, result) {
  const env = normalizeEnvelope(toolName, result);
  if (!env) return null;
  const d = isPlainObject(env.data) ? env.data : {};
  const normalizedTool = env.tool.toLowerCase();
  if (!('routed_provider' in d || 'provider' in d || 'destination' in d || 'origin' in d
      || 'map_url' in d || 'deep_link' in d || 'items' in d || 'route' in d
      || 'auth_state' in d || 'status' in d || 'render_mode' in d || 'query' in d)) {
    return null;
  }
  const routedProvider = rawOptionalString(d.routed_provider || d.provider) || (MAP_PROVIDERS.has(normalizedTool) ? normalizedTool : 'tencent_maps');
  const authState = rawOptionalString(d.auth_state || d.status) || 'WAIT_AUTH';
  const normalizedAuth = authState.toUpperCase();
  const blockingStatus = [d.status, env.raw_status].map(value => String(value || '').toUpperCase())
    .find(value => value.startsWith('WAIT_') || ['ERROR', 'FAILED', 'REJECTED', 'UNAVAILABLE', 'UNVERIFIED'].includes(value));
  const isReady = (normalizedAuth === 'READY' || normalizedAuth === 'READY_DIRECT_URL')
    && !blockingStatus && d.ok !== false;
  const renderMode = rawOptionalString(d.render_mode) || (
    routedProvider === 'apple_maps' && normalizedAuth === 'READY_DIRECT_URL'
      ? 'native_mapkit'
      : (normalizedAuth === 'READY_DIRECT_URL' ? 'direct_url' : '')
  );
  const mapUrl = rawOptionalString(d.map_url || d.deep_link);
  const embedUrl = rawOptionalString(d.embed_url);
  const previewFrameDataUrl = rawOptionalString(d.preview_frame_data_url);
  const providerTitle = routedProvider === 'apple_maps'
    ? 'Apple 地图'
    : (routedProvider === 'google_maps' ? 'Google Maps'
      : (['amap', 'amap_maps', 'gaode_maps'].includes(routedProvider) ? '高德地图' : '腾讯地图'));
  const title = rawOptionalString(d.destination)
    ? `${providerTitle} · ${d.destination}`
    : providerTitle;
  return {
    template: 'map_route',
    title,
    status: isReady ? 'ready' : (blockingStatus || (d.ok === false ? 'ERROR' : authState)).toLowerCase(),
    tool: env.tool || routedProvider,
    as_of: env.as_of || rawOptionalString(d.fetched_at),
    error: env.error || rawOptionalString(d.error_code),
    data: {
      ...d,
      __normalized: 'map_route',
      routed_provider: routedProvider,
      auth_state: authState,
      ...(blockingStatus || d.ok === false ? { status: blockingStatus || 'ERROR' } : {}),
      ...(renderMode ? { render_mode: renderMode } : {}),
      ...(mapUrl ? { map_url: mapUrl } : {}),
      ...(embedUrl ? { embed_url: embedUrl } : {}),
      ...(previewFrameDataUrl ? { preview_frame_data_url: previewFrameDataUrl } : {}),
    },
    actions: [],
  };
}

function lifeWeatherBlocks(d, env) {
  const location = rawOptionalString(d.location?.name || (typeof d.location === 'string' ? d.location : d.city || d.destination))
    || (Number.isFinite(d.lat) && Number.isFinite(d.lng) ? `${d.lat.toFixed(3)}, ${d.lng.toFixed(3)}` : null);
  if (!location) return [];
  const status = String(d.auth_state || d.status || env.raw_status || '').toUpperCase();
  const blocked = status.startsWith('WAIT_') || ['ERROR', 'FAILED', 'REJECTED', 'UNAVAILABLE', 'UNVERIFIED'].includes(status) || d.ok === false;
  const source = d.source || (d.provider === 'weatherkit' ? 'WeatherKit' : d.provider);
  const common = { location, source, source_url: d.source_url, observed_at: d.observed_at || env.as_of };
  if (blocked) {
    return [{ ...common, type: 'Weather', status: !status || d.ok === false && !status.startsWith('WAIT_') ? 'ERROR' : status, error_code: d.error_code }];
  }
  const current = isPlainObject(d.current) ? d.current : d;
  const tempC = current.temp_c ?? current.temperature_c;
  const tempF = current.temp_f ?? current.temperature_f;
  const condition = current.condition ?? current.condition_code;
  const hours = d.hours ?? d.hourly;
  const days = d.days ?? d.daily;
  const blocks = [];
  if (Number.isFinite(tempC) || Number.isFinite(tempF) || condition) {
    blocks.push({
      ...common, type: 'Weather', temp_c: tempC, temp_f: tempF, condition,
      unit: d.unit || (tempC == null && tempF != null ? 'F' : 'C'),
      feels_like_c: current.feels_like_c ?? current.apparent_temperature_c,
      humidity_pct: current.humidity_pct ?? (Number.isFinite(current.humidity) && d.provider === 'weatherkit' ? current.humidity * 100 : current.humidity),
      wind_kph: current.wind_kph ?? current.wind_speed_kmh, aqi: current.aqi,
      observed_at: current.as_of || common.observed_at,
    });
  }
  if (Array.isArray(hours)) {
    blocks.push({
      ...common, type: 'HourlyForecast', unit: d.unit, timezone: d.timezone,
      hours: hours.filter(isPlainObject).map(row => ({
        time: row.time || row.hour || row.forecast_start, condition: row.condition || row.condition_code,
        temp: row.temp ?? (d.unit === 'F' ? row.temperature_f : row.temperature_c),
        precip_pct: row.precip_pct ?? (Number.isFinite(row.precipitation_chance) ? Math.round(row.precipitation_chance * 100) : undefined),
      })),
    });
  }
  if (Array.isArray(days)) {
    blocks.push({
      ...common, type: 'DailyForecast', unit: d.unit,
      days: days.filter(isPlainObject).map(row => ({
        date: row.date || row.day || row.forecast_start, condition: row.condition || row.condition_code,
        low: row.low ?? row[d.unit === 'F' ? 'temperature_min_f' : 'temperature_min_c'],
        high: row.high ?? row[d.unit === 'F' ? 'temperature_max_f' : 'temperature_max_c'],
      })),
    });
  }
  return blocks;
}

function offerPrice(offer) {
  if (offer.price != null) return offer.price;
  if (!Number.isSafeInteger(offer.final_price_minor) || offer.final_price_minor < 0 || typeof offer.currency !== 'string') return undefined;
  try {
    const digits = new Intl.NumberFormat('en', { style: 'currency', currency: offer.currency }).resolvedOptions().maximumFractionDigits;
    return (offer.final_price_minor / 10 ** digits).toFixed(digits);
  } catch {
    return undefined;
  }
}

function lifeOfferBlocks(d, tool) {
  const isCompare = /compare/.test(tool) || Array.isArray(d.comparisons) || Array.isArray(d.quotes);
  const offers = d.comparisons ?? d.offers ?? d.options ?? d.quotes ?? d.items;
  if (!Array.isArray(offers)) return [];
  const items = offers.filter(isPlainObject);
  const isRide = tool === 'ride_options' || tool === 'fare_compare' || d.vertical === 'ride' ||
    Array.isArray(d.quotes) || Array.isArray(d.options) || (items.length > 0 && items.every(item => item.vertical === 'ride'));
  if (isRide) {
    const origin = d.origin || items[0]?.specs?.pickup;
    const destination = d.destination || items[0]?.specs?.dropoff;
    if (!origin || !destination) return [];
    const quotes = items.map(item => ({
      id: item.option_id || item.quote_id || item.offer_id || item.id,
      label: item.label || item.title,
      provider: item.provider || item.merchant_name,
      tier: item.tier || item.specs?.tier,
      eta_min: item.eta_min ?? item.eta_minutes,
      seats: item.seats ?? item.specs?.seats,
      fare: item.fare ?? offerPrice(item),
      fare_display: item.fare_display,
      currency: item.currency,
    }));
    return [isCompare
      ? { type: 'FareCompare', origin, destination, quotes, cheapest_quote_id: d.cheapest_quote_id || d.best_net_price_offer_id, fastest_quote_id: d.fastest_quote_id || d.fastest_eta_offer_id }
      : { type: 'RideOptions', origin, destination, options: quotes, provider: d.provider, currency: d.currency, expires_at: d.expires_at, selected_option_id: d.selected_option_id }];
  }
  const products = items.filter(item => !item.vertical || ['shopping', 'retail', 'product', 'ecommerce'].includes(item.vertical)).map(item => ({
    product_id: item.product_id || item.offer_id || item.id,
    title: item.title,
    merchant: item.merchant || item.merchant_name,
    price: offerPrice(item),
    currency: item.currency,
    specs: item.specs,
    url: item.official_url || item.url,
    image_url: item.image_url,
  }));
  if (items.length && !products.length) return [];
  return [isCompare
    ? { type: 'ProductCompare', title: d.title || '商品对比', items: products, currency: d.currency, attributes: d.attributes, winner_product_id: d.winner_product_id || d.best_net_price_offer_id }
    : { type: 'ProductCarousel', title: d.title || '商品', items: products, currency: d.currency, source: d.source }];
}

export function mapLifeAppleCloudResult(toolName, result) {
  const env = normalizeEnvelope(toolName, result);
  const d = env?.data;
  if (!isPlainObject(d)) return null;
  const tool = env.tool.toLowerCase();
  const status = String(d.auth_state || d.status || env.raw_status || '').toUpperCase();
  const isWeather = WEATHER_TOOLS.has(tool) || d.provider === 'weatherkit';
  const blocked = status.startsWith('WAIT_') || ['ERROR', 'FAILED', 'REJECTED', 'UNAVAILABLE', 'UNVERIFIED'].includes(status) || d.ok === false;
  const typed = Array.isArray(d.blocks) ? d.blocks : [d];
  const explicitBlocks = typed.filter(block => isPlainObject(block) && LIFE_TOOL_TAGS.has(block.type));
  const blocks = isWeather && (blocked || !explicitBlocks.length) ? lifeWeatherBlocks(d, env)
    : blocked ? []
    : explicitBlocks.length ? explicitBlocks
    : LIFE_TOOLS.has(tool) || (d.organic_sort_guaranteed === true && Array.isArray(d.offers)) || (d.commission_distorted === false && Array.isArray(d.comparisons))
      ? lifeOfferBlocks(d, tool) : [];
  if (!blocks.length) return null;
  return { template: LIFE_TOOL_TEMPLATE_ID, tool: env.tool, as_of: env.as_of, data: { blocks }, actions: [] };
}

/* ==========================================================================
 * Unified Dispatcher: `mapToolResultToTemplate(toolName, result)`
 * ========================================================================== */

function detectTemplateFromShape(result) {
  const obj = normalizeEnvelope('', result)?.envelope;
  if (!isPlainObject(obj)) return null;
  if (obj.version === 'c-f/1.0' || ('outcome' in obj && 'payload' in obj)) return 'finance_metrics';
  const d = isPlainObject(obj.data) ? obj.data : obj;
  if (!isPlainObject(d)) return null;
  if (MAP_PROVIDERS.has(d.routed_provider || d.provider)) return 'map_route';
  if ('commitments' in d || 'day_plans' in d || ('drift' in d && 'recovery' in d)) return 'schedule_itinerary';
  if (('overdue' in d && 'today' in d && 'undated' in d) || ('applied' in d && 'task' in d)) return 'task_board';
  if (('mail' in d && 'drive' in d) || Array.isArray(d.threads) || (Array.isArray(d.items) && 'unavailable_count' in d)) return 'inbox_digest';
  if ((isPlainObject(d.result) && 'formula' in d && 'rounding' in d) || ('answer' in d && Array.isArray(d.citations))) return 'finance_metrics';
  if ('known_cost_usd' in d || 'unknown_cost_calls' in d || 'parent_color' in d) return 'compute_table';
  if (Array.isArray(d.check_runs) || Array.isArray(d.repositories) || (isPlainObject(d.metadata) && 'full_name' in d.metadata)) return 'github_check_summary';
  return null;
}

export function mapToolResultToTemplate(toolName, result) {
  if (result === null || result === undefined) return null;
  const normalizedName = typeof toolName === 'string' ? toolName.trim().toLowerCase() : '';
  if (normalizedName && UNWIRED_PROVIDER_TOOLS.has(normalizedName)) {
    return null;
  }
  if (WEATHER_TOOLS.has(normalizedName) || LIFE_TOOLS.has(normalizedName)) {
    return mapLifeAppleCloudResult(toolName, result);
  }

  let templateId = normalizedName ? resolveTemplateId(normalizedName) : null;
  if (!templateId) {
    templateId = detectTemplateFromShape(result);
  }
  if (!templateId) return mapLifeAppleCloudResult(toolName, result);

  switch (templateId) {
    case 'schedule_itinerary':
      return mapScheduleResult(toolName, result);
    case 'task_board':
      return mapTasksResult(toolName, result);
    case 'inbox_digest':
      return mapInboxResult(toolName, result);
    case 'finance_metrics':
      return mapFinanceResult(toolName, result);
    case 'compute_table':
      return mapMetricsCostResult(toolName, result);
    case 'github_check_summary':
      return mapGithubResult(toolName, result);
    case 'map_route':
      return mapMapRouteResult(toolName, result);
    default:
      return null;
  }
}
