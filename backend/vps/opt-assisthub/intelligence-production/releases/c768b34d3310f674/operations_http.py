"""Narrow calendar/owner-feedback HTTP routes alongside the existing API."""
import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.rows import dict_row
from calendar_feed import read_deadlines, render_deadline_calendar
from personal_feedback import read_state, apply_feedback, FeedbackError


def _matches(value, expected):
    return bool(expected and isinstance(value,str) and value.isascii()
                and secrets.compare_digest(value,expected))


def calendar_subscription(base_url):
    token=os.environ.get('ASSISTHUB_CALENDAR_TOKEN','')
    return {'available':bool(token),'type':'official_deadline_subscription',
            'subscription_url':base_url+'/v1/calendar/deadlines.ics?token='+token if token else None,
            'label':'课程正式截止','automatic_alarms':False}


def make_handler(api):
    class OperationsHandler(api.Handler):
        def log_message(self, fmt, *args):
            # Calendar URLs are bearer credentials; never log request paths,
            # query strings, headers or request bodies, including malformed ones.
            print(json.dumps({'time':datetime.now(timezone.utc).isoformat(),
                              'method':getattr(self,'command',None),'event':'http_request'}))

        def bearer_ok(self, expected):
            value=self.headers.get('Authorization','')
            if not value.startswith('Bearer '):return False
            supplied=value[7:]
            if _matches(supplied,expected):return True
            return expected==api.QUERY_TOKEN and _matches(supplied,os.environ.get('ASSISTHUB_FEEDBACK_TOKEN',''))

        def do_GET(self):
            route=urlsplit(self.path)
            if route.path=='/manage':
                from operations_page import PAGE
                data=PAGE.encode()
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Length',str(len(data)))
                self.send_header('Cache-Control','no-store')
                self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers();self.wfile.write(data);return
            if route.path=='/v1/calendar/deadlines.ics':
                params=parse_qs(route.query,keep_blank_values=True)
                token=params.get('token',[])
                if len(token)!=1 or not _matches(token[0],os.environ.get('ASSISTHUB_CALENDAR_TOKEN','')):
                    return self.send_json(401,{'error':'unauthorized'})
                try:
                    with psycopg.connect(os.environ['CALENDAR_DATABASE_URL'],row_factory=dict_row,connect_timeout=10) as conn:
                        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                        conn.execute("SET LOCAL statement_timeout='10s'")
                        if conn.execute('SELECT current_user AS role').fetchone()['role']!='assisthub_calendar':
                            raise ValueError('calendar_role_required')
                        rows=read_deadlines(conn)
                    data=render_deadline_calendar(rows)
                    etag='"'+hashlib.sha256(data).hexdigest()+'"'
                    self.send_response(304 if self.headers.get('If-None-Match')==etag else 200)
                    self.send_header('Content-Type','text/calendar; charset=utf-8')
                    self.send_header('Cache-Control','private, no-cache')
                    self.send_header('Referrer-Policy','no-referrer')
                    self.send_header('X-Content-Type-Options','nosniff')
                    self.send_header('ETag',etag)
                    self.send_header('Content-Length',str(len(data)))
                    self.end_headers()
                    if self.headers.get('If-None-Match')!=etag:self.wfile.write(data)
                    return
                except Exception:
                    # Never return an empty successful calendar on DB failure:
                    # clients must retain their previous valid subscription.
                    return self.send_json(503,{'error':'calendar_unavailable'})
            if route.path=='/v1/calendar/subscription':
                if not self.bearer_ok(api.QUERY_TOKEN):return self.send_json(401,{'error':'unauthorized'})
                return self.send_json(200,calendar_subscription(api.PUBLIC_BASE_URL))
            if route.path=='/v1/feedback/state':
                if not self.bearer_ok(api.QUERY_TOKEN):return self.send_json(401,{'error':'unauthorized'})
                params=parse_qs(route.query,keep_blank_values=True)
                if any(len(params.get(key,[]))!=1 for key in ('kind','target_id')):
                    return self.send_json(400,{'error':'invalid_target'})
                try:
                    with psycopg.connect(os.environ['SHADOW_DATABASE_URL'],row_factory=dict_row,connect_timeout=10) as conn:
                        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
                        conn.execute("SET LOCAL statement_timeout='10s'")
                        if conn.execute('SELECT current_user AS role').fetchone()['role']!='assisthub_shadow_query':raise ValueError('query_role_required')
                        result=read_state(conn,params['kind'][0],params['target_id'][0])
                    return self.send_json(200,result)
                except FeedbackError as exc:return self.send_json(exc.status_code,{'error':str(exc)})
                except Exception:return self.send_json(503,{'error':'feedback_unavailable'})
            return super().do_GET()

        def do_POST(self):
            if urlsplit(self.path).path!='/v1/feedback':return super().do_POST()
            if not self.bearer_ok(os.environ.get('ASSISTHUB_FEEDBACK_TOKEN','')):
                return self.send_json(401,{'error':'unauthorized'})
            try:
                if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1:
                    raise FeedbackError('invalid_content_length')
                length=int(self.headers['Content-Length'])
                if not 0<length<=8192:raise FeedbackError('invalid_content_length')
                if self.headers.get('Content-Type','').split(';')[0].lower()!='application/json':
                    raise FeedbackError('json_required')
                self.connection.settimeout(10)
                payload=json.loads(self.rfile.read(length))
                required={'kind','target_id','action','expected_revision','idempotency_key'}
                if not isinstance(payload,dict) or required-set(payload) or set(payload)-required-{'planned_at'}:
                    raise FeedbackError('invalid_feedback_fields')
                with psycopg.connect(os.environ['FEEDBACK_DATABASE_URL'],row_factory=dict_row,connect_timeout=10) as conn:
                    conn.execute("SET LOCAL statement_timeout='10s'")
                    conn.execute("SET LOCAL lock_timeout='5s'")
                    if conn.execute('SELECT current_user AS role').fetchone()['role']!='assisthub_feedback':raise ValueError('feedback_role_required')
                    result=apply_feedback(conn,**payload)
                return self.send_json(200,result)
            except FeedbackError as exc:return self.send_json(exc.status_code,{'error':str(exc)})
            except (ValueError,TypeError):return self.send_json(400,{'error':'invalid_feedback_request'})
            except Exception:return self.send_json(503,{'error':'feedback_unavailable'})
    return OperationsHandler
