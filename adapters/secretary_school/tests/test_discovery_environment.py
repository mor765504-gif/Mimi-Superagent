"""Synthetic target homes only; never invoke the installed Hermes probe."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.secretary_school import discovery


class DiscoveryEnvironmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'target'
        self.home.mkdir()
        self.config = self.home / 'config.yaml'
        self.config.write_text('{}')
        self.native = discovery.HermesDiscovery(Path(temp.name) / 'release',
            {'default': self.home}, python='synthetic-python', hermes_source='synthetic-source')

    def error_type(self):
        self.assertTrue(hasattr(discovery, 'NativeDiscoveryEnvironmentError'))
        return discovery.NativeDiscoveryEnvironmentError

    def test_unreadable_config_prevents_subprocess(self):
        self.config.chmod(0)
        self.addCleanup(self.config.chmod, 0o600)
        with patch.object(discovery.subprocess, 'run') as run:
            with self.assertRaisesRegex(self.error_type(), 'target_config_unreadable'):
                self.native._probe('default', 'meeting-brief')
            run.assert_not_called()

    def test_untraversable_home_prevents_subprocess(self):
        self.home.chmod(0)
        self.addCleanup(self.home.chmod, 0o700)
        with patch.object(discovery.subprocess, 'run') as run:
            with self.assertRaisesRegex(self.error_type(), 'target_home_untraversable'):
                self.native._probe('default', 'meeting-brief')
            run.assert_not_called()

    def test_missing_config_prevents_subprocess(self):
        self.config.unlink()
        with patch.object(discovery.subprocess, 'run') as run:
            with self.assertRaisesRegex(self.error_type(), 'target_config_unreadable'):
                self.native._probe('default', 'meeting-brief')
            run.assert_not_called()

    def test_probe_failures_are_environment_errors(self):
        cases = [
            (subprocess.TimeoutExpired('synthetic', 30), 'native_discovery_timeout'),
            (OSError('synthetic private diagnostic'), 'native_discovery_unavailable'),
            (SimpleNamespace(returncode=1, stdout='private output'), 'native_discovery_unavailable'),
            (SimpleNamespace(returncode=0, stdout='not json'), 'native_discovery_unavailable'),
            (SimpleNamespace(returncode=0, stdout='[]'), 'native_discovery_unavailable'),
            (SimpleNamespace(returncode=0, stdout='{"success":false}'), 'native_discovery_unavailable'),
        ]
        for result, reason in cases:
            with self.subTest(reason=reason, result=type(result).__name__):
                kwargs = {'side_effect': result} if isinstance(result, Exception) else {'return_value': result}
                with patch.object(discovery.subprocess, 'run', **kwargs):
                    with self.assertRaisesRegex(self.error_type(), reason):
                        self.native._probe('default', 'meeting-brief')

    def test_readable_config_retains_successful_probe(self):
        probe = {'success': True, 'listed': False}
        with patch.object(discovery.subprocess, 'run', return_value=SimpleNamespace(
                returncode=0, stdout=json.dumps(probe))):
            self.assertEqual(self.native._probe('default', 'meeting-brief'), probe)
