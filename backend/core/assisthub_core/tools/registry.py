"""Named tool registry hosted by Core (interface frozen by controller; body owned by Lane B).

Core's `tool` op calls call_tool(name, args, ctx) and returns its result, which
must pass contracts.validate_tool_response. `name` is already checked against
contracts.NAMED_TOOLS by the server.

ctx attributes:
  ctx.reader()  -> read-only sqlite3.Connection to the Core DB (caller closes it)
  ctx.now()     -> tz-aware UTC datetime
  ctx.env       -> mapping of registered config keys (contracts.CONFIG_KEYS)
  ctx.owner_ref / ctx.scope -> authenticated host context binding; never tool args
  ctx.memory(operation, args) -> host-bound guarded Context execution; no reader fallback
"""
import json
from contextvars import ContextVar
_brief_selection = ContextVar("brief_selection", default=None)
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..contracts import ContractError, NAMED_TOOLS, make_tool_response
from .. import brief_revision
from ..usage.query import get_ai_cost as _get_ai_cost
from .attendance import CoreAttendance, LegacyAttendanceAPI, get_attendance as _get_attendance
from .. import tasks as _tasks
from .. import actions as _actions
from .. import events as _events
from .. import waiting as _waiting
from .. import context as _context
from .. import cases as _cases
from .. import projections as _projections
from . import moodle_gateway as _moodle_gateway
from ..subscriptions import service as _subscriptions
from .email_thread import ReadOnlyGmail, get_email_thread as _get_email_thread
from .moodle_assignments import get_moodle_assignments as _get_moodle_assignments
from .brief import drive_section, get_brief as _get_brief, local_day_bounds, mail_section
from .source_health import build_source_health
from .system_overview import get_system_overview as _get_system_overview

# Tools this build of Core can actually answer, as opposed to
# contracts.NAMED_TOOLS which also lists tools well beyond current scope
# (record_task, stage_action, ...). get_system_overview's "tools" field
# reports this set, not a static Hermes-exposed subset.
COMMAND_TOOLS = ("reopen_task", "manage_event_tracking", "record_case", "update_case", "manage_subscription_reminder", "record_subscription", "record_subscription_observation", "record_task", "complete_task", "snooze", "reschedule_task",
                 "record_waiting", "update_waiting",
                 "record_event", "confirm_event", "cancel_event", "plan_schedule", "move_day_plan",
                 "stage_action", "approve_action", "execute_approved_action", "cancel_action",
                 "sync_source_tasks", "sync_source_events", "update_task",
                 "sync_timetable", "sync_email_items", "upsert_context", "close_context", "withdraw_context", "reconcile_mail")
IMPLEMENTED_TOOLS = ("get_task_tracking", "get_subscriptions", "get_source_health", "get_system_overview", "get_ai_cost", "get_attendance", "get_brief",
                     "get_tasks", "get_waiting", "get_schedule", "get_actions", "get_inbox", "get_context",
                     "get_email_thread", "get_moodle_assignments", "get_cases") + COMMAND_TOOLS + _moodle_gateway.TOOL_NAMES


class ToolContext:
    """``command(name, args, now)`` runs a task command through the single writer; only
    Core's server provides it, so read-only callers (tests, fixtures) cannot write."""

    def __init__(self, reader, env, now=None, command=None, *, owner_ref="legacy", scope="shared", moodle_gateway=None, memory=None, authority=None, binding_ref=None):
        self.authority, self.binding_ref = authority, binding_ref
        self.reader = reader
        self.env = env
        self.now = now or (lambda: datetime.now(timezone.utc))
        from ..store import Store
        from .authority import GuardedWriter
        if isinstance(getattr(command, '__self__', None), Store) and authority is not None:
            command = GuardedWriter(command.__self__, authority, binding_ref)
        self.command = command
        self.owner_ref = owner_ref
        self.scope = scope
        service = getattr(memory, '_memory_service', None)
        if service is not None and authority is not None:
            memory = service.bound_port(owner_ref=owner_ref, scope=scope,
                invocation_authority=authority, binding_ref=binding_ref)
        self.memory = memory
        self.moodle_gateway = moodle_gateway


