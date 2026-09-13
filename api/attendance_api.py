"""AssistHub API entrypoint = running release api_with_shadow + attendance routes.

Wraps the pinned production release without modifying it:
    ASSISTHUB_API_RELEASE=/opt/assisthub/intelligence-production/releases/<hash>
Adds
    GET /v1/attendance?week=N   -> get_my_attendance_codes(week) (week optional = current)
and an `attendance` block in /v1/secretary/brief. Zero model calls.
"""
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

RELEASE = os.environ['ASSISTHUB_API_RELEASE']
sys.path.insert(0, RELEASE)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'extractor'))
os.chdir(RELEASE)

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

import api_with_shadow as base  # noqa: E402  (does not serve on import)
from attendance.query import get_my_attendance_codes  # noqa: E402

api = base.api
PERIOD = os.environ.get('ATTENDANCE_TEACHING_PERIOD', 'S2 2026')


def read_attendance(week=None):
    url = os.environ.get('ATTENDANCE_QUERY_DATABASE_URL') or os.environ['DATABASE_URL']
    with psycopg.connect(url, row_factory=dict_row, connect_timeout=10) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        conn.execute("SET LOCAL statement_timeout='10s'")
        return get_my_attendance_codes(conn, week, PERIOD)


shadow_brief = api.secretary_brief


def brief(limit=20):
    result = shadow_brief(limit)
    try:
        current = read_attendance()
        result['attendance'] = {'week': current['week'], 'model_calls': 0,
                                'courses': [{k: c.get(k) for k in ('course_code', 'state', 'attendance_code', 'my_class', 'needs_group_mapping')}
                                            for c in current['courses']],
                                'moodle_login_alert': current.get('moodle_login_alert')}
    except Exception:
        result['attendance'] = {'status': 'unavailable'}
    return result


api.secretary_brief = brief
original_openapi = api.openapi_document


def openapi_document():
    doc = original_openapi()
    doc['paths']['/v1/attendance'] = {'get': {
        'operationId': 'getMyAttendanceCodes',
        'summary': "Get the student's verified attendance codes for a teaching week (deterministic lookup, no model).",
        'parameters': [{'name': 'week', 'in': 'query', 'required': False, 'schema': {'type': 'integer', 'minimum': 1, 'maximum': 20}}],
        'security': [{'bearerAuth': []}],
        'responses': {'200': {'description': 'Per-course state and code'}, '401': {'description': 'Unauthorized'}},
    }}
    return doc


api.openapi_document = openapi_document
OperationsHandler = base.make_handler(api)


class AttendanceHandler(OperationsHandler):
    def do_GET(self):
        route = urlsplit(self.path)
        if route.path != '/v1/attendance':
            return super().do_GET()
        if not self.bearer_ok(api.QUERY_TOKEN):
            return self.send_json(401, {'error': 'unauthorized'})
        values = parse_qs(route.query).get('week', [])
        week = None
        if values:
            if len(values) != 1 or not values[0].isdigit() or not 1 <= int(values[0]) <= 20:
                return self.send_json(400, {'error': 'invalid_week'})
            week = int(values[0])
        try:
            return self.send_json(200, read_attendance(week))
        except Exception:
            return self.send_json(503, {'error': 'attendance_unavailable'})


if __name__ == '__main__':
    ThreadingHTTPServer((os.environ.get('ASSISTHUB_HOST', '127.0.0.1'), int(os.environ.get('ASSISTHUB_PORT', '8787'))),
                        AttendanceHandler).serve_forever()
