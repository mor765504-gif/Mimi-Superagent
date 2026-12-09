"""Small real native/Core/P1 integration journey. Synthetic seats and text only.

Runs within the trusted launcher so native admission counts, durable IDs and P1
readbacks can be asserted without exposing diagnostic or credential endpoints.
"""
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import quote
from role_candidate import SEAT_A, SEAT_B, UNSUPPORTED, SOURCE_ID

BASE = '/api/features/target_role'
GROUPS = '/api/features/groups'


def frames(raw):
    events=[]
    for frame in raw.decode().replace('\r\n','\n').split('\n\n'):
        lines=frame.splitlines()
        name=next((line[6:].strip() for line in lines if line.startswith('event:')),None)
        data='\n'.join(line[5:].strip() for line in lines if line.startswith('data:'))
        if name and data:events.append((name,json.loads(data)))
    return events


def check(app, port, leaf=None):
    boundary=app.test_boundary;native=boundary['native'];roles=boundary['roles']
    assert roles is not None
    result=dict(status='FAIL',boundary='FULL_NATIVE_CORE_P1_LOCAL_MODEL_LEAF' if leaf else 'FULL_NATIVE_CORE_P1_SELECTED_MODEL',
        synthetic=['registry','identity','role availability declarations','test text'],registry_source=SOURCE_ID,
        checks=[],failures=[],max_output_tokens=4096,max_iterations=4,ids={})
    token=boundary['token'];origin='http://127.0.0.1:'+str(port)
    def call(path,body=None,method=None):
        req=Request(origin+path,data=json.dumps(body).encode() if body is not None else None,
            method=method or ('POST' if body is not None else 'GET'),
            headers={'Cookie':'ui26_test_session='+token,'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=90) as response:
                raw=response.read();return response.status,json.loads(raw) if 'json' in response.headers.get('Content-Type','') else raw
        except HTTPError as error:
            return error.code,json.loads(error.read())
    def ok(path,body=None,method=None):
        status,data=call(path,body,method)
        assert 200<=status<300,(path,status,data)
        return data
    def deny(path,body,code,method=None):
        before=(len(native.agent_checks),len(roles.client.snapshot('i0-isolated').operations),len(leaf.calls) if leaf else None)
        status,data=call(path,body,method)
        assert status>=400 and data['error']['code']==code,(path,status,data,code)
        after=(len(native.agent_checks),len(roles.client.snapshot('i0-isolated').operations),len(leaf.calls) if leaf else None)
        assert before==after,('denial admitted native/P1 work',before,after)
        return dict(status=status,code=code,native_admissions=0,p1_admissions=0)
    def step(name,fn):
        try:
            data=fn();result['checks'].append(dict(name=name,status='PASS',evidence=data));return data
        except Exception as error:
            result['checks'].append(dict(name=name,status='FAIL'))
            result['failures'].append(dict(name=name,type=type(error).__name__,original=str(error)))
            return None
    def send(sid,**binding):
        raw=ok(BASE+'/sessions/'+quote(sid,safe='')+'/chat/stream',dict(message='ISOLATED I0 TEST: reply briefly; no tools.',**binding))
        events=frames(raw);completed=[p for n,p in events if n=='run.completed']
        assert len(completed)==1,('native terminal missing',events)
        terminal=completed[0];identity=terminal.get('native_message_identity')
        # Canonical identity may be published on assistant.completed instead.
        if identity is None:
            identities=[p['native_message_identity'] for n,p in events if n=='assistant.completed' and p.get('native_message_identity')]
            assert len(identities)==1,events
            identity=identities[0]
        history=ok(BASE+'/sessions/'+quote(sid,safe='')+'/messages')
        saved=[m for m in history['data'] if m.get('id')==identity['message_id']]
        assert len(saved)==1 and saved[0]['session_id']==sid and identity['session_id']==sid,(identity,saved)
        assert native.db.get_session(sid) is not None
        dispatch=[p for n,p in events if n=='dispatch.accepted']
        if binding.get('seat_id'):
            assert len(dispatch)==1 and dispatch[0]['target']['seat_id']==binding['seat_id'],events
            receipt=dispatch[0];op=next(o for o in roles.client.snapshot('i0-isolated').operations if o.op_id==receipt['op_id'])
            assert op.state=='SUCCEEDED' and op.target_ref=='seat:'+binding['seat_id'],op
            assert receipt['target']['model_id']==saved[0]['target']['model_id']==roles.roles[0].model_id
            assert saved[0]['target']==receipt['target']
            assert terminal['runtime']['model']==receipt['target']['model_id'] and terminal['runtime']['model_lock']=='confirmed',terminal
            assert any(ref.startswith('hermes:run:'+terminal['run_id']+':completed') for ref in op.result_refs),op
        return dict(session_id=sid,message_id=identity['message_id'],run_id=terminal['run_id'],
                    dispatch=dispatch[0] if dispatch else None)

    registry=step('U15-reader-and-U01-targets',lambda: (ok('/api/features/org_formal/registry'),ok(BASE+'/targets')))
    version=registry[1]['version'] if registry else None
    if registry:
        assert registry[0]['source']==dict(kind='registry',id=SOURCE_ID,readable=True)
        assert {s['seat_id'] for s in registry[1]['seats'] if s['available']}=={SEAT_A,SEAT_B}
    def deny_model():
        count=len(native.agent_checks)
        try:native.adapter._create_agent(requested_model='UNSUPPORTED_TEST_MODEL')
        except ValueError as error:
            assert 'explicitly configured' in str(error)
        else:raise AssertionError('unsupported native factory model accepted')
        assert len(native.agent_checks)==count
        return dict(native_agent_created=False,model_http_calls=0)
    step('unsupported-native-model-factory-denied',deny_model)
    owned=step('ordinary-native-owned-session',lambda: ok(BASE+'/sessions',dict(title='ISOLATED I0 ordinary'))['session']['id'])
    if owned:
        result['ids']['ordinary']=owned
        step('ordinary-native-send',lambda: send(owned))
        if version:
            targeted=step('actual-target-admission-native-receipt',lambda: send(owned,seat_id=SEAT_A,expected_version=version))
            result['ids']['targeted']=targeted
            step('unsupported-role-model-denied',lambda: deny(BASE+'/sessions/'+owned+'/chat/stream',dict(message='ISOLATED DENY',seat_id=UNSUPPORTED,expected_version=version),'ROLE_UNAVAILABLE'))
            step('unknown-seat-denied',lambda: deny(BASE+'/sessions/'+owned+'/chat/stream',dict(message='ISOLATED DENY',seat_id='not-a-seat',expected_version=version),'SEAT_FORBIDDEN'))
            step('current-permission-revocation',lambda: permission_check(deny,boundary,owned,version))
    groups=[]
    for key in ('a','b'):
        group=step('actual-group-create-'+key,lambda key=key: ok(GROUPS+'/items',dict(name='ISOLATED I0 group '+key,members=[SEAT_A,SEAT_B],request_key='i0-a11-group-'+key))['item'])
        if group:groups.append(group)
    if len(groups)==2:
        a,b=groups;sid=a['session_id'];rid=a['resource_id']
        result['ids']['groups']=groups
        payload=dict(message='ISOLATED DENY',seat_id=SEAT_A,expected_version=version,group_id=rid,group_expected_version=a['version'])
        step('mismatched-group-id',lambda: deny(BASE+'/sessions/'+sid+'/chat/stream',{**payload,'group_id':b['resource_id']},'GROUP_BINDING_REQUIRED'))
        step('mismatched-group-session',lambda: deny(BASE+'/sessions/'+b['session_id']+'/chat/stream',payload,'GROUP_BINDING_REQUIRED'))
        step('stale-group-version',lambda: deny(BASE+'/sessions/'+sid+'/chat/stream',{**payload,'group_expected_version':0},'VERSION_CONFLICT'))
        step('unknown-group-member',lambda: deny(BASE+'/sessions/'+sid+'/chat/stream',{**payload,'seat_id':UNSUPPORTED},'MEMBER_REMOVED'))
        step('omitted-group-binding',lambda: deny(BASE+'/sessions/'+sid+'/chat/stream',dict(message='ISOLATED DENY'),'GROUP_BINDING_REQUIRED'))
        group_turn=step('valid-group-native-send',lambda: send(sid,seat_id=SEAT_A,expected_version=version,group_id=rid,group_expected_version=a['version']))
        if group_turn:
            result['ids']['group_turn']=group_turn
        updated=step('remove-member-and-native-rename',lambda: ok(GROUPS+'/items/'+rid,dict(name='ISOLATED I0 renamed',members=[SEAT_B],expected_version=a['version'],request_key='i0-a11-update'),method='PATCH')['item'])
        if updated:
            step('removed-member-before-admission',lambda: deny(BASE+'/sessions/'+sid+'/chat/stream',{**payload,'group_expected_version':updated['version']},'MEMBER_REMOVED'))
            step('native-name-and-current-Core-scope',lambda: group_readback(ok,native,updated))
        if group_turn:
            step('delete-and-revoke-group-access',lambda: delete_check(ok,deny,native,updated or a,group_turn['message_id']))
    else:
        result['checks'].append(dict(name='group-send-membership-lifecycle',status='NOT_RUN',reason='actual group creation contract failed'))
    if owned:
        side=step('actual-native-full-history-fork',lambda: fork_check(ok,native,owned))
        if side:
            result['ids']['side']=side
            side_turn=step('side-native-send',lambda: send(side['session_id']))
            if side_turn:
                result['ids']['side_turn']=side_turn
                step('side-rename-delete-revoke',lambda: side_lifecycle(ok,deny,native,side,side_turn['message_id']))
    if result['ids'].get('targeted') and len(groups)==2 and result['ids'].get('side_turn'):
        step('quiescent-native-Core-reopen-and-scope',lambda: reopen_check(app,ok,native,groups,result['ids']))
    assert all(a['tools']==0 and a['toolsets']==[] for a in native.agent_checks)
    if leaf:
        assert all(not c.get('tools') and c.get('max_tokens',c.get('max_completion_tokens'))==4096 for c in leaf.calls)
    result['native_agents']=native.agent_checks
    result['model_calls']=len(leaf.calls) if leaf else len(native.agent_checks)
    result['status']='FAIL' if result['failures'] else 'PASS'
    return result


def permission_check(deny,boundary,sid,version):
    current=boundary['identity']['allowed_seats']
    boundary['identity']['allowed_seats']=[s for s in current if s!=SEAT_A]
    try:return deny(BASE+'/sessions/'+sid+'/chat/stream',dict(message='ISOLATED DENY',seat_id=SEAT_A,expected_version=version),'SEAT_FORBIDDEN')
    finally:boundary['identity']['allowed_seats']=current


def group_readback(ok,native,item):
    row=native.db.get_session(item['session_id'])
    assert row['title']==item['name'] and row['user_id'] is None
    assert item['session_id'] in ok('/api/context')['auth']['allowed_sessions']
    assert item in ok(GROUPS+'/items')['items']
    return dict(session_id=row['id'],title=row['title'],members=item['members'])


def delete_check(ok,deny,native,item,message_id):
    sid=item['session_id'];rid=item['resource_id']
    record=ok('/api/features/gu_renderer/blocks?session_id='+sid+'&message_id='+str(message_id))['record']
    assert str(record['message_id'])==str(message_id)
    receipt=ok(GROUPS+'/items/'+rid,dict(expected_version=item['version'],request_key='i0-a11-delete-'+rid),method='DELETE')
    assert receipt['session']['id']==sid and receipt['session']['deleted']
    assert sid not in ok('/api/context')['auth']['allowed_sessions']
    assert native.db.get_session(sid) is None
    deny(BASE+'/sessions/'+sid+'/messages',None,'SESSION_FORBIDDEN')
    deny(GROUPS+'/items/'+rid+'/messages',None,'GROUP_UNAVAILABLE')
    deny('/api/features/gu_renderer/blocks?session_id='+sid+'&message_id='+str(message_id),None,'SESSION_FORBIDDEN')
    return dict(session_id=sid,message_id=message_id,deleted=True,app_access_revoked=True)


def fork_check(ok,native,parent):
    before=native.db.get_messages(parent)
    item=ok(GROUPS+'/sides',dict(name='ISOLATED I0 fork',parent_session_id=parent,
        fork_basis='all_messages_at_fork',request_key='i0-a11-fork'))['item']
    row=native.db.get_session(item['session_id'])
    assert row['id']==item['session_id'] and row['parent_session_id']==parent
    copied=native.db.get_messages(item['session_id'])
    assert len(copied)==len(before) and [(r['role'],r['content']) for r in copied]==[(r['role'],r['content']) for r in before]
    history=ok(GROUPS+'/items/'+item['resource_id']+'/messages')
    assert history['session_id']==item['session_id']
    assert {str(m['id']) for m in history['data']}=={str(m['id']) for m in copied}
    for row in history['data']:
        identity=row.get('native_message_identity')
        if identity:
            assert identity['session_id']==item['session_id'] and identity['message_id']==row['id'],('fork native identity has wrong scope',item,row)
    return item


def side_lifecycle(ok,deny,native,item,message_id):
    updated=ok(GROUPS+'/items/'+item['resource_id'],dict(name='ISOLATED side renamed',expected_version=item['version'],request_key='i0-a11-side-name'),method='PATCH')['item']
    group_readback(ok,native,updated)
    return delete_check(ok,deny,native,updated,message_id)


def reopen_check(app,ok,native,groups,ids):
    # Quiescent test host; reopen the SAME native/Core objects, without a
    # concurrent writer, mapping reconstruction or lab persistence substitute.
    core=app.services['core_host'].store
    db_path,blob_dir=core.db_path,core.blob_dir
    native_path=native.db.db_path
    core.close();core.__init__(db_path,blob_dir)
    native.db.close();native.db.__init__(db_path=native_path)
    active=ok(GROUPS+'/items')['items']
    assert groups[1] in active and all(item['resource_id']!=groups[0]['resource_id'] for item in active)
    deleted=[groups[0],ids['side']]
    identity=app.test_boundary['identity']
    for item in deleted:
        current=app.services['groups']['core'].call('get',{'resource_id':item['resource_id']},identity)
        assert current['state']=='deleted' and native.db.get_session(item['session_id']) is None
        assert item['session_id'] not in ok('/api/context')['auth']['allowed_sessions']
    turn=ids['targeted']
    history=ok(BASE+'/sessions/'+turn['session_id']+'/messages')
    saved=next(row for row in history['data'] if row['id']==turn['message_id'])
    assert saved['session_id']==turn['session_id'] and saved['target']==turn['dispatch']['target']
    return dict(session_id=turn['session_id'],message_id=turn['message_id'],groups=[item['resource_id'] for item in groups],same_objects_reopened=True)
