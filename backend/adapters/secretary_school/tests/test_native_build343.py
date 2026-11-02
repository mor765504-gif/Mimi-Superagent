"""Actual runtime/Core constructor with synthetic school uid, not an OS UID test."""
import os,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
from adapters.secretary_school import core_runtime as r
class BuildTest(unittest.TestCase):
 def test_real_build_does_not_open_school_mm_paths(self):
  with tempfile.TemporaryDirectory(prefix='b343-') as d:
   root=Path(d).resolve();repo=Path(r.__file__).resolve().parents[2]
   config=dict(source_root=str(repo),school_user='synthetic-school',core_turn_key_file='ignored',owner='owner',chat='chat',broker_socket=str(root/'b'),usage_spool=str(root/'spool'),material_authority=True,core=dict(db=str(root/'db'),blobs=str(root/'blobs'),socket=str(root/'w'),host_socket=str(root/'h')),asr_completion=dict(mm_root=str(root/'school-inaccessible'),mm_control_root=str(root/'school-inaccessible-control')),release=dict(root=str(root),targets={},hermes_python='python',hermes_source=str(root),tools={},scenario_command=['test']))
   with patch.object(r.pwd,'getpwnam',return_value=types.SimpleNamespace(pw_uid=os.geteuid()+1)),patch.object(r,'load_key',return_value=b'x'*32),patch.object(r,'HermesDiscovery'),patch.object(r,'release_factory',return_value=lambda *a,**k:None),patch.object(r,'TrustedScenarioCommand'),patch.object(r,'BoundConfirmations'),patch('assisthub_core.skills_release.runtime.refresh_visibility'):
    core,ipc=r.build_runtime(config,provider_env={})
    try:
     self.assertIsNone(core.services.asr_completion.jobs)
     self.assertIsNotNone(ipc.server.delegated_completion)
     self.assertFalse((root/'school-inaccessible').exists())
    finally:ipc.server.server_close();ipc.path.unlink();r.close_unstarted_core(core)
if __name__=='__main__':unittest.main(verbosity=2)
