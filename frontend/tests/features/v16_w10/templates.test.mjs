import { describe, test, expect } from 'bun:test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  renderToolTemplate,
  mapToolResultToTemplate,
  supportedTemplates,
  supportedTools,
  toPlainText,
  bindTemplateActions,
  resolveTemplateRef,
  sanitizeTemplateUrl,
  escapeHTML,
} from '../../../web/shared/genui/templates/index.js';
import { actionKind } from '../../../web/features/gu_actions/actions.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const TEMPLATES_DIR = path.resolve(__dirname, '../../../web/shared/genui/templates');

// Lightweight deterministic event target for delegated interaction testing without external DOM libs
function createDelegatedHarness() {
  const listeners = new Map();
  const root = {
    addEventListener(type, fn) {
      const arr = listeners.get(type) || [];
      arr.push(fn);
      listeners.set(type, arr);
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type) || [];
      listeners.set(type, arr.filter(x => x !== fn));
    },
    contains(node) {
      return Boolean(node && node._insideRoot !== false);
    },
    async click(button) {
      const handlers = listeners.get('click') || [];
      for (const h of handlers) {
        await h({ target: button });
      }
    },
  };

  function makeButton({ attrs = {}, dataset = {}, disabled = false, insideRoot = true }) {
    const dispatched = [];
    const node = {
      disabled,
      dataset: { ...dataset },
      _insideRoot: insideRoot,
      getAttribute(name) {
        return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
      },
      closest(selector) {
        if (selector === '[data-tpl-act]' && ('tplAct' in node.dataset || attrs['data-tpl-act'])) return node;
        if (selector === '[data-mimi-sources-open="true"]' && attrs['data-mimi-sources-open'] === 'true') return node;
        if (selector === '[data-mimi-media-open="true"]' && attrs['data-mimi-media-open'] === 'true') return node;
        return null;
      },
      dispatchEvent(ev) {
        dispatched.push(ev);
        return true;
      },
      dispatched,
    };
    return node;
  }

  return { root, makeButton };
}

