"""Portable guards only; these are not a Linux cross-UID PASS."""
import contextlib
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.checks import link_intake_linux_probe as probe


class LinuxProbeGuardTests(unittest.TestCase):
    def call(self, args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = probe.main(args)
        return code, json.loads(output.getvalue())

    def test_plan_cannot_start_processes_or_mutate_even_as_root(self):
        with patch.object(probe, 'execute') as execute, patch.object(probe.os, 'geteuid', return_value=0):
            code, result = self.call(['--plan'])
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'not_run')
        self.assertEqual(result['production_changes'], [])
        self.assertEqual(result['external_calls'], 0)
        self.assertFalse(result['platform_acceptance'])
        execute.assert_not_called()

    def test_run_requires_linux_root_and_distinct_accounts_before_dispatch(self):
        for platform, uid, extra, reason in (
            ('darwin', 0, [], 'Linux_required'),
            ('linux', 995, [], 'root_required_for_temporary_ID_isolation'),
            ('linux', 0, ['--core-uid', '995'], 'distinct_existing_nonroot_IDs_required')):
            with self.subTest(reason=reason), patch.object(probe.sys, 'platform', platform), \
                    patch.object(probe.os, 'geteuid', return_value=uid), patch.object(probe, 'execute') as execute:
                code, result = self.call(['--run', *extra])
                self.assertEqual(code, 1)
                self.assertEqual(result, dict(status='not_run', reason=reason))
                execute.assert_not_called()

    def test_optimized_python_cannot_claim_validation_pass(self):
        with patch.object(probe.sys, 'platform', 'linux'), patch.object(probe.os, 'geteuid', return_value=0), \
                patch.object(probe.sys, 'flags', SimpleNamespace(optimize=1)), patch.object(probe, 'execute') as execute:
            code, result = self.call(['--run'])
        self.assertEqual(code, 1)
        self.assertEqual(result, dict(status='not_run', reason='validation_requires_assertions_enabled'))
        execute.assert_not_called()