def _component_health_rows(conn):
    """component_health (schema v2): component_id, source, health, reason_code,
    summary, observed_at, reported_at -- source is NULL for infra components."""
    cur = conn.execute(
        "SELECT component_id, source, health, reason_code, summary, observed_at "
        "FROM component_health"
    )
    return [dict(row) for row in cur.fetchall()]


def _urllib_http_get(url, headers, timeout_s):
    """Real transport for LegacyAttendanceAPI. A connection failure raises (network_error);
    an HTTP error status is returned as data, matching the provider contract."""
    try:
        with urlopen(Request(url, headers=headers), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc


def _attendance_provider(env):
    """LegacyAttendanceAPI when ASSISTHUB_LEGACY_API_BASE is configured (via ctx.env, never
    os.environ directly), else the CoreAttendance stub -- never silently calls a network
    endpoint that was not explicitly configured."""
    base_url = (env or {}).get("ASSISTHUB_LEGACY_API_BASE")
    if not base_url:
        return CoreAttendance()
    return LegacyAttendanceAPI(base_url, (env or {}).get("ASSISTHUB_LEGACY_API_TOKEN", ""), _urllib_http_get)


def _start_of_today_utc(now):
    return now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _dispatch_get_source_health(args, ctx):
    conn = ctx.reader()
    try:
        rows = _component_health_rows(conn)
    finally:
        conn.close()
    return build_source_health(lambda: rows, now=ctx.now())


def _source_data_times(conn):
    """Latest ingest per source. Duplicates are never stored, so this is when Core last
    received new or changed data from that source -- not when a probe last looked."""
    cur = conn.execute("SELECT source, MAX(ingested_at) FROM source_events GROUP BY source")
    return {source: latest for source, latest in cur.fetchall()}


def _dispatch_get_system_overview(args, ctx):
    conn = ctx.reader()
    try:
        rows = _component_health_rows(conn)
        data_times = _source_data_times(conn)
    finally:
        conn.close()
    result = _get_system_overview(lambda: rows, ctx.authority.tool_names(ctx.binding_ref, IMPLEMENTED_TOOLS), now=ctx.now(), data_times=data_times)
    result['data']['capabilities'] = {'moodle_gateway': (ctx.moodle_gateway is not None and any(
        n in ctx.authority.tool_names(ctx.binding_ref, IMPLEMENTED_TOOLS) for n in _moodle_gateway.TOOL_NAMES))}
    for name in _moodle_gateway.TOOL_NAMES:
        result['data'].setdefault('tools', {})[name] = (ctx.moodle_gateway is not None and name in ctx.authority.tool_names(ctx.binding_ref, IMPLEMENTED_TOOLS))
    return result


def _dispatch_get_ai_cost(args, ctx):
    args = args or {}
    now = ctx.now()
    since = args.get("since") or _start_of_today_utc(now).isoformat()
    until = args.get("until") or now.isoformat()
    conn = ctx.reader()
    try:
        return _get_ai_cost(conn, since, until, group_by=args.get("group_by"))
    finally:
        conn.close()


def _dispatch_get_attendance(args, ctx):
    args = args or {}
    provider = _attendance_provider(ctx.env)
    return _get_attendance(provider, now=ctx.now(), week=args.get("week"))


def _open_tasks(ctx, now):
    conn = ctx.reader()
    try:
        return _tasks.open_tasks(conn, now)
    finally:
        conn.close()


def _dispatch_get_tasks(args, ctx):
    now = ctx.now()
    groups = _open_tasks(ctx, now)
    visible = sum(len(groups[k]) for k in ("overdue", "today", "upcoming", "undated"))
    return make_tool_response("get_tasks", "ok" if visible or groups["snoozed"] else "empty", now.isoformat(),
                              data=groups, freshness_s=0,
                              pending_count=len(groups["overdue"]) + len(groups["today"]))


def _open_waiting(ctx, now):
    conn = ctx.reader()
    try:
        return _waiting.open_waiting(conn, now)
    finally:
        conn.close()


def _dispatch_get_waiting(args, ctx):
    now = ctx.now()
    groups = _open_waiting(ctx, now)
    total = sum(len(v) for v in groups.values())
    return make_tool_response("get_waiting", "ok" if total else "empty", now.isoformat(), data=groups,
                              freshness_s=0, pending_count=len(groups["overdue"]) + len(groups["needs_more"]))


def _schedule(ctx, now, days=2):
    conn = ctx.reader()
    try:
        return _events.get_schedule(conn, now, days)
    finally:
        conn.close()


def _dispatch_get_schedule(args, ctx):
    now = ctx.now()
    days = int((args or {}).get("days") or 2)
    data = _schedule(ctx, now, days)
    has = bool(data["commitments"] or data["day_plans"] or data["unfinished_yesterday"])
    return make_tool_response("get_schedule", "ok" if has or data["unplaced"] else "empty", now.isoformat(),
                              data=data, freshness_s=0, pending_count=len(data["unplaced"]))


def _dispatch_get_actions(args, ctx):
    now = ctx.now()
    conn = ctx.reader()
    try:
        data = _actions.get_actions(conn, now, bool((args or {}).get("include_closed")))
    finally:
        conn.close()
    total = sum(len(v) for v in data.values())
    return make_tool_response("get_actions", "ok" if total else "empty", now.isoformat(), data=data,
                              freshness_s=0, pending_count=len(data["waiting_for_you"]))


def _dispatch_get_context(args, ctx):
    now = ctx.now()
    if ctx.memory is None:
        return make_tool_response('get_context', 'unavailable', now.isoformat(),
                                  error='memory_current_authority_unavailable')
    rows = ctx.memory('get_context', args or {})
    return make_tool_response("get_context", "ok" if rows else "empty", now.isoformat(),
                              data={"items": rows}, freshness_s=0)


def _dispatch_get_cases(args, ctx):
    args = args or {}
    if set(args) - {"include_closed"}:
        raise ContractError("get_cases fields mismatch")
    if "include_closed" in args and type(args["include_closed"]) is not bool:
        raise ContractError("include_closed must be boolean")
    now = ctx.now()
    conn = ctx.reader()
    try:
        rows = _cases.get_cases(conn, args.get("include_closed", False),
                                owner_ref=ctx.owner_ref, scope=ctx.scope)
    finally:
        conn.close()
    return make_tool_response("get_cases", "ok" if rows else "empty", now.isoformat(),
                              data={"items": rows}, freshness_s=0)


def _command_dispatcher(name):
    def dispatch(args, ctx):
        if name not in NAMED_TOOLS:
            raise ContractError("unregistered tool %r" % name)
        now = ctx.now()
        if name in _context.COMMANDS:
            if ctx.memory is None:
                return make_tool_response(name, 'unavailable', now.isoformat(),
                                          error='memory_current_authority_unavailable')
            from .authority import AuthorityDenied
            if (getattr(ctx.memory, 'invocation_authority', None) is not ctx.authority or
                    getattr(ctx.memory, 'binding_ref', None) != ctx.binding_ref):
                raise AuthorityDenied('guarded_memory_writer_required')
            receipt = ctx.memory(name, args or {})
            return make_tool_response(name, 'ok', now.isoformat(), data=receipt, freshness_s=0)
        if ctx.command is None:
            return make_tool_response(name, "unavailable", now.isoformat(), error="no_writer_in_this_context")
        from .authority import GuardedWriter, AuthorityDenied
        if type(ctx.command) is not GuardedWriter or ctx.command.authority is not ctx.authority or ctx.command.reference != ctx.binding_ref:
            raise AuthorityDenied('guarded_writer_required')
        try:
            if name in _cases.COMMANDS:
                ctx.authority.require_tool(ctx.binding_ref, name)
                receipt = ctx.command(name, args or {}, now, owner_ref=ctx.owner_ref, scope=ctx.scope)
            else:
                ctx.authority.require_tool(ctx.binding_ref, name)
                receipt = ctx.command(name, args or {}, now)
        except _tasks.TaskInputError as exc:
            return make_tool_response(name, "unavailable", now.isoformat(), error="bad_request: %s" % exc)
        return make_tool_response(name, "ok", now.isoformat(), data=receipt, freshness_s=0)
    return dispatch


def _latest_moodle_assignments(conn):
    """Latest version of each Moodle assignment: (payload dict, occurred_at)."""
    return [(json.loads(r['payload_json']), r['occurred_at'])
            for r in _projections.latest_source_events(conn, 'moodle', 'assignment')]


GOOGLE_KINDS = (("gmail", "email"), ("gmail", "sent_thread"), ("gmail", "email_extract"), ("drive", "file"))


def _latest_google_rows(ctx):
    """{kind: [(payload, occurred_at)]}, latest version per key, for the Gmail and Drive readers."""
    conn = ctx.reader()
    try:
        rows = {}
        for source, kind in GOOGLE_KINDS:
            rows[kind] = [(dict(json.loads(r['payload_json']), _mail_id=r['idempotency_key']), r['occurred_at'])
                          for r in _projections.latest_source_events(conn, source, kind)]
        return rows
    finally:
        conn.close()


def _dispatch_get_inbox(args, ctx):
    """Unread mail, threads waiting for a reply, and Drive files others changed. Read-only:
    it reports what the Gmail/Drive readers stored; it never opens or answers mail."""
    now = ctx.now()
    hours = int((args or {}).get("hours") or 48)
    rows = _latest_google_rows(ctx)
    data = {"mail": mail_section(rows["email"], rows["sent_thread"], now, window=timedelta(hours=hours),
                                 extract_rows=rows["email_extract"]),
            "drive": drive_section(rows["file"], now, window=timedelta(hours=hours))}
    gaps = ["%s: %s" % (k, g) for k, v in data.items() for g in v.get("gaps") or []]
    has = any(v["status"] == "ok" for v in data.values())
    status = "unknown" if gaps else ("ok" if has else "empty")
    return make_tool_response("get_inbox", status, now.isoformat(), data=data, coverage_gaps=gaps,
                              pending_count=len(data["mail"].get("unread") or []))


def _safe(fn):
    """A brief input that fails becomes None -> its section is 'unavailable'."""
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one broken input must not sink the whole brief
        return None


def _partial_brief(ctx, authorized):
    # Each provider is gated before opening its own reader. No mixed canonical
    # snapshot is loaded for this path; existing pure section builders are reused.
    from . import brief
    now = ctx.now()
    def read(name, args=None):
        if name not in authorized: return None
        response = call_tool(name, args or {}, ctx)
        return response if response['status'] != 'unavailable' else None
    tasks = read('get_tasks'); waiting = read('get_waiting'); schedule = read('get_schedule', {'days':1})
    actions = read('get_actions'); attendance = read('get_attendance')
    overview = read('get_system_overview')
    start, _ = local_day_bounds(now)
    cost = read('get_ai_cost', {'since':(start-timedelta(days=1)).isoformat(),'until':start.isoformat()})
    overrides = {}
    def unavailable(section, permission):
        overrides[section] = dict(status='unavailable', items=[], error='current_permission_required',
                                 gaps=[section+': current '+permission+' permission unavailable'])
    for section, permission in {'tasks':'get_tasks','waiting':'get_waiting','schedule':'get_schedule',
            'actions':'get_actions','attendance':'get_attendance','system':'get_system_overview',
            'ai_cost':'get_ai_cost'}.items():
        if permission not in authorized: unavailable(section, permission)
    # Canonical interpretation is a mixed source snapshot; do not load it under
    # a partial source grant. Office uses its existing scoped inbox provider.
    inbox = read('get_inbox')
    for section in ('mail','drive'):
        if inbox is not None: overrides[section] = inbox['data'][section]
        else: unavailable(section, 'get_inbox')
    unavailable('interpretation', 'mixed-source interpretation')
    if 'get_moodle_assignments' not in authorized: unavailable('deadlines', 'get_moodle_assignments')
    else:
        overrides['deadlines'] = dict(status='unknown', items=[], gaps=['deadlines: canonical projection unavailable in partial snapshot'])
    return brief.get_brief(now, None, attendance, overview, cost,
        task_groups=tasks['data'] if tasks else None,
        waiting_groups=waiting['data'] if waiting else None,
        schedule=schedule['data'] if schedule else None, actions=actions,
        ledger_ever_used=False, section_overrides=overrides)


def _dispatch_get_brief(args, ctx):
    from .authority import BRIEF_INPUTS
    authorized = set(_brief_selection.get() or ())
    if len(authorized) != len(BRIEF_INPUTS):
        return _partial_brief(ctx, authorized)
    now = ctx.now()
    start_today, _ = local_day_bounds(now)
    yesterday = start_today - timedelta(days=1)

    try:
        for dependency in authorized:
            ctx.authority.require_tool(ctx.binding_ref, dependency)
        conn = ctx.reader()
        try:
            conn.execute("BEGIN")
            canonical = brief_revision.build_brief_inputs(
                conn, now, owner_ref=ctx.owner_ref, scope=ctx.scope)
            tasks = _tasks.open_tasks(conn, now, include_snoozed=True)
            waiting = _waiting.open_waiting(conn, now)
            schedule = _events.get_schedule(conn, now, 1)
            action_groups = _actions.get_actions(conn, now, False)
            actions = make_tool_response("get_actions", "ok" if any(action_groups.values()) else "empty",
                                         now.isoformat(), data=action_groups, freshness_s=0)
            overview = _get_system_overview(lambda: _component_health_rows(conn), IMPLEMENTED_TOOLS,
                                             now=now, data_times=_source_data_times(conn))
            cost = _get_ai_cost(conn, yesterday.isoformat(), start_today.isoformat())
            ledger_ever_used = conn.execute("SELECT EXISTS (SELECT 1 FROM usage_ledger)").fetchone()[0] == 1
            # Drive metadata remains a read projection. Mail and Moodle semantics
            # come exclusively from canonical objects/interpretation receipts.
            files = [(json.loads(row['payload_json']), row['occurred_at'])
                     for row in _projections.latest_source_events(conn, 'drive', 'file')]
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
    except Exception:
        # None would select legacy semantic rendering in tools.brief; do not
        # reinterpret observations when the canonical snapshot is unreadable.
        return make_tool_response("get_brief", "unavailable", now.isoformat(),
                                  error="canonical_snapshot_unavailable",
                                  coverage_gaps=["canonical Brief snapshot unavailable"])

    return _get_brief(now, [], _safe(lambda: _dispatch_get_attendance({}, ctx)), overview, cost,
                      ledger_ever_used=ledger_ever_used, task_groups=tasks, waiting_groups=waiting,
                      schedule=schedule, actions=actions, google_rows={"file": files},
                      canonical_inputs=canonical)


def _dispatch_get_email_thread(args, ctx):
    path = (ctx.env or {}).get("ASSISTHUB_GMAIL_READ_CREDENTIALS")
    if not path:
        return make_tool_response("get_email_thread", "unavailable", ctx.now().isoformat(), error="not_configured")
    with open(path) as fh:
        gmail = ReadOnlyGmail(json.load(fh))
    return _get_email_thread(args, gmail, ctx.now())


def _dispatch_get_moodle_assignments(args, ctx):
    env = ctx.env or {}
    return _get_moodle_assignments(args, env.get("ASSISTHUB_LEGACY_API_BASE"), env.get("ASSISTHUB_LEGACY_API_TOKEN", ""),
                                   _urllib_http_get, ctx.now())


def _dispatch_get_subscriptions(args, ctx):
    now = ctx.now()
    conn = ctx.reader()
    try:
        data = _subscriptions.get_subscriptions(conn, args or {}, now)
    finally:
        conn.close()
    gaps = data.pop("coverage_gaps")
    return make_tool_response("get_subscriptions", "unknown" if gaps else ("ok" if data["assets"] else "empty"),
                              now.isoformat(), data=data, coverage_gaps=gaps, freshness_s=0)


def _dispatch_get_task_tracking(args, ctx):
    from ..ui26_task_restore import read_tracking
    if args:
        raise ContractError("get_task_tracking takes no fields")
    now = ctx.now()
    conn = ctx.reader()
    try:
        conn.execute("BEGIN")
        data = read_tracking(conn, now)
        conn.execute("COMMIT")
    finally:
        conn.close()
    return make_tool_response("get_task_tracking", "ok", now.isoformat(), data=data, freshness_s=0)


_DISPATCH = {
    "get_task_tracking": _dispatch_get_task_tracking,
    "get_subscriptions": _dispatch_get_subscriptions,
    "get_source_health": _dispatch_get_source_health,
    "get_system_overview": _dispatch_get_system_overview,
    "get_ai_cost": _dispatch_get_ai_cost,
    "get_attendance": _dispatch_get_attendance,
    "get_brief": _dispatch_get_brief,
    "get_tasks": _dispatch_get_tasks,
    "get_waiting": _dispatch_get_waiting,
    "get_schedule": _dispatch_get_schedule,
    "get_actions": _dispatch_get_actions,
    "get_inbox": _dispatch_get_inbox,
    "get_context": _dispatch_get_context,
    "get_cases": _dispatch_get_cases,
    "get_email_thread": _dispatch_get_email_thread,
    "get_moodle_assignments": _dispatch_get_moodle_assignments,
}
_DISPATCH.update({name: _command_dispatcher(name) for name in COMMAND_TOOLS})


def _gateway_dispatcher(name):
    def dispatch(args, ctx):
        return _moodle_gateway.dispatch_tool(name, args, ctx)
    return dispatch


_DISPATCH.update({name: _gateway_dispatcher(name) for name in _moodle_gateway.TOOL_NAMES})


def _call_tool(name, args, ctx):
    if name in (*_cases.COMMANDS, "get_cases") and {"owner_ref", "scope"} & set(args or {}):
        return make_tool_response(name, "unavailable", ctx.now().isoformat(), error="host_bound_case")
    if name in (*_context.COMMANDS, "get_context") and {"owner_ref", "scope"} & set(args or {}):
        return make_tool_response(name, "unavailable", ctx.now().isoformat(), error="host_bound_context")
    handler = _DISPATCH.get(name)
    if handler is None:
        return make_tool_response(name, "unavailable", ctx.now().isoformat(), error="not_implemented")
    if name not in (*_context.COMMANDS, 'get_context'):
        return handler(args, ctx)
    try:
        return handler(args, ctx)
    except ContractError as exc:
        return make_tool_response(name, 'unavailable', ctx.now().isoformat(), error='bad_request: %s' % exc)
    except Exception as exc:
        from ..service_host import ServiceRejected, ServiceUnavailable
        if isinstance(exc, (ServiceRejected, ServiceUnavailable)):
            return make_tool_response(name, 'unavailable', ctx.now().isoformat(), error=str(exc))
        raise


def call_tool(name, args, ctx):
    from .authority import AuthorityDenied
    try:
        if ctx.authority is None:
            raise AuthorityDenied('current_host_authority_required')
        identity = ctx.authority.require_tool(ctx.binding_ref, name)
        if (ctx.owner_ref, ctx.scope) != (identity.principal, identity.task_scope):
            raise AuthorityDenied('tool_context_binding_mismatch')
        if {'binding_ref', 'profile', 'role', '_meta'} & set(args or {}):
            raise AuthorityDenied('authority_claim_in_business_arguments')
        from .authority import BRIEF_INPUTS
        release_inputs = ctx.authority.tool_names(ctx.binding_ref, BRIEF_INPUTS) if name == 'get_brief' else ()
        token = _brief_selection.set(tuple(release_inputs)) if name == 'get_brief' else None
        try:
            result = _call_tool(name, args, ctx)
        finally:
            if token is not None: _brief_selection.reset(token)
        for dependency in release_inputs:
            ctx.authority.require_tool(ctx.binding_ref, dependency)
        ctx.authority.require_tool(ctx.binding_ref, name)
        return result
    except AuthorityDenied as exc:
        return make_tool_response(name, 'unavailable', ctx.now().isoformat(), error=str(exc))
