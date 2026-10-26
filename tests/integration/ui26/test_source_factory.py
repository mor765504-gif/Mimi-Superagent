"""Host construction/capability fences. Account HTTP observation is a fixture."""
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT),str(ROOT/'.local/backend'),str(ROOT/'.local/backend/core'),str(ROOT/'.local/backend/deploy/mimi-bili')]


class SourceFactory(unittest.TestCase):
    def test_actual_bridge_config_and_installed_write_capability_keep_grants_separate(self):
        from deploy.mimi_cli.ui26_host import bind_connection_sources,bili_job_factory
        from adapters.ui26_connections import ConnectionService,ConnectionError,RemoteWecomSource
        from deploy.hermes.ui26_connections_bridge import BridgeClient
        from assisthub_core.store import Store
        from bili_api import BiliAPI
        scope=('isolated-owner','isolated-profile');api=BiliAPI()
        with tempfile.TemporaryDirectory(prefix='u26-sources-',dir='/tmp') as directory:
            root=Path(directory);round_path=root/'bili_round.py';round_path.write_text("raise RuntimeError('must not run external job')")
            config={scope:{'wecom':dict(path=root/'native.sock',selector='native-wecom',profile=scope[1],bot_id='isolated-bot',trusted_server_uids=[os.getuid()],socket_group_gid=os.getgid()),
                'bilibili':dict(cookie_reader=lambda:'explicit-account-http-fixture',account_id='123',api_account_id='123',api=api,lifecycle=SimpleNamespace(enabled=lambda:True,activate=lambda enabled:None),http=lambda *args:(200,dict(code=0,data=dict(isLogin=True,mid=123))))}}
            sources=bind_connection_sources(config);bridge=sources[scope]['wecom']
            self.assertIsInstance(bridge,RemoteWecomSource);self.assertIsInstance(bridge.client,BridgeClient)
            self.assertEqual(bridge.client.profile,scope[1]);self.assertEqual(bridge.client.trusted_server_uids,frozenset([os.getuid()]))
            bili=sources[scope]['bilibili'];self.assertEqual(bili.installed_operations['collect'],api.collect);self.assertEqual(bili.installed_operations['follow'],api.follow)
            self.assertEqual(bili.probe()['permissions'],['read','collect','follow'])
            store=Store(root/'core.db',root/'blobs')
            try:
                identity=dict(authenticated=True,principal=scope[0],profile=scope[1])
                service=ConnectionService(store,{scope:{'bilibili':bili}},{scope:{'bilibili':('read','connect')}})
                current=next(s for s in service.list(identity)['sources'] if s['source']=='bilibili')
                service.action(identity,dict(source='bilibili',operation='connect',request_key='install-fixture-binding',expected_version=current['version']))
                service.read_binding(identity,'bilibili',permission='read')
                with self.assertRaises(ConnectionError):service.read_binding(identity,'bilibili',permission='collect')
                factory=bili_job_factory({'connections':service},preferences=object(),identity_provider=lambda:identity,account_mid='123',round_path=round_path)
                self.assertTrue(factory['authorized'](scope[0],'browse'))
                with self.assertRaises(ConnectionError):factory['authorized'](scope[0],'follow')
                self.assertEqual(factory['round_path'],round_path)
                self.assertEqual(round_path.read_text(),"raise RuntimeError('must not run external job')")
            finally:store.close()
            wrong={scope:{'bilibili':{**config[scope]['bilibili'],'api_account_id':'456'}}}
            with self.assertRaisesRegex(ValueError,'account_mismatch'):bind_connection_sources(wrong)


if __name__=='__main__':unittest.main()
