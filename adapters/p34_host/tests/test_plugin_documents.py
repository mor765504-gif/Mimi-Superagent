import importlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch


class PluginDocumentsTests(unittest.TestCase):
    def test_hook_warnings_keep_reason_and_type_without_exception_details(self):
        plugin=importlib.import_module('deploy.hermes.plugins.default_ingress')
        for error,reason in ((ValueError('wecom_chat_id_required'),'wecom_chat_id_required'),
                             (RuntimeError('secret=do-not-log'),'ingress_failure')):
            with patch.object(plugin,'session_value',return_value='default'), \
                 patch.object(plugin,'identity',side_effect=error), \
                 patch.object(plugin,'tool_names',return_value={'fixture':'research_public'}), \
                 self.assertLogs(plugin.logger,level='WARNING') as logs:
                self.assertIn('可信入口不可用',plugin.pre_llm_call('private text')['context'])
                self.assertEqual(plugin.pre_tool_call('fixture',{})['action'],'block')
            self.assertEqual(len(logs.output),2)
            for hook,record in zip(('pre_llm_call','pre_tool_call'),logs.output):
                self.assertIn(hook,record)
                self.assertIn('exception='+type(error).__name__,record)
                self.assertIn('reason='+reason,record)
                self.assertNotIn('secret=',record)
                self.assertNotIn('private text',record)

    def setUp(self):
        for p in (patch.object(socket.socket,'connect',side_effect=AssertionError('network forbidden')),
                  patch.object(socket,'getaddrinfo',side_effect=AssertionError('DNS forbidden'))):
            p.start(); self.addCleanup(p.stop)
        self.assertIsNotNone(importlib.util.find_spec('adapters.p34_host.documents'), 'current-chat documents port is missing')
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name).resolve()
    def test_documents_credentials_current_chat_and_readback_no_resend(self):
        from adapters.p34_host.documents import LarkDocuments
        calls=[]
        class Transport:
            def request(self,method,path,**kwargs):
                calls.append((method,path,kwargs))
                if 'auth/' in path:return {'tenant_access_token':'synthetic','code':0}
                if path.endswith('/files'):return {'code':0,'data':{'file_key':'file-1'}}
                if method=='POST':return {'code':0,'data':{'message_id':'msg-1'}}
                return {'code':0,'data':{'items':[{'message_id':'msg-1','chat_id':'chat','msg_type':'file','body':{'content':json.dumps({'file_key':'file-1'})}}]}}
        env=self.root/'documents.env'; env.write_text('P34_LARK_APP_ID=synthetic\nP34_LARK_APP_SECRET=synthetic\n'); env.chmod(0o600)
        docs=LarkDocuments(chat='chat',credential_file=env,state_dir=self.root/'receipts',transport=Transport())
        fid=docs.upload_document(b'pdf','application/pdf','delivery-1')
        with self.assertRaises(ValueError): docs.send_document(fid,'other','delivery-1')
        outcome=docs.send_document(fid,'chat','delivery-1'); self.assertEqual(outcome['status'],'sent')
        self.assertEqual(docs.readback('delivery-1','chat')['status'],'sent')
        docs2=LarkDocuments(chat='chat',credential_file=env,state_dir=self.root/'receipts',transport=Transport())
        self.assertEqual(docs2.send_document(fid,'chat','delivery-1')['status'],'sent')
        self.assertEqual(len([c for c in calls if c[0]=='POST' and c[1].startswith('/im/v1/messages')]),1)
        with patch.dict(os.environ,{'P34_LARK_APP_SECRET':'ambient-secret'}):
            env.unlink()
            with self.assertRaises((ValueError,RuntimeError,OSError)): LarkDocuments(chat='chat',credential_file=env,state_dir=self.root/'other',transport=Transport())
    def test_uncertain_send_claim_survives_transport_failure(self):
        from adapters.p34_host.documents import LarkDocuments
        env=self.root/'documents.env'; env.write_text('P34_LARK_APP_ID=s\nP34_LARK_APP_SECRET=s\n'); env.chmod(0o600)
        sends=[]
        class Transport:
            def request(self,method,path,**kw):
                if 'auth/' in path:return {'tenant_access_token':'s','code':0}
                if path.endswith('/files'):return {'code':0,'data':{'file_key':'f'}}
                sends.append(1); raise TimeoutError()
        docs=LarkDocuments(chat='chat',credential_file=env,state_dir=self.root/'receipts',transport=Transport())
        fid=docs.upload_document(b'pdf','application/pdf','d')
        with self.assertRaises(TimeoutError): docs.send_document(fid,'chat','d')
        self.assertEqual(docs.send_document(fid,'chat','d')['status'],'unknown'); self.assertEqual(sends,[1])
    def test_default_plugin_modifies_exact_tool_with_signed_bridge_and_strips_forgery(self):
        plugin=importlib.import_module('deploy.hermes.plugins.default_ingress')
        current={'HERMES_SESSION_PROFILE':'default','HERMES_SESSION_PLATFORM':'lark','HERMES_SESSION_USER_ID':'owner',
                 'HERMES_SESSION_CHAT_ID':'chat','HERMES_SESSION_MESSAGE_ID':'message'}
        seen=[]
        class Bridge:
            def register_turn(self,who,text):seen.append(('turn',who,text))
            def issue(self,who,name,args):seen.append(('issue',who,name,args)); return {'seal':'host'}
        with patch.object(plugin,'session_value',lambda k:current.get(k)),patch.object(plugin,'bridge',lambda:Bridge()),patch.object(plugin,'tool_names',lambda:{'mcp__public_research__inspect_github':'inspect_github'}):
            plugin.pre_llm_call(user_message='hello')
            gate=plugin.pre_tool_call(tool_name='mcp__public_research__inspect_github',args={'repo':'a/b','_host_ingress':'forged','request_key':'forged'})
            self.assertEqual(gate['action'],'modify'); self.assertEqual(gate['args']['_host_ingress'],{'seal':'host'})
            self.assertEqual(seen[-1][-1],{'repo':'a/b'})
            self.assertIsNone(plugin.pre_tool_call(tool_name='unrelated_inspect_github',args={}))
            current['HERMES_SESSION_PROFILE']='frugal'
            self.assertIsNone(plugin.pre_tool_call(tool_name='mcp__public_research__inspect_github',args={}))
