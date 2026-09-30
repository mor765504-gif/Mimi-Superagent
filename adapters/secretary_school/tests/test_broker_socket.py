"""Actual socket transport; EPERM remains an error, never a fallback/skip."""
import asyncio
import importlib
from pathlib import Path
import tempfile
import subprocess
import os
import sys
import json
import unittest
from adapters.secretary_school.tests import test_runtime as runtime_tests


class BrokerSocketTests(unittest.TestCase):
    setUp = runtime_tests.RuntimeTests.setUp
    call = runtime_tests.RuntimeTests.call
    def test_authenticated_mcp_over_actual_unix_transport(self):
        path=Path(__file__).resolve().parents[1]/'broker.py'
        self.assertTrue(path.is_file(),'broker transport missing')
        transport=importlib.import_module('adapters.secretary_school.broker')
        from adapters.secretary_school.runtime import AuthenticatedBridge
        server=transport.BrokerServer(self.root/'broker.sock',self.broker,school_uid=__import__('os').geteuid())
        server.start(); self.addCleanup(server.stop)

        key=self.root/'turn.key';key.write_bytes(self.key);key.chmod(0o600)
        env=dict(os.environ,SCHOOL_TURN_KEY_FILE=str(key),SCHOOL_OWNER_ID='owner',SCHOOL_CHAT_ID='chat',
            SCHOOL_BROKER_SOCKET=str(self.root/'broker.sock'),PYTHONPATH=str(Path(__file__).resolve().parents[3])+':'+str(Path(__file__).resolve().parents[3]/'core'))
        def mcp(name,args):
            request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}}
            run=subprocess.run([sys.executable,'-B','-m','adapters.secretary_school.mcp_runtime'],env=env,
                input=json.dumps(request)+'\n',capture_output=True,text=True,timeout=120)
            self.assertEqual(run.returncode,0,run.stderr)
            return json.loads(json.loads(run.stdout)['result']['content'][0]['text'])
        args={'_school_turn':self.signer.issue(self.event,'enroll_learning_book',{})}
        result=mcp('enroll_learning_book',args)
        self.assertEqual(result['status'],'ok',result);eid=result['data']['enrollment_id']
        args={'enrollment_id':eid,'batch_limit':1}
        credential=self.signer.issue(self.event,'study_book',args)
        result=mcp('study_book',dict(args,_school_turn=credential))
        self.assertEqual(result['data']['committed_units'],1,result)
        self.assertEqual(mcp('study_book',dict(args,_school_turn=credential))['status'],'failed')
