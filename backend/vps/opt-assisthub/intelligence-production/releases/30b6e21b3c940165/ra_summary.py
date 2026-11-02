"""Read-only RA summary. No fetch, models, tasks, identity or outbound actions.

Current user/fetch state comes from dedicated columns, never workbook defaults.
Unknown coverage and unavailable data are not represented as successful zeroes.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _rows(cursor):
    rows = cursor.fetchall()
    if not rows or isinstance(rows[0], dict):
        return rows
    names = [getattr(column, 'name', None) or column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in rows]


def _json(value):
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    return value


def ra_brief(conn, include_selected=False, limit=5, now=None):
    """Return coverage and, only when requested, up to five selected followups.

    Catch errors inside a savepoint so the caller can continue other secretary
    queries. This adapter does not establish new availability evidence.
    """
    now = now or datetime.now(timezone.utc)
    limit = max(0, min(int(limit), 5))
    as_of = now.astimezone(ZoneInfo('Asia/Hong_Kong')).date().isoformat()
    response = {'available': False, 'status': 'unavailable', 'generated_at': now.isoformat(),
                'comparison_as_of': as_of, 'coverage': None, 'selected_items': [],
                'selected_items_requested': bool(include_selected),
                'outbound_actions_enabled': False, 'creates_personal_tasks': False,
                'new_opportunities_verified': False}
    try:
        with conn.transaction():
            existence = _rows(conn.execute("SELECT to_regclass('ra_opportunities') IS NOT NULL AS opportunities_present, to_regclass('ra_sources') IS NOT NULL AS sources_present"))[0]
            if not all(existence.values()):
                response.update(status='not_configured', error_type='missing_tables')
                return response
            # ISO date strings originate in the importer. Do not manufacture a
            # deadline timestamp or refresh original source verification dates.
            opportunities = _rows(conn.execute('''SELECT count(*) AS total,
              count(*) FILTER (WHERE selected) AS selected,
              count(*) FILTER (WHERE normalized->>'verification_status'='needs_refetch') AS needs_refetch,
              count(*) FILTER (WHERE normalized->>'opportunity_type'='historical') AS historical,
              count(*) FILTER (WHERE normalized->>'recruitment_status'='deadline_passed'
                OR (normalized->>'source_deadline' ~ '^\\d{4}-\\d{2}-\\d{2}$' AND normalized->>'source_deadline'<%s)) AS expired,
              count(*) FILTER (WHERE normalized->>'current_application_verified'='true'
                AND normalized->>'verification_status'='verified'
                AND normalized->>'recruitment_status' IN ('open','rolling')
                AND normalized->>'provenance_level'<>'workbook_import'
                AND (normalized->>'source_deadline' IS NULL OR normalized->>'source_deadline'>=%s)) AS current_verified
              FROM ra_opportunities''', (as_of, as_of)))[0]
            sources = _rows(conn.execute('''SELECT count(*) AS total,
              count(*) FILTER (WHERE enabled) AS enabled,
              count(*) FILTER (WHERE last_attempt_at IS NOT NULL) AS attempted,
              count(*) FILTER (WHERE last_success_at IS NOT NULL) AS ever_successful,
              count(*) FILTER (WHERE access_status='unverified_seed') AS unverified,
              count(*) FILTER (WHERE access_status='fetched_pending_review') AS fetched_pending_review,
              count(*) FILTER (WHERE last_attempt_at IS NOT NULL AND access_status NOT IN ('success','unverified_seed','fetched_pending_review')) AS failed_or_blocked,
              max(last_attempt_at) AS last_attempt_at,max(last_success_at) AS last_success_at
              FROM ra_sources'''))[0]
            selected_items = []
            if include_selected and limit:
                selected_items = _rows(conn.execute('''SELECT id::text AS opportunity_id,legacy_id,
                  normalized->>'title' AS title, normalized->>'university' AS university,
                  normalized->>'canonical_url' AS source_url,
                  normalized->>'source_checked_at' AS source_checked_at,
                  normalized->>'verification_status' AS verification_status,
                  normalized->>'source_deadline' AS source_deadline,
                  selected,contact_state,first_contact_at,last_contact_at,suggested_followup_at,
                  personal_revision
                  FROM ra_opportunities WHERE selected
                  ORDER BY suggested_followup_at ASC NULLS LAST,legacy_id LIMIT %s''', (limit,)))
                for item in selected_items:
                    # A suggested date alone is not evidence the user contacted
                    # anyone. Paused/replied records never become due followups.
                    due = item.get('suggested_followup_at')
                    item['followup_due'] = bool(due and item.get('last_contact_at')
                        and item.get('contact_state') == 'contacted_waiting' and due <= now)
            response.update(available=True, status='empty' if not opportunities['total'] and not sources['total'] else 'available',
                            coverage={'opportunities': opportunities, 'sources': sources},
                            selected_items=selected_items,
                            selected_items_truncated=bool(include_selected and opportunities['selected'] > len(selected_items)))
    except Exception as error:
        code = getattr(error, 'sqlstate', None)
        response.update(status='not_configured' if code == '42P01' else 'unavailable',
                        error_type={'42P01': 'missing_tables', '42501': 'permission_denied', '57014': 'query_timeout'}.get(code, 'query_failed'))
        # No exception strings: database details and private imported fields stay internal.
    return _json(response)