describe('VNext16 W10 · Native Tool Templates (SEAM-V16 S3/S4)', () => {
  test('1. exports frozen supportedTemplates() for wired contracts and rejects unwired providers', () => {
    const templates = supportedTemplates();
    expect(Array.isArray(templates)).toBe(true);
    expect(Object.isFrozen(templates)).toBe(true);
    expect(templates).toEqual([
      'schedule_itinerary',
      'task_board',
      'inbox_digest',
      'finance_metrics',
      'compute_table',
      'github_check_summary',
      'map_route',
    ]);

    for (const unwired of ['weather', 'get_weather', 'map', 'maps', 'apple_maps', 'flight_status']) {
      expect(templates.includes(unwired)).toBe(false);
      expect(supportedTools().includes(unwired)).toBe(false);
      expect(mapToolResultToTemplate(unwired, { temp: 26, city: 'Hong Kong' })).toBeNull();
    }

    // Direct <ToolCard template="weather"> renders explicit unsupported fallback without fabricating data
    const weatherHtml = renderToolTemplate({
      template: 'weather',
      title: 'Hong Kong Weather',
    });
    expect(weatherHtml).toContain('data-template-supported="false"');
    expect(weatherHtml).toContain('UNSUPPORTED_PROVIDER');
    expect(weatherHtml).not.toContain('26°C');

    const weatherPlain = toPlainText({ template: 'weather', title: 'Hong Kong Weather' });
    expect(weatherPlain).toContain('UNSUPPORTED_PROVIDER');
    expect(weatherPlain).toContain('weather');
  });

  test('2. executes with zero network or model calls during mapping, HTML render, and plain-text fallback', () => {
    const origFetch = globalThis.fetch;
    const origXHR = globalThis.XMLHttpRequest;
    const origWS = globalThis.WebSocket;
    let networkCalls = 0;

    globalThis.fetch = () => {
      networkCalls++;
      throw new Error('Network call forbidden during template render');
    };
    globalThis.XMLHttpRequest = function ForbiddenXHR() {
      networkCalls++;
      throw new Error('XHR forbidden during template render');
    };
    globalThis.WebSocket = function ForbiddenWS() {
      networkCalls++;
      throw new Error('WebSocket forbidden during template render');
    };

    try {
      const samples = [
        ['get_schedule', { status: 'ok', as_of: '2026-11-25T12:00:00+00:00', data: { from: '2026-11-25T12:00:00+00:00', to: '2026-11-26T15:59:59+00:00', commitments: [], day_plans: {}, unfinished_yesterday: [], unplaced: [] } }],
        ['get_tasks', { status: 'ok', as_of: '2026-11-25T12:00:00+00:00', data: { overdue: [], today: [], upcoming: [], undated: [], snoozed: [] } }],
        ['get_inbox', { status: 'ok', as_of: '2026-11-25T12:00:00+00:00', data: { mail: { status: 'empty', unread: [], no_reply: [], gaps: [] }, drive: { status: 'empty', items: [], gaps: [] } } }],
        ['enterprise_finance', { version: 'c-f/1.0', outcome: 'success', reason: null, payload: { value: '42.50', currency: 'HKD', unit: 'million', period: 'FY2025' } }],
        ['get_ai_cost', { status: 'ok', as_of: '2026-11-25T12:00:00+00:00', data: { since: '2026-11-25T00:00:00+00:00', until: '2026-11-25T12:00:00+00:00', call_count: 2, known_cost_usd: 0.01, estimated_cost_usd: 0, unknown_cost_calls: 1, groups: null } }],
        ['read_repository', { status: 'ok', metadata: { full_name: 'assistant-ui/tool-ui', description: 'Tool UI', private: false, default_branch: 'main', updated_at: '2026-11-20T09:00:00Z' }, sources: [], coverage_gaps: [] }],
      ];

      for (const [toolName, payload] of samples) {
        const mapped = mapToolResultToTemplate(toolName, payload);
        expect(mapped).not.toBeNull();
        const html = renderToolTemplate(mapped, { session_id: 's1', message_id: 'm1' });
        const plain = toPlainText(mapped, { session_id: 's1', message_id: 'm1' });
        expect(html.startsWith('<article class="gu-tool-card"')).toBe(true);
        expect(plain.length).toBeGreaterThan(10);
      }
      expect(networkCalls).toBe(0);
    } finally {
      globalThis.fetch = origFetch;
      globalThis.XMLHttpRequest = origXHR;
      globalThis.WebSocket = origWS;
    }
  });

  test('3. Family A · Schedule & Calendar Projection preserves raw timestamps, units, conflicts, drift, and unverified recovery', () => {
    const longNote = '地点：新亚书院诚明馆 203 室；请携带全部原始实验记录本与签名页（禁止截断此长备注：' + 'A'.repeat(280) + '）';
    const scheduleEnvelope = {
      tool: 'get_schedule',
      status: 'ok',
      as_of: '2026-11-25T20:05:29+08:00',
      freshness_s: 0,
      pending_count: 1,
      data: {
        from: '2026-11-25T12:05:29+00:00',
        to: '2026-11-26T15:59:59+00:00',
        commitments: [
          {
            event_id: 'ev_101',
            title: 'CSCI3100 Lecture',
            starts_at: '2026-11-26T09:30:00+08:00',
            ends_at: '2026-11-26T11:15:00+08:00',
            kind: 'FIXED',
            status: 'confirmed',
            source: 'timetable',
            notes: longNote,
            version: 2,
          },
        ],
        day_plans: {
          '2026-11-26': [
            {
              plan_id: 'pl_1',
              task_id: 't_99',
              title: '撰写阶段报告',
              plan_date: '2026-11-26',
              minutes: 95,
              status: 'locked',
              manual: true,
            },
          ],
        },
        unfinished_yesterday: [
          { plan_id: 'pl_0', task_id: 't_88', title: '核对实验数据', plan_date: '2026-11-24', minutes: 40, status: 'planned' },
        ],
        changed_locked_days: ['2026-11-26'],
        lock_conflicts: [
          { plan_id: 'pl_1', task_id: 't_99', plan_date: '2026-11-26', reason: 'locked_assignment_infeasible' },
        ],
        unplaced: [
          { task_id: 't_77', title: '补充文献综述', remaining_minutes: 120, reason: 'insufficient_capacity', due_at: '2026-11-27' },
        ],
        last_plan_run: { plan_run_id: 'run_abc', started_at: '2026-11-25T11:50:00+00:00' },
      },
    };

    const mapped = mapToolResultToTemplate('get_schedule', scheduleEnvelope);
    expect(mapped.template).toBe('schedule_itinerary');
    const html = renderToolTemplate(mapped, { session_id: 's1', message_id: 'm1', live: false, identity: { native_identity: 'verified', status: 'complete' } });
    const plain = toPlainText(mapped);

    // Exact raw timestamps, units, versions, and untruncated notes in both HTML and plain text
    for (const target of [html, plain]) {
      expect(target).toContain('2026-11-26T09:30:00+08:00');
      expect(target).toContain('2026-11-26T11:15:00+08:00');
      expect(target).toContain('95 min');
      expect(target).toContain('40 min');
      expect(target).toContain('120 min');
      expect(target).toContain('v2');
      expect(target).toContain('locked_assignment_infeasible');
      expect(target).toContain(longNote);
    }

    // Google Calendar projection with drift & unverified recovery
    const gcalRead = {
      binding: { calendar_id: 'secondary@group.calendar.google.com' },
      events: {
        'event:ev_1': { summary: 'Advisor Meeting', start: { dateTime: '2026-11-26T14:00:00+00:00' }, end: { dateTime: '2026-11-26T15:00:00+00:00' }, status: 'confirmed', etag: '"etag-1"' },
      },
      drift: { 'event:ev_1': { reason: 'etag_changed' } },
      unknown: { 'day:t_2:2026-11-27': { at: '2026-11-25T10:00:00Z' } },
      pending: {},
      recovery: { status: 'unverified', quarantined: ['event:ev_q9'] },
    };
    const gcalMapped = mapToolResultToTemplate('ui26.calendar_projection', gcalRead);
    expect(gcalMapped.status).toBe('unknown');
    const gcalHtml = renderToolTemplate(gcalMapped);
    expect(gcalHtml).toContain('data-tone="unknown"');
    expect(gcalHtml).toContain('DRIFT');
    expect(gcalHtml).toContain('projection_unknown:day:t_2:2026-11-27');
    expect(gcalHtml).toContain('quarantined:event:ev_q9');
  });

  test('4. Family A · Tasks & Refusal Receipts preserve null estimates without inventing defaults and surface applied=false', () => {
    const tasksEnvelope = {
      tool: 'get_tasks',
      status: 'ok',
      as_of: '2026-11-25T12:00:00+00:00',
      data: {
        overdue: [
          {
            task_id: 'task_overdue_1',
            title: '提交伦理审查表',
            notes: '附导师签名 PDF 原件',
            due_at: '2026-11-24',
            due_kind: 'date',
            status: 'open',
            snoozed_until: null,
            origin: 'hermes',
            version: 4,
            estimate_minutes: null, // MUST NOT invent 30 min!
            kind: 'FIXED',
            earliest_start: null,
          },
        ],
        today: [
          {
            task_id: 'task_today_2',
            title: '回复合作方邮件',
            notes: null,
            due_at: '2026-11-25T15:30:00+00:00',
            due_kind: 'datetime',
            status: 'open',
            snoozed_until: null,
            origin: 'mail',
            version: 1,
            estimate_minutes: 25,
            kind: 'MOVABLE',
            earliest_start: '2026-11-25T13:00:00+00:00',
          },
        ],
        upcoming: [],
        undated: [],
        snoozed: [
          { task_id: 'task_snooze_3', title: '整理书签', snoozed_until: '2026-12-01T00:00:00+00:00' },
        ],
      },
    };

    const mapped = mapToolResultToTemplate('get_tasks', tasksEnvelope);
    expect(mapped.template).toBe('task_board');
    const html = renderToolTemplate(mapped);
    const plain = toPlainText(mapped);

    expect(html).toContain('2026-11-24');
    expect(html).toContain('(date)');
    expect(html).toContain('2026-11-25T15:30:00+00:00');
    expect(html).toContain('25 min');
    expect(html).not.toContain('30 min'); // Never fabricate default_estimate_minutes
    expect(html).toContain('2026-12-01T00:00:00+00:00');
    expect(plain).toContain('due=2026-11-24/date');
    expect(plain).toContain('estimate=25 min');

    // Command refusal receipt (`applied: false`, `reason: 'version_conflict'`)
    const refusalReceipt = {
      tool: 'complete_task',
      status: 'ok',
      as_of: '2026-11-25T12:01:00+00:00',
      data: {
        applied: false,
        reason: 'version_conflict',
        task: {
          task_id: 'task_overdue_1',
          title: '提交伦理审查表',
          status: 'open',
          version: 5,
          due_at: '2026-11-24',
          due_kind: 'date',
        },
      },
    };
    const refusalMapped = mapToolResultToTemplate('complete_task', refusalReceipt);
    expect(refusalMapped.status).toBe('not_applied');
    const refusalHtml = renderToolTemplate(refusalMapped);
    expect(refusalHtml).toContain('data-tpl-not-applied');
    expect(refusalHtml).toContain('applied=false');
    expect(refusalHtml).toContain('version_conflict');
    expect(toPlainText(refusalMapped)).toContain('receipt: applied=false (version_conflict)');
  });

  test('5. Family A · Inbox & Email Thread surfaces unavailable_count, remote_error, os_displayed=UNKNOWN, and untruncated email bodies', () => {
    const localInboxList = {
      items: [
        {
          notification_id: 'local-998877',
          channel_id: 'mimi-workspace',
          title: '审批待确认：财报导出',
          content: '需要你在当前工作区确认导出权限',
          created_at: '2026-11-25T11:20:00+00:00',
          read_at: null,
          status: 'local_available',
          delivered: false,
          remote_receipt_id: null,
          local_receipt: 'workspace_available',
          os_displayed: null,
          reference: { content_id: 'local-event:approval:42' },
        },
      ],
      unavailable_count: 3,
      remote_error: 'remote_unavailable',
    };

    const inboxMapped = mapToolResultToTemplate('mimi_inbox_features', localInboxList);
    expect(inboxMapped.template).toBe('inbox_digest');
    expect(inboxMapped.status).toBe('partial');
    const inboxHtml = renderToolTemplate(inboxMapped);
    expect(inboxHtml).toContain('unavailable_notifications:3');
    expect(inboxHtml).toContain('remote_unavailable');
    expect(inboxHtml).toContain('delivered=false');
    expect(inboxHtml).toContain('os_displayed=UNKNOWN');

    // Full Gmail thread with 2,500+ char body_text and explicit source budget flag
    const fullBody = 'Dear Committee,\n' + 'Line of exact financial & academic correspondence. '.repeat(60) + '\nBest regards, Alice';
    const threadEnvelope = {
      tool: 'get_email_thread',
      status: 'ok',
      as_of: '2026-11-25T12:05:00+00:00',
      coverage_gaps: ['bodies cut at 40000 characters in total'],
      data: {
        query: 'from:committee@cuhk.edu.hk',
        threads: [
          {
            thread_id: 'th_abcd1234',
            subject: 'Grant Review Schedule',
            message_count: 1,
            messages: [
              {
                message_id: 'msg_01',
                thread_id: 'th_abcd1234',
                from: 'Committee <committee@cuhk.edu.hk>',
                to: 'researcher@cuhk.edu.hk',
                cc: null,
                subject: 'Grant Review Schedule',
                sent_at: '2026-11-25T17:45:00+08:00',
                received_at: '2026-11-25T09:45:02+00:00',
                body_text: fullBody,
                body_truncated: true,
                attachments: ['schedule_v2.pdf'],
              },
            ],
          },
        ],
      },
    };

    const threadMapped = mapToolResultToTemplate('get_email_thread', threadEnvelope);
    const threadHtml = renderToolTemplate(threadMapped);
    const threadPlain = toPlainText(threadMapped);
    expect(threadHtml).toContain(escapeHTML(fullBody));
    expect(threadPlain).toContain(fullBody);
    expect(threadHtml).toContain('body_truncated=true');
    expect(threadHtml).toContain('schedule_v2.pdf');
    expect(threadHtml).toContain('bodies cut at 40000 characters in total');
  });

  test('6. Family B · Enterprise Finance preserves 28-digit Decimal strings, null->UNKNOWN (never 0), NONE/ratio units, and unverified cell locators', () => {
    const highPrecisionDecimal = '12345678901234567890.12345678';
    const lineagePayload = {
      version: 'c-f/1.0',
      outcome: 'success',
      reason: null,
      payload: {
        result: {
          value: highPrecisionDecimal,
          currency: 'HKD',
          unit: 'million',
          period: 'FY2025',
        },
        inputs: [
          {
            fact_ref: 'rev_core',
            fact: { value: '10000000000000000000.12345678', currency: 'HKD', unit: 'million', period: 'FY2025' },
            cell: { document_id: 'upload-11aa', revision: 'rev-7', page: 12, table: 2, row: 4, column: 3, text: '10,000,000,000,000,000,000.12345678', verification_status: 'unverified' },
          },
          {
            fact_ref: 'rev_other',
            fact: { value: '2345678901234567890.00000000', currency: 'HKD', unit: 'million', period: 'FY2025' },
            cell: { document_id: 'upload-11aa', revision: 'rev-7', page: 12, table: 2, row: 5, column: 3, text: '2,345,678,901,234,567,890.00000000', verification_status: 'unverified' },
          },
        ],
        formula: { operation: 'add', operands: [0, 1] },
        rounding: { precision: 28, mode: 'ROUND_HALF_EVEN', emin: -999999, emax: 999999 },
      },
    };

    const mapped = mapToolResultToTemplate('calculate_with_lineage', lineagePayload);
    expect(mapped.template).toBe('finance_metrics');
    const html = renderToolTemplate(mapped);
    const plain = toPlainText(mapped);

    // Exact 28-digit string preserved without float loss
    expect(html).toContain(highPrecisionDecimal);
    expect(plain).toContain(highPrecisionDecimal);
    expect(html).toContain('currency=HKD · unit=million');
    expect(html).toContain('prec=28, ROUND_HALF_EVEN');
    expect(html).toContain('upload-11aa@rev-7 p12·t2·r4·c3');
    expect(html).toContain('unverified');

    // Null value in division -> explicit UNKNOWN, currency=NONE, unit=ratio (never 0!)
    const missingRatio = {
      version: 'c-f/1.0',
      outcome: 'success',
      reason: null,
      payload: {
        result: { value: null, currency: 'NONE', unit: 'ratio', period: 'FY2025' },
        inputs: [],
        formula: { operation: 'divide', operands: [0, 1] },
        rounding: { precision: 28, mode: 'ROUND_HALF_EVEN' },
      },
    };
    const missingMapped = mapToolResultToTemplate('enterprise_finance', missingRatio);
    expect(missingMapped.status).toBe('unknown');
    const missingHtml = renderToolTemplate(missingMapped);
    expect(missingHtml).toContain('data-fact-unknown="true"');
    expect(missingHtml).toContain('<strong class="gu-tpl-stat-value">UNKNOWN</strong>');
    expect(missingHtml).toContain('currency=NONE · unit=ratio');
    expect(toPlainText(missingMapped)).toContain('UNKNOWN | currency=NONE | unit=ratio | period=FY2025');
  });

  test('7. Family B · Compute Table & AI Cost Ledger separates known, estimated, and UNKNOWN cost calls without zeroing', () => {
    const costEnvelope = {
      tool: 'get_ai_cost',
      status: 'ok',
      as_of: '2026-11-25T12:00:00+00:00',
      coverage_gaps: ['3 of 15 calls in range have unknown cost (missing price table entry or token counts)'],
      data: {
        since: '2026-11-25T00:00:00+00:00',
        until: '2026-11-25T12:00:00+00:00',
        group_by: 'provider',
        call_count: 15,
        known_cost_usd: 0.1425,
        estimated_cost_usd: 0.019,
        unknown_cost_calls: 3,
        groups: [
          { key: 'deepseek', call_count: 12, known_cost_usd: 0.1425, estimated_cost_usd: 0.019, unknown_cost_calls: 0 },
          { key: null, call_count: 3, known_cost_usd: 0, estimated_cost_usd: 0, unknown_cost_calls: 3 },
        ],
      },
    };

    const mapped = mapToolResultToTemplate('get_ai_cost', costEnvelope);
    expect(mapped.template).toBe('compute_table');
    const html = renderToolTemplate(mapped);
    const plain = toPlainText(mapped);

    expect(html).toContain('0.1425 USD');
    expect(html).toContain('0.019 USD');
    expect(html).toContain('3 (UNKNOWN)');
    expect(html).toContain('data-cell-unknown="true"');
    expect(plain).toContain('| UNKNOWN | 3 | 0 USD | 0 USD | 3 (UNKNOWN) |');

    // Never-used ledger (`ledger_ever_used: false`, `status: 'unknown'`) -> spend is UNKNOWN, never 0 USD
    const unusedLedger = {
      status: 'unknown',
      data: {
        ledger_ever_used: false,
        call_count: 0,
        cost_usd: 0,
        unknown_cost_calls: 0,
      },
      gaps: ['usage ledger has never recorded a call'],
    };
    const unusedMapped = mapToolResultToTemplate('get_ai_cost', unusedLedger);
    const unusedHtml = renderToolTemplate(unusedMapped);
    expect(unusedHtml).toContain('UNKNOWN USD');
    expect(unusedHtml).not.toContain('>0 USD<');
  });

  test('8. Family B · GitHub Check Summary reuses W09 renderGithubCard primitive and enforces scoped W06/W08 ref verification', () => {
    const githubCheckPayload = {
      status: 'partial',
      observed_at: '2026-11-25T11:58:00Z',
      kind: 'pr',
      repo: 'mor765504-gif/Mimi-Superagent',
      number: 23,
      title: 'Promote VNext15 paired candidate',
      branch: 'rc-20261124',
      base_branch: 'main',
      head_sha: '176dd86e99aa',
      conclusion: 'failure',
      url: 'https://github.com/mor765504-gif/Mimi-Superagent/pull/23',
      source_ref: 'src:abcdef123456',
      image_ref: 'img:987654fedcba',
      summary: '4 checks passed, 1hosted check failed on socket bind.',
      coverage_gaps: ['search_coverage_incomplete'],
      checks: [
        { name: 'engineering / macOS', status: 'completed', conclusion: 'success', duration: '2m 14s', url: 'https://github.com/mor765504-gif/Mimi-Superagent/runs/1', required: true },
        { name: 'installed / sandbox', status: 'completed', conclusion: 'failure', duration: '48s', started_at: '2026-11-25T11:55:00Z', completed_at: '2026-11-25T11:55:48Z', summary: 'PermissionError: AF_UNIX bind', required: true },
      ],
    };

    const mapped = mapToolResultToTemplate('github_check', githubCheckPayload);
    expect(mapped.template).toBe('github_check_summary');
    expect(mapped.actions.length).toBe(1); // inspect_failed_checks

    // Case 1: W09 `renderGithubCard` leaf injected -> verify primitive delegation!
    const w09Calls = [];
    const ctxWithW09 = {
      session_id: 'sess_1',
      message_id: 'msg_1',
      resolveRef(ref, scope) {
        if (scope.session_id !== 'sess_1') return null;
        if (ref === 'src:abcdef123456') {
          return { status: 'active', session_id: 'sess_1', source_url: 'https://github.com/mor765504-gif/Mimi-Superagent/pull/23', title: 'PR #23' };
        }
        if (ref === 'img:987654fedcba') {
          return { status: 'active', session_id: 'sess_1', image_url: 'https://example.com/pr23.png', thumbnail_url: 'https://example.com/pr23-thumb.png', title: 'PR Check Screenshot' };
        }
        return null;
      },
      leaves: {
        artifacts: {
          renderGithubCard(cardProps) {
            w09Calls.push(cardProps);
            return `<div class="w09-injected-gh-card" data-repo="${cardProps.repo}" data-num="${cardProps.number}">${cardProps.title}</div>`;
          },
        },
      },
    };

    const htmlWithW09 = renderToolTemplate(mapped, ctxWithW09);
    expect(w09Calls.length).toBe(1);
    expect(w09Calls[0].repo).toBe('mor765504-gif/Mimi-Superagent');
    expect(w09Calls[0].number).toBe('23');
    expect(w09Calls[0].source_ref).toBe('src:abcdef123456');
    expect(w09Calls[0].image_ref).toBe('img:987654fedcba');
    expect(htmlWithW09).toContain('class="w09-injected-gh-card"');
    expect(htmlWithW09).toContain('PermissionError: AF_UNIX bind');
    expect(htmlWithW09).toContain('search_coverage_incomplete');

    // Case 2: Standalone built-in fallback with cross-scope / unverified refs -> NEVER renders <img> or verified attributes!
    const crossScopeCtx = {
      session_id: 'sess_2',
      message_id: 'msg_9',
      resolveRef(ref) {
        // Bound to sess_1, NOT sess_2 -> scope mismatch!
        return { status: 'active', session_id: 'sess_1', image_url: 'https://example.com/secret.png', source_url: 'https://github.com/org/repo' };
      },
    };
    const unverifiedHtml = renderToolTemplate(mapped, crossScopeCtx);
    expect(unverifiedHtml).toContain('data-source-verified="false"');
    expect(unverifiedHtml).toContain('data-image-verified="false"');
    expect(unverifiedHtml).not.toContain('<img ');
    expect(unverifiedHtml).toContain('UNVERIFIED');
  });

  test('9. <ToolCard> JSON string attribute coercion and XSS / unsafe URL sanitization', () => {
    const rawToolCardProps = {
      template: 'calendar', // alias -> schedule_itinerary
      title: '<script>alert("xss")</script>日程',
      status: 'ok',
      ref: 'src:badref000000',
      data: JSON.stringify({
        commitments: [
          {
            event_id: 'e1"><img src=x onerror=alert(1)>',
            title: '<b onmouseover="evil()">组会</b>',
            starts_at: '2026-11-26T10:00:00+08:00',
            ends_at: '2026-11-26T11:00:00+08:00',
            kind: 'FIXED',
            status: 'confirmed',
          },
        ],
      }),
      action: '请帮我检查明天的组会准备材料',
    };

    const html = renderToolTemplate(rawToolCardProps, { session_id: 's1', message_id: 'm1', live: false, identity: { native_identity: 'verified', status: 'complete' } });
    expect(html).toContain('data-template="schedule_itinerary"');
    expect(html).toContain('data-session-id="s1"');
    expect(html).toContain('data-message-id="m1"');
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('<img ');
    expect(html).not.toContain('<b onmouseover=');
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
    expect(html).toContain('&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;');
    expect(html).toContain('data-ref-status="unverified"');
    expect(html).toContain('data-turn="请帮我检查明天的组会准备材料"');

    // URL sanitizer strictly blocks javascript:, data:, file:, //
    expect(sanitizeTemplateUrl('javascript:alert(1)')).toBeNull();
    expect(sanitizeTemplateUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(sanitizeTemplateUrl('file:///etc/passwd')).toBeNull();
    expect(sanitizeTemplateUrl('//evil.example.com/x')).toBeNull();
    expect(sanitizeTemplateUrl('https://github.com/mor765504-gif/Mimi-Superagent')).toBe('https://github.com/mor765504-gif/Mimi-Superagent');
  });

  test('10. Follow-up actions enforce streaming disabled gate, U14 actionKind compatibility, confirmation gate, and SEAM-V16 events', async () => {
    const taskResult = {
      tool: 'get_tasks',
      status: 'ok',
      data: {
        overdue: [{ task_id: 't_1', title: '补交报销单', due_at: '2026-11-20', due_kind: 'date', status: 'open', version: 2 }],
        today: [],
        upcoming: [],
        undated: [],
        snoozed: [],
      },
    };
    const mapped = mapToolResultToTemplate('get_tasks', taskResult);

    // (a) Streaming / unverified message -> action buttons MUST be disabled
    const streamingHtml = renderToolTemplate(mapped, {
      session_id: 's1',
      message_id: 'm1',
      live: true,
    });
    expect(streamingHtml).toMatch(/<button[^>]*data-tpl-act="turn"[^>]*disabled>/);

    // (b) When native U14 `ctx.acts` map is supplied, registered actions pass U14 `actionKind()`
    const acts = {};
    const readyHtml = renderToolTemplate(mapped, {
      mid: 'm1',
      key: 'k.0',
      renderKey: 'm1:k.0',
      live: false,
      acts,
      identity: {
        session_id: 's1',
        message_id: 'm1',
        block_id: 'ui_0',
        state_revision: 3,
        content_generation: 1,
        native_identity: 'verified',
        status: 'complete',
      },
    });
    expect(readyHtml).toContain('data-act="gu-btn"');
    expect(Object.keys(acts).length).toBe(1);
    for (const act of Object.values(acts)) {
      expect(actionKind(act)).toBe('turn');
    }

    // (c) Delegated `bindTemplateActions` enforces confirmation gate & emits SEAM-V16 S3 events
    const { root, makeButton } = createDelegatedHarness();
    const emitted = [];
    const submittedTurns = [];
    let allowConfirm = false;

    const unbind = bindTemplateActions(root, {
      emit(name, detail) {
        emitted.push({ name, detail });
      },
      async confirmAction(detail) {
        return allowConfirm && detail.confirm_required === true;
      },
      async onAction(detail) {
        submittedTurns.push(detail);
        return { status: 'accepted', session_id: detail.session_id, action_id: detail.action_id };
      },
    });

    const confirmBtn = makeButton({
      dataset: {
        tplAct: 'turn',
        actionId: 'review_overdue',
        turn: mapped.actions[0].turn,
        confirmRequired: 'true',
        entity: mapped.title,
        ref: 'src:112233445566',
        sessionId: 's1',
        messageId: 'm1',
      },
    });

    // User declines confirmation -> cancelled, onAction NOT invoked
    await root.click(confirmBtn);
    expect(submittedTurns.length).toBe(0);
    expect(emitted.some(e => e.name === 'mimi:template-action-cancelled')).toBe(true);

    // User approves confirmation -> routed to onAction and receipt emitted
    allowConfirm = true;
    await root.click(confirmBtn);
    expect(submittedTurns.length).toBe(1);
    expect(submittedTurns[0].prompt_hint).toContain('补交报销单');
    expect(submittedTurns[0].selected_refs).toEqual(['src:112233445566']);
    expect(emitted.some(e => e.name === 'genui:action-receipt' && e.detail.status === 'accepted')).toBe(true);

    // Without custom `onAction`, emits SEAM-V16 S3 `mimi:evidence-followup` + `mimi:sources-open` + `mimi:media-open`
    const s3Events = [];
    const { root: root2, makeButton: makeBtn2 } = createDelegatedHarness();
    const unbind2 = bindTemplateActions(root2, {
      emit(name, detail) {
        s3Events.push({ name, detail });
      },
    });

    const followupBtn = makeBtn2({
      dataset: {
        tplAct: 'turn',
        actionId: 'inspect_failed_checks',
        turn: '请排查失败检查项',
        confirmRequired: 'false',
        entity: 'PR #23',
        ref: 'src:abcdef123456',
        sessionId: 's1',
        messageId: 'm2',
      },
    });
    await root2.click(followupBtn);
    expect(s3Events.find(e => e.name === 'mimi:evidence-followup')?.detail).toMatchObject({
      prompt_hint: '请排查失败检查项',
      selected_refs: ['src:abcdef123456'],
      entity: 'PR #23',
      session_id: 's1',
      message_id: 'm2',
    });

    const sourceBtn = makeBtn2({
      attrs: { 'data-mimi-sources-open': 'true' },
      dataset: { ref: 'src:abcdef123456', sessionId: 's1', messageId: 'm2' },
    });
    await root2.click(sourceBtn);
    expect(s3Events.find(e => e.name === 'mimi:sources-open')?.detail).toEqual({
      refs: ['src:abcdef123456'],
      focus_ref: 'src:abcdef123456',
      session_id: 's1',
      message_id: 'm2',
    });

    unbind();
    unbind2();
  });

  test('11. CSS & NOTICE hygiene: scoped classes, dark/OLED themes, 390/520px responsive, reduced-motion, zero !important', () => {
    const css = fs.readFileSync(path.join(TEMPLATES_DIR, 'templates.css'), 'utf8');
    const notice = fs.readFileSync(path.join(TEMPLATES_DIR, 'NOTICE.md'), 'utf8');

    expect(css).toContain('.gu-tool-card');
    expect(css).toContain('data-theme="dark"');
    expect(css).toContain('data-theme="oled"');
    expect(css).toContain('@media (max-width: 520px)');
    expect(css).toContain('@media (max-width: 390px)');
    expect(css).toContain('@media (prefers-reduced-motion: reduce)');
    const strippedCss = css.replace(/\/\*[\s\S]*?\*\//g, '');
    expect(strippedCss).not.toContain('!important');
    expect(strippedCss).not.toContain('text-overflow: ellipsis');

    expect(notice).toContain('assistant-ui/tool-ui');
    expect(notice).toContain('0` lines copied');
  });

  test('12. Additional wired contracts: github.py read_file/search_repositories, get_inbox mail+drive, get_system_overview, and mimi_tasks projection', () => {
    // adapters/public_research/github.py read_file
    const ghFileResult = {
      status: 'ok',
      metadata: { full_name: 'assistant-ui/tool-ui', description: 'Tool UI primitives', private: false, default_branch: 'main', updated_at: '2026-11-20T00:00:00Z' },
      files: [{ path: 'README.md', ref: 'main', blob_sha: 'deadbeefcafebabe00112233445566778899aabb', text: '# Tool UI\nFull file contents preserved verbatim.' }],
      sources: [{ url: 'https://api.github.com/repos/assistant-ui/tool-ui/contents/README.md?ref=main' }],
      coverage_gaps: ['only_requested_file_read'],
    };
    const ghMapped = mapToolResultToTemplate('read_file', ghFileResult);
    expect(ghMapped.template).toBe('github_check_summary');
    const ghHtml = renderToolTemplate(ghMapped);
    const ghPlain = toPlainText(ghMapped);
    expect(ghHtml).toContain('deadbeefcafebabe00112233445566778899aabb');
    expect(ghHtml).toContain('# Tool UI\nFull file contents preserved verbatim.');
    expect(ghPlain).toContain('only_requested_file_read');

    // Core get_inbox (`mail.confirm` + `drive.items`)
    const coreInbox = {
      tool: 'get_inbox',
      status: 'ok',
      as_of: '2026-11-25T12:00:00+00:00',
      data: {
        mail: {
          status: 'ok',
          notices: [{ kind: 'change', title: 'Venue moved to LT2', course: 'CSCI3100', when: '2026-11-27T09:30:00+08:00', evidence: 'Lecture moved to LT2.' }],
          confirm: [{ kind: 'confirm', title: 'Optional Workshop', course: 'ENGG1110', when: '2026-11-28T14:00:00+08:00', evidence: 'Workshop for Group B students.', subject: 'ENGG1110 Notice', mail_id: 'gmail:m99' }],
          unread: [{ from: 'Registrar', subject: 'Term 1 Exam Seat', snippet: 'Your seat number is 42.', at: '2026-11-25T08:00:00+00:00', important: true }],
          unread_more: 2,
          bulk_unread: 11,
          no_reply: [{ to: 'Prof. Chan', subject: 'Thesis Draft', last_at: '2026-11-21T10:00:00+00:00' }],
          no_reply_more: 0,
          gaps: [],
        },
        drive: {
          status: 'ok',
          items: [{ name: 'Budget_FY26.xlsx', link: 'https://docs.google.com/spreadsheets/d/123', by: 'Finance Office', at: '2026-11-25T07:30:00+00:00', newly_shared: true }],
          more: 0,
          gaps: [],
        },
      },
    };
    const coreInboxMapped = mapToolResultToTemplate('get_inbox', coreInbox);
    const coreInboxHtml = renderToolTemplate(coreInboxMapped);
    expect(coreInboxHtml).toContain('Optional Workshop');
    expect(coreInboxHtml).toContain('Venue moved to LT2');
    expect(coreInboxHtml).toContain('Budget_FY26.xlsx');
    expect(coreInboxHtml).toContain('newly_shared');
    expect(coreInboxMapped.actions.length).toBe(2);

    // Core get_system_overview
    const sysOverview = {
      tool: 'get_system_overview',
      status: 'ok',
      as_of: '2026-11-25T12:00:00+00:00',
      data: {
        parent_color: 'yellow',
        pending_counts: { actions: 2 },
        sources: {
          moodle: { color: 'yellow', reason_code: 'stale_poll', latest_data_at: '2026-11-24T22:00:00+00:00' },
        },
      },
    };
    const sysMapped = mapToolResultToTemplate('get_system_overview', sysOverview);
    expect(sysMapped.template).toBe('compute_table');
    expect(renderToolTemplate(sysMapped)).toContain('stale_poll');

    // mimi_tasks projected read
    const taskTracking = {
      as_of: '2026-11-25T12:00:00+00:00',
      waiting_groups: {},
      items: [
        { id: 'subscription:rem_1', domain: 'subscription', original_id: 'rem_1', title: 'iCloud+ 续费提醒', done: false, version: 1, renewal_at: '2026-12-05', updated_at: '2026-11-20T00:00:00Z', record: { version: 1, status: 'active' } },
      ],
    };
    const trackingMapped = mapToolResultToTemplate('mimi_tasks', taskTracking);
    expect(trackingMapped.template).toBe('task_board');
    expect(renderToolTemplate(trackingMapped)).toContain('iCloud+ 续费提醒');
  });
});
