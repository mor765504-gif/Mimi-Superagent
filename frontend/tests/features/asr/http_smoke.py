"""Loopback HTTP smoke; real app/Core/U09/native ASR, provider/auth/draft fixtures."""
import base64
import json
import threading
import urllib.parse
import urllib.request
from isolated_host import IsolatedHost

host=IsolatedHost(18409)
worker=threading.Thread(target=host.server.serve_forever,daemon=True);worker.start()

def call(method,path,body=None):
    raw=json.dumps(body).encode() if body is not None else None
    request=urllib.request.Request('http://127.0.0.1:18409'+path,data=raw,method=method,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=10) as response:
        assert response.status==200
        return json.load(response)

try:
    context=call('GET','/api/context');assert context['fixture'] is True
    upload=call('POST','/api/features/attachments/upload',dict(session_id='s1',request_key='http-recording',
        original_name='http-recording.wav',declared_mime='audio/wav',content_base64=base64.b64encode(host.test.raw).decode()))
    assert upload['status']=='registered',upload
    prepared=call('POST','/api/features/asr/prepare',dict(session_id='s1',request_key='http-recording',upload_request_key='http-recording',
        draft_id='http-draft',draft_revision=0,material_ref=upload['material_ref'],options={}))
    body=dict(session_id='s1',request_key='http-recording')
    completed=call('POST','/api/features/asr/submit',body)
    assert completed['state']=='completed',completed
    listed=call('GET','/api/features/asr/jobs?session_id=s1')
    assert listed['jobs'][0]['attempt_id']==prepared['attempt_id']
    assert 'capability_result' not in listed['jobs'][0]
    resumed=call('POST','/api/features/asr/resume',body)
    assert resumed['attempt_id']==prepared['attempt_id']
    assert resumed['capability_result']['data']['transcript_raw']=='SYNTHETIC PRIVATE TRANSCRIPT'
    assert host.test.provider.calls==1
    original=call('GET','/api/features/attachments/original?session_id=s1&request_key=http-recording')
    assert base64.b64decode(original['content_base64'])==host.test.raw
    print(json.dumps(dict(status='PASS',level='isolated_http_application_with_provider_fixture',
        job_ref=prepared['job_ref'],material_sha256=upload['material_ref']['sha256'],
        provider_dispatch_count=host.test.provider.calls,transcript='SYNTHETIC PRIVATE TRANSCRIPT')))
finally:
    host.server.shutdown();worker.join(timeout=5);host.close()
