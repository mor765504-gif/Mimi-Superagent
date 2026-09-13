#!/usr/bin/env python3
"""Optional API entrypoint: preserve existing routes/auth/OpenAPI, enrich existing brief."""
import os,sys
from http.server import ThreadingHTTPServer
sys.path.insert(0,os.environ.get('ASSISTHUB_API_DIRECTORY','/opt/assisthub/app'))
import assisthub_api as api
from api_intelligence import intelligence_brief

original_brief=api.secretary_brief

def brief(limit=20):
    result=original_brief(limit)
    try:
        with api.query_db() as conn:
            result['intelligence']=intelligence_brief(conn,limit)
    except Exception:
        # Existing raw-fact brief remains available if the optional layer is unavailable.
        result['intelligence']={'available':False,'outbound_actions_enabled':False}
    return result

api.secretary_brief=brief
if __name__=='__main__':
    ThreadingHTTPServer((os.environ.get('ASSISTHUB_HOST','127.0.0.1'),int(os.environ.get('ASSISTHUB_PORT','8787'))),api.Handler).serve_forever()
