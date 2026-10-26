"""API consumers of the full native host. Browser adds actual iframe continuity."""
import json
from urllib.request import Request,urlopen
from urllib.error import HTTPError

# Request the semantics checked below; model output is never rewritten. Button
# display labels are free. A valid different label is not a product regression.
REAL_MODEL_REQUEST=('Generate one valid mimi-ui block with a Slider named hours, '
    'label Hours, integer range 1 through 8, initial value 2; a Button whose turn '
    'text is exactly Use {hours} hours (its visible label is your choice); and an '
    'App with a visible live counter. For browser continuity observation the App '
    'must post to parent every 50 ms an object with ui26_native_app set to one '
    'random string created once at App startup, and tick an increasing integer. '
    'Keep the same startup string for the lifetime of that App. Use the supplied '
    'catalog and expression syntax. Do not call tools.')


def check(app,port,leaf=None):
    base='http://127.0.0.1:'+str(port);token=app.test_boundary['token'];native=app.test_boundary['native']
    def call(path,body=None,method=None):
        raw=json.dumps(body).encode() if body is not None else None
        req=Request(base+path,data=raw,method=method or ('POST' if raw else 'GET'),headers={'Cookie':'ui26_test_session='+token,'Content-Type':'application/json'})
        try: response=urlopen(req,timeout=90)
        except HTTPError as error:
            raise AssertionError((path,error.code,error.read().decode())) from error
        with response as r:
            data=r.read();return json.loads(data) if 'json' in r.headers.get('Content-Type','') else data
    grant=app.test_boundary['memory_grant']
    memory=call('/api/features/mimi_memory/remember',dict(scope=grant['scope'],subject_key='native-continuity',summary='Remember native memory continuity',request_key='memory-1',expected_version=0,expected_scope_revision='0'))
    assert memory['receipt']['applied']
    stream=call('/api/features/target_role/sessions/session-a/chat/stream',dict(message='Generate a mimi-ui slider, turn button and App.' if leaf else REAL_MODEL_REQUEST))
    assert b'event: run.completed' in stream and b'native_message_identity' in stream,stream[-1500:]
    history=call('/api/features/target_role/sessions/session-a/messages')
    row=next(m for m in history['data'] if m['role']=='assistant');mid=str(row['id'])
    assert row['native_message_identity']['message_id']==row['id']
    assert native.db.get_session('session-a')['user_id']=='integration-owner'
    record=call('/api/features/gu_renderer/blocks?session_id=session-a&message_id='+mid)['record'];block=record['blocks'][0]
    assert record['native_identity']=='verified' and block['actions_enabled'],record
    updated=call('/api/features/gu_renderer/state',dict(session_id='session-a',message_id=mid,block_id=block['block_id'],name='hours',value=5,expected_version=block['state_revision']),method='PUT')['record']
    assert updated['blocks'][0]['state']['hours']==5
    # U14 builds the native next turn from this canonical persisted record.
    plain=call('/api/features/gu_actions/plain?session_id=session-a&message_id='+mid)
    assert 'Use 5 hours' in plain['text']
    action_key=next(k for k,v in updated['blocks'][0]['actions'].items() if v.get('turn'))
    intent=dict(session_id='session-a',message_id=mid,block_id=block['block_id'],kind='turn',action_key=action_key,state_revision=updated['blocks'][0]['state_revision'],request_key='native-next-1')
    turn=call('/api/features/gu_actions/turns',intent)
    assert turn.get('status')=='accepted',turn
    rating=call('/api/features/chat_feedback/rating',dict(session_id='session-a',message_id=mid,rating='up',expected_version=0,request_key='rating-1'));assert rating['applied']
    # Same U05 authority on another native session, not a copied prompt snapshot.
    call('/api/features/target_role/sessions/session-b/chat/stream',dict(message='Recall the current memory preference.'))
    assert native.agent_checks and all(a['tools']==0 and a['toolsets']==[] for a in native.agent_checks)
    if leaf:
        assert len(leaf.calls)>=3
        prompts=['\n'.join(str(m.get('content','')) for m in b['messages']) for b in leaf.calls]
        assert all('Remember native memory continuity' in text for text in prompts),[dict(call=i,memory_present='Remember native memory continuity' in text) for i,text in enumerate(prompts)]
        assert any('Use 5 hours' in text for text in prompts),prompts
        assert all(not b.get('tools') for b in leaf.calls)
    return dict(status='PASS',boundary='FULL_NATIVE_HOST_WITH_LOCAL_MODEL_HTTP_LEAF' if leaf else 'FULL_NATIVE_HOST_WITH_HOST_MODEL',canonical_message_id=mid,native_agents=native.agent_checks,model_calls=len(leaf.calls) if leaf else None,max_output_tokens=4096,max_iterations=4,checks=['generation','canonical-native-row','U13-control-PUT','U14-native-next-turn','history','U25-feedback','U05-cross-session-memory'],app_continuity='browser check required')
