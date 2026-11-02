import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class LauncherSourcesTests(unittest.TestCase):
    def test_default_launcher_isolates_environment_and_accepts_default(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.p34_host.launcher'),'default launcher missing')
        from adapters.p34_host.launcher import main
        with tempfile.TemporaryDirectory() as d:
            env=Path(d)/'luna.env'; env.write_text('LUNA_PROVIDER=openrouter\nLUNA_MODEL=fixture/model\nOPENROUTER_API_KEY=synthetic\n'); env.chmod(0o600)
            with patch('os.execve') as execute,patch.dict('os.environ',{'HERMES_SESSION_MESSAGE_ID':'stale','P34_LARK_APP_SECRET':'ambient'}):
                main(['--env-file',str(env),'--server','public-research','--bootstrap','assisthub_p34_host:default_research',
                      '--socket','/unused','--scope','default','--host-path','/audited/host'])
                args=execute.call_args.args
                self.assertIn('default',args[1]); self.assertNotIn('HERMES_SESSION_MESSAGE_ID',args[2])
                self.assertNotIn('P34_LARK_APP_SECRET',args[2]); self.assertEqual(args[2]['OPENROUTER_API_KEY'],'synthetic')
    def test_ia_requires_explicit_rights_and_only_legal_files_selected(self):
        self.assertIsNotNone(importlib.util.find_spec('adapters.p34_host.sources'),'host legal sources missing')
        from adapters.p34_host.sources import LegalArchive
        class Metadata:
            license=None
            def get(self,url,params):
                if 'advancedsearch' in url:return {'response':{'numFound':1,'docs':[{'identifier':'book'}]}}
                return {'metadata':dict(title='Book',creator=['Author'],licenseurl=self.license),
                        'files':[{'name':'book.epub'},{'name':'book_preview.pdf'}]}
        metadata=Metadata(); source=LegalArchive(metadata)
        self.assertEqual(source.search({'title':'Book'}).candidates[0]['access_kind'],'metadata_only')
        metadata.license='https://creativecommons.org/publicdomain/mark/1.0/'
        page=source.search({'title':'Book'})
        self.assertEqual(page.candidates[0]['access_kind'],'direct_download')
        self.assertEqual(page.candidates[1]['access_kind'],'preview')
        metadata.license='https://copyright.example/all-rights-reserved'
        self.assertTrue(all(c['download_url'] is None for c in source.search({'title':'Book'}).candidates))

    def test_installation_shim_discovery_and_tools_refuse_unverified_core_mapping(self):
        import os
        import socket
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            shim=root/'assisthub_p34_host.py'
            shim.write_text((Path.cwd()/'deploy/hermes/p34wire/host_bootstrap.sample.py').read_text())
            key=root/'key'; key.write_bytes(b'x'*32); key.chmod(0o600)
            cfg=root/'host.json'; cfg.write_text(json.dumps({'identity':{'owner':'owner','chat':'chat','profile':'default','scope':'default'},
                'key_file':str(key),'state_dir':str(root/'state'),'document_env':str(root/'absent.env')})); cfg.chmod(0o600)
            script="""
import asyncio,json,socket,sys
from pathlib import Path
socket.socket.connect=lambda *a: (_ for _ in ()).throw(AssertionError('TCP forbidden'))
socket.getaddrinfo=lambda *a: (_ for _ in ()).throw(AssertionError('DNS forbidden'))
from adapters.p34_host import assisthub_p34_host as canonical
canonical.CONFIG_PATH=Path(sys.argv[1])
import assisthub_p34_host as shim
from adapters.resources.mcp_bootstrap import StdioBinding
for name in ('default_research','default_ebooks'):
 b=getattr(shim,name)(socket_path='/unused',scope='default',env={})
 assert isinstance(b,StdioBinding) and b.trusted_ingress() is None
 listing=asyncio.run(b.handler.handle({'id':1,'method':'tools/list'}))
 assert listing['result']['tools']
 tool=listing['result']['tools'][0]['name']
 r=asyncio.run(b.handler.handle({'id':2,'method':'tools/call','params':{'name':tool,'arguments':{}}}))
 assert 'error' in r
print('discovery-only: mapping unavailable, tools denied')
"""
            process=subprocess.run([sys.executable,'-c',script,str(cfg)],text=True,capture_output=True,timeout=10,
                env={'PYTHONPATH':os.pathsep.join((str(root),str(Path.cwd()),str(Path.cwd()/'core'))),'PYTHONDONTWRITEBYTECODE':'1'})
            self.assertEqual(process.returncode,0,process.stderr)
            self.assertIn('tools denied',process.stdout)
