import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from adapters.secretary_school import core_runtime


class CleanupTests(unittest.TestCase):
    def test_unstarted_core_never_shutdown_and_closes_writer(self):
        self.assertTrue(hasattr(core_runtime,'close_unstarted_core'),'unstarted cleanup missing')
        worker, host, store=Mock(),Mock(),Mock()
        core=SimpleNamespace(_sock_server=worker,_host_sock_server=host,store=store,socket_path='',_host_socket_path='')
        core_runtime.close_unstarted_core(core)
        worker.shutdown.assert_not_called();host.shutdown.assert_not_called()
        worker.server_close.assert_called_once();host.server_close.assert_called_once();store.close.assert_called_once()

    def test_broker_setup_failure_closes_unstarted_core_without_exposure(self):
        from unittest.mock import patch
        import os
        from adapters.secretary_school.tests import test_runtime as fixture
        # Core construction/bind is separately covered by the socket suite. Here
        # inject the allocated unstarted listeners to force later broker failure.
        worker,host=Mock(),Mock()
        store=Mock();store._lock=__import__('threading').RLock()
        store.conn.execute.return_value.fetchall.return_value=[]
        core=SimpleNamespace(_sock_server=worker,_host_sock_server=host,store=store,
          services=SimpleNamespace(release=Mock(),clock=Mock()),start=Mock(),stop=Mock())
        config={'source_root':str(__import__('pathlib').Path(core_runtime.__file__).resolve().parents[2]),'school_user':'school','core_turn_key_file':'synthetic','owner':'owner','chat':'chat',
          'release':{'root':'/tmp/release','targets':{'mimi-secretary':'/tmp/target'},'hermes_python':'/tmp/python',
                     'hermes_source':'/tmp/source','tools':[],'scenario_command':['/tmp/probe']},
          'core':{'db':'db','blobs':'blobs','socket':'worker','host_socket':'host'},'broker_socket':'broker','usage_spool':'usage'}
        with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
             patch.object(core_runtime,'load_key',return_value=b'a'*32), \
             patch.object(core_runtime,'TrustedScenarioCommand') as scenario, patch.object(core_runtime,'release_factory'), \
             patch.object(core_runtime,'UsageSink') as sink, \
             patch('assisthub_core.server.CoreServer',return_value=core), \
             patch.object(core_runtime,'BrokerServer',side_effect=PermissionError('setup refused')):
            with self.assertRaises(PermissionError):core_runtime.build_runtime(config,provider_env={})
            sink.return_value.directory.glob.return_value=[]
            scenario.call_args.kwargs['replay']()
            sink.assert_called_once_with(store.record_usage, config['usage_spool'])
            sink.return_value.replay.assert_called_once_with()
            sink.return_value.directory.glob.return_value=['pending.json']
            with self.assertRaisesRegex(RuntimeError,'scenario_usage_replay_pending'):
                scenario.call_args.kwargs['replay']()
        core.start.assert_not_called();core.stop.assert_not_called()
        store.close.assert_called_once();worker.server_close.assert_called_once();host.server_close.assert_called_once()
