"""Regression of group_id omission against the actual current U01 consumer.
--with-requested-patch checks the exact requested one-owner patch in a temporary
module only. It never edits U01 and cannot count as integrated acceptance.
"""
import argparse
import io
import json
import difflib
import sys
import types
import unittest
from pathlib import Path
import test_u01_consumer as consumer
from test_adapter import ROOT, Request, ApiError

OLD='''        if body.get('group_id') and group_admission is None:
            # Exact U02 Core membership/version gate spans physical admission.
            from server.features.groups.feature import dispatch_group
            return dispatch_group(self.app,{'group_id':body['group_id'],'session_id':sid,
                'seat_id':body.get('seat_id'),'expected_version':body.get('group_expected_version')},auth,
                lambda admitted:self.chat(request,sid,group_admission=admitted))
'''
NEW='''        if group_admission is None:
            # Derive group scope from Core's trusted session mapping, not a
            # browser-supplied group_id which can be omitted or substituted.
            from server.features.groups.feature import dispatch_group, group_for_session
            group = group_for_session(self.app, auth, sid)
            if group is not None or body.get('group_id'):
                if group is None or body.get('group_id') != group['group_id']:
                    raise ApiError(403,'GROUP_BINDING_REQUIRED','Group session requires its current group binding')
                if group['state'] != 'active':
                    raise ApiError(410,'GROUP_UNAVAILABLE','Group is not active')
                return dispatch_group(self.app,{'group_id':group['group_id'],'session_id':sid,
                    'seat_id':body.get('seat_id'),'expected_version':body.get('group_expected_version')},auth,
                    lambda admitted:self.chat(request,sid,group_admission=admitted))
'''

def omitted_group(self):
    group=self.group()
    item=self.api('PATCH','items/'+group['group_id'],dict(members=['seat.b'],expected_version=1,request_key='remove'))[1]['item']
    client=self.bind_chat()
    with self.assertRaises(ApiError) as denied:
        self.app.handle(Request('POST','/api/features/target_role/sessions/'+item['session_id']+'/chat/stream',{}, {},
            dict(message='Must not bypass membership',seat_id='seat.a',expected_version='registry-fixture-v1')))
    self.assertEqual(denied.exception.code,'GROUP_BINDING_REQUIRED')
    self.assertEqual(denied.exception.status,403)
    self.assertEqual(client.opener.calls,[])


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--with-requested-patch',action='store_true');args=parser.parse_args()
    source=ROOT.parent/'U01/server/features/target_role/feature.py'
    text=source.read_text()
    if OLD in text:
        patched=text.replace(OLD,NEW,1)
        (ROOT/'tests/features/groups/u01-membership-binding.patch').write_text(''.join(difflib.unified_diff(text.splitlines(True),patched.splitlines(True),fromfile='a/server/features/target_role/feature.py',tofile='b/server/features/target_role/feature.py',n=2)))
    elif NEW in text:
        patched=text
    else:
        raise RuntimeError('U01 changed; review exact patch before rerunning')
    if args.with_requested_patch:
        module=types.ModuleType('server.features.target_role.u02_requested_patch')
        module.__package__='server.features.target_role'
        module.__file__=str(source)
        exec(compile(patched,str(source)+' [U02 requested patch overlay]','exec'),module.__dict__)
        consumer.register_chat=module.register
    consumer.ConsumerTests.test_group_id_cannot_be_omitted=omitted_group
    buffer=io.StringIO()
    result=unittest.TextTestRunner(stream=buffer,verbosity=2).run(unittest.TestSuite([consumer.ConsumerTests('test_group_id_cannot_be_omitted')]))
    mode='requested-patch' if args.with_requested_patch else 'current-u01'
    output=buffer.getvalue()+'source_mode='+mode+'\n'
    evidence=ROOT/'tests/features/groups/evidence'
    (evidence/('binding-'+mode+'.log')).write_text(output)
    (evidence/('binding-'+mode+'.json')).write_text(json.dumps({'status':'PASS' if result.wasSuccessful() else 'FAIL','stage':'actual_u01_session_group_binding_regression','exit_status':0 if result.wasSuccessful() else 1,'source_mode':mode,'expected':'group_id omission is rejected before any native admission','actual':output,'evidence_level':'actual U01 consumer + U02/Core; native HTTP fixture; requested patch is temporary only' if args.with_requested_patch else 'actual unmodified U01 consumer + U02/Core; native HTTP fixture'},indent=2))
    print(output)
    raise SystemExit(0 if result.wasSuccessful() else 1)

if __name__=='__main__':main()
