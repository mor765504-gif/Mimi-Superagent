"""Synthetic approval + real local spool; never a notifier network or executor."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
import daemon
import redact
from adapters.notify.factory import get_notifier


class ApprovalCodeIsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='a8-isolation-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.spool = self.root / 'private-outbox'
        self.public = self.root / 'public'
        self.public.mkdir()
        self.config = self.public / 'status.conf'
        self.config.write_text('healthy=1\npublic_reference=123456\n')
        self.notifier = get_notifier(environ={
            'ASSISTHUB_NOTIFY_BACKEND': 'wecom',
            'ASSISTHUB_WECOM_OUTBOX': str(self.spool),
        }, source='sre-agent')
        self.runner = Mock(side_effect=AssertionError('request must not run commands'))
        self.ops = daemon.Ops(runner=self.runner, notifier=self.notifier,
                              guard=lambda: redact.SecretGuard(), state_repo=self.public)
        self.ops.execute = Mock(side_effect=AssertionError('request must not execute'))
        self.ops.receipt = Mock()
        self.network = patch('socket.socket', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.response = self.ops.handle({'op': 'request_action', 'args': {
            'action': 'restart_service', 'unit': 'synthetic.service',
        }})
        self.assertTrue(self.response['ok'], 'synthetic enqueue failed')
        self.queued = next((self.spool / 'new').glob('*.json'))
        envelope = json.loads(self.queued.read_text())
        self.code = re.search(r'审批码 (\d{6})', envelope['body']['content']).group(1)
        self.pid = self.response['result']['pending_id']
        self.assertTrue(envelope.get('sensitive') is True)
        self.assertTrue(envelope['to'] == 'owner' and envelope['dedupe_key'] is None)
        self.assertTrue(self.code not in json.dumps(self.response), 'request exposed approval')
        self.runner.assert_not_called()
        self.ops.execute.assert_not_called()

    def read(self, path, **args):
        return self.ops.handle({'op': 'read_file', 'args': {'path': str(path), **args}})

    def inspect(self, argv):
        # Only these deterministic, local readers may run. Git is never executed.
        def local_reader(command, timeout=60):
            if command[0] not in {'cat', 'head', 'tail', 'grep', 'diff'}:
                raise AssertionError('unexpected content runner')
            return daemon.default_runner(command, timeout=timeout)
        self.ops.run = local_reader
        return self.ops.handle({'op': 'inspect', 'args': {'argv': argv}})

    def assert_isolated(self, response):
        # Boolean assertions deliberately omit both response and code diagnostics.
        self.assertTrue(self.code not in json.dumps(response), 'queued approval leaked')
        self.assertTrue(response['ok'] is False, 'private payload read was permitted')

    def test_queued_read_file_is_denied_including_partial_lines(self):
        self.assert_isolated(self.read(self.queued))
        self.assert_isolated(self.read(self.queued, start_line=1, lines=1))

    def test_inspect_cat_and_partial_bytes_are_denied_before_runner(self):
        for argv in (['cat', str(self.queued)], ['head', '-c', '64', str(self.queued)],
                     ['tail', '-c', '8', str(self.queued)]):
            with self.subTest(tool=argv[0]):
                self.assert_isolated(self.inspect(argv))
        self.ops.run = self.runner
        self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {
            'argv': ['head', '-c', '1', str(self.queued)]}}))
        self.runner.assert_not_called()

    def test_recursive_ancestor_grep_and_diff_are_denied(self):
        empty = self.root / 'empty'
        empty.mkdir()
        for argv in (['grep', '-R', '审批码', str(self.spool)],
                     ['grep', '-R', '审批码', str(self.root)],
                     ['diff', '-r', str(empty), str(self.root)]):
            with self.subTest(tool=argv[0], operand=argv[-1]):
                self.assert_isolated(self.inspect(argv))
        # Never scan the real root, including when exercising the old daemon.
        self.ops.run = self.runner
        self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {
            'argv': ['grep', '-R', '审批码', '/']}}))
        self.runner.assert_not_called()

    def test_symlink_file_directory_and_ancestor_aliases_are_denied(self):
        file_alias = self.public / 'alias.json'
        file_alias.symlink_to(self.queued)
        dir_alias = self.public / 'alias-dir'
        dir_alias.symlink_to(self.spool, target_is_directory=True)
        ancestor_alias = self.root / 'parent-alias'
        ancestor_alias.symlink_to(self.root, target_is_directory=True)
        for path in (file_alias, dir_alias / 'new' / self.queued.name,
                     ancestor_alias / 'private-outbox' / 'new' / self.queued.name):
            self.assert_isolated(self.read(path))
            self.assert_isolated(self.inspect(['cat', str(path)]))
        self.assert_isolated(self.inspect(['grep', '-R', '审批码', str(ancestor_alias)]))
        # A recursive tree outside the outbox can contain an alias into it.
        self.assert_isolated(self.inspect(['grep', '-R', '审批码', str(self.public)]))

    def test_relative_implicit_and_attached_option_paths_are_denied(self):
        with patch('os.getcwd', return_value=str(self.spool / 'new')):
            for argv in (['cat', self.queued.name], ['grep', '-R', '审批码']):
                self.ops.run = self.runner
                self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {'argv': argv}}))
        # Validate before running any command, including allowed git spellings.
        for argv in (['grep', '-f' + str(self.queued), str(self.config)],
                     ['grep', '-rf' + str(self.queued), str(self.config)],
                     ['grep', '--file=' + str(self.queued), str(self.config)],
                     ['grep', '--reg=审批码', str(self.queued)],
                     ['git', 'diff', '--no-index', str(self.public), str(self.spool)],
                     ['git', '-C', str(self.spool), 'diff']):
            self.ops.run = self.runner
            self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {'argv': argv}}))
        self.runner.assert_not_called()

    def test_file_clustered_attached_and_abbreviated_magic_inputs_are_denied(self):
        for options in (['-m', str(self.queued)], ['-cm', str(self.queued)],
                        ['-cm' + str(self.queued)], ['-bNm' + str(self.queued)],
                        ['-M' + str(self.queued)], ['--magic-fi', str(self.queued)],
                        ['--magic=' + str(self.queued)],
                        ['-m', str(self.config) + ':' + str(self.queued)]):
            with self.subTest(options=options):
                self.ops.run = self.runner
                response = self.ops.handle({'op': 'inspect', 'args': {
                    'argv': ['file', *options, str(self.config)]}})
                self.assert_isolated(response)
                self.runner.assert_not_called()

    def test_file_files_from_modes_are_rejected_before_any_runner(self):
        public_list = self.public / 'filenames'
        public_list.write_text(str(self.queued) + '\n')
        for path in (self.queued, public_list):
            for options in (['-f', str(path)], ['-nf', str(path)],
                            ['-nf' + str(path)], ['-Nf' + str(path)],
                            ['-bNf' + str(path)], ['--files-from', str(path)],
                            ['--files-fr=' + str(path)], ['--files', str(path)],
                            ['-nf-'], ['--files-from=-']):
                with self.subTest(options=options):
                    runner = Mock(return_value=(0, 'synthetic filename output'))
                    self.ops.run = runner
                    response = self.ops.handle({'op': 'inspect', 'args': {
                        'argv': ['file', *options]}})
                    self.assert_isolated(response)
                    self.assertIn('files-from', response['error'])
                    runner.assert_not_called()

    def test_file_public_magic_plus_public_list_cannot_print_private_payload(self):
        magic = self.public / 'printing.magic'
        magic.write_text('0 regex .* %s\n')
        # Use explicit synthetic text so platform-specific JSON classification
        # cannot hide the arbitrary-content printing capability of this magic.
        payload = self.spool / 'synthetic-payload'
        payload.write_text('SYNTHETIC_APPROVAL=' + self.code + '\n')
        public_list = self.public / 'filenames'
        public_list.write_text(str(payload) + '\n')
        # On the vulnerable daemon this composition prints the private payload.
        # Only synthetic paths exist here; boolean assertions omit its contents.
        runner = Mock(side_effect=daemon.default_runner)
        self.ops.run = runner
        response = self.ops.handle({'op': 'inspect', 'args': {
            'argv': ['file', '-m', str(magic), '-f', str(public_list)]}})
        self.assert_isolated(response)
        self.assertIn('files-from', response['error'])
        runner.assert_not_called()
        self.ops.execute.assert_not_called()

    def test_file_implicit_compiled_magic_alias_is_guarded(self):
        magic = self.public / 'alias.magic'
        magic.write_text('0 string public public\n')
        Path(str(magic) + '.mgc').symlink_to(self.queued)
        self.ops.run = self.runner
        self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {
            'argv': ['file', '-m', str(magic), str(self.config)]}}))
        self.runner.assert_not_called()

    def test_file_unsupported_options_and_stdin_are_rejected(self):
        for options in (['--future-input=' + str(self.config)], ['-Q', str(self.config)],
                        ['-C', '-m', str(self.config)], ['--comp', str(self.config)],
                        ['-'], ['-m', '-', str(self.config)]):
            with self.subTest(options=options):
                runner = Mock(return_value=(0, 'unsupported input was executed'))
                self.ops.run = runner
                response = self.ops.handle({'op': 'inspect', 'args': {
                    'argv': ['file', *options]}})
                self.assert_isolated(response)
                runner.assert_not_called()

    def test_file_ordinary_public_classification_brief_and_mime_survive(self):
        magic = self.public / 'public.magic'
        magic.write_text('0 string healthy PUBLIC_STATUS\n')
        for options in ([], ['-b'], ['--mime'], ['--mime-type'], ['-bi'],
                        ['-bN', '-m' + str(magic)], ['--mag=' + str(magic)],
                        ['-F', '/'], ['--', str(self.config)]):
            with self.subTest(options=options):
                runner = Mock(side_effect=daemon.default_runner)
                self.ops.run = runner
                response = self.ops.handle({'op': 'inspect', 'args': {
                    'argv': ['file', *options, str(self.config)]}})
                self.assertTrue(response['ok'])
                self.assertTrue('exit ' not in response['result'], 'public classification failed')
                runner.assert_called_once()
                if any(str(magic) in option for option in options):
                    self.assertIn('PUBLIC_STATUS', response['result'])

    def test_checksum_public_manifest_cannot_probe_private_candidate(self):
        candidate = self.spool / 'synthetic-candidate'
        candidate.write_text(self.code)
        for command, digest in (('md5sum', hashlib.md5), ('sha256sum', hashlib.sha256)):
            with self.subTest(command=command):
                manifest = self.public / (command + '.manifest')
                manifest.write_text(digest(self.code.encode()).hexdigest() + '  ' + str(candidate) + '\n')
                # A public manifest is a guess oracle: matching bytes produce OK.
                runner = Mock(side_effect=daemon.default_runner)
                self.ops.run = runner
                self.assert_isolated(self.ops.handle({'op': 'inspect', 'args': {
                    'argv': [command, '-c', str(manifest)]}}))
                runner.assert_not_called()

    def test_checksum_and_wc_indirect_option_spellings_are_rejected(self):
        public_list = self.public / 'filenames0'
        public_list.write_bytes(os.fsencode(self.queued) + b'\x00')
        for command, options in (
                ('md5sum', ['-bc']), ('sha256sum', ['-tc']),
                ('sha256sum', ['--check']), ('sha256sum', ['--ch']),
                ('sha256sum', ['--c']), ('sha256sum', ['--check=' + str(self.config)]),
                ('wc', ['--files0-from', str(public_list)]),
                ('wc', ['--files0-from=' + str(self.queued)]),
                ('wc', ['--files0=' + str(public_list)]), ('wc', ['--f=-'])):
            with self.subTest(command=command, options=options):
                runner = Mock(return_value=(0, 'indirect content read'))
                self.ops.run = runner
                response = self.ops.handle({'op': 'inspect', 'args': {
                    'argv': [command, *options, str(self.config)]}})
                self.assert_isolated(response)
                self.assertIn('indirect', response['error'])
                runner.assert_not_called()

    def test_checksum_and_wc_ordinary_public_reads_survive(self):
        for argv in (['md5sum', str(self.config)], ['sha256sum', str(self.config)],
                     ['wc', '-c', str(self.config)], ['wc', '-l', str(self.config)]):
            with self.subTest(command=argv[0]):
                runner = Mock(side_effect=daemon.default_runner)
                self.ops.run = runner
                response = self.ops.handle({'op': 'inspect', 'args': {'argv': argv}})
                self.assertTrue(response['ok'])
                self.assertTrue('exit ' not in response['result'], 'public reader failed')
                runner.assert_called_once()
        # An option-looking operand after -- is a filename, not an input mode.
        for command, name in (('wc', '--files0-from'), ('sha256sum', '--check')):
            with patch('os.getcwd', return_value=str(self.public)):
                self.ops.run = Mock(return_value=(0, 'public filename'))
                self.assertTrue(self.ops.handle({'op': 'inspect', 'args': {
                    'argv': [command, '--', name]}})['ok'])
                self.ops.run.assert_called_once()

    def test_configured_alias_and_existing_payloads_after_restart_are_private(self):
        alias = self.root / 'configured-outbox'
        alias.symlink_to(self.spool, target_is_directory=True)
        with patch.dict(os.environ, {'ASSISTHUB_WECOM_OUTBOX': str(alias)}):
            # No active pending dictionary is needed to guard queued envelopes.
            restarted = daemon.Ops(runner=self.runner, notifier=None,
                                   guard=lambda: redact.SecretGuard())
        self.assert_isolated(restarted.handle({'op': 'read_file', 'args': {'path': str(self.queued)}}))
        self.assert_isolated(restarted.handle({'op': 'read_file', 'args': {
            'path': str(alias / 'new' / self.queued.name)}}))
        for directory in ('tmp', 'sent', 'failed'):
            copy = self.spool / directory / self.queued.name
            copy.write_bytes(self.queued.read_bytes())
            self.assert_isolated(self.read(copy))
        self.runner.assert_not_called()

    def test_public_reads_status_logs_and_six_digit_numbers_survive(self):
        alias = self.public / 'public-alias.conf'
        alias.symlink_to(self.config)
        prefix_sibling = self.root / 'private-outbox-public.conf'
        prefix_sibling.write_text('public_reference=123456\n')
        for path in (self.config, alias, prefix_sibling):
            response = self.read(path)
            self.assertTrue(response['ok'])
            self.assertTrue('123456' in response['result'])
            response = self.inspect(['cat', str(path)])
            self.assertTrue(response['ok'])
            self.assertTrue('123456' in response['result'])
        self.assertTrue(self.inspect(['grep', '-R', 'healthy', str(self.public)])['ok'])
        self.config.write_text('public_path=/\npublic_reference=123456\n')
        for argv in (['grep', '-R', '/', str(self.config)],
                     ['grep', '-e', '/', str(self.config)],
                     ['grep', '-Re/', str(self.config)],
                     ['grep', '--reg=/', str(self.config)]):
            response = self.inspect(argv)
            self.assertTrue(response['ok'])
            self.assertTrue('public_path=/' in response['result'])
        self.ops.run = Mock(return_value=(0, 'healthy public_reference=123456'))
        for op in ('service_status', 'logs'):
            response = self.ops.handle({'op': op, 'args': {'unit': 'synthetic.service'}})
            self.assertTrue(response['ok'])
            self.assertTrue('123456' in response['result'])
        self.assertTrue(self.ops.handle({'op': 'list_dir', 'args': {'path': str(self.spool)}})['ok'])

    def test_mirror_symlinks_and_write_diff_cannot_expose_payload(self):
        (self.public / 'STATUS.md').symlink_to(self.queued)
        self.assert_isolated(self.ops.handle({'op': 'overview'}))
        self.assert_isolated(self.ops.handle({'op': 'request_action', 'args': {
            'action': 'write_file', 'path': str(self.queued), 'content': 'synthetic replacement',
        }}))
        self.runner.assert_not_called()
        self.ops.execute.assert_not_called()

    def test_consumer_readability_and_explicit_user_confirmation_are_unchanged(self):
        # Direct daemon/consumer access remains intact; no mode/ACL modifications.
        before = self.queued.stat().st_mode
        self.assert_isolated(self.read(self.queued))
        self.assertTrue(self.code in self.queued.read_text())
        self.assertTrue(before == self.queued.stat().st_mode)
        pending = self.ops.handle({'op': 'pending'})
        self.assertTrue(self.code not in json.dumps(pending), 'pending exposed approval')
        self.ops.execute = Mock(return_value={'exit': 0, 'action': 'restart_service'})
        wrong = self.ops.handle({'op': 'confirm_action', 'args': {'pending_id': self.pid, 'code': 'wrong'}})
        self.assertTrue(wrong['ok'] is False)
        self.ops.execute.assert_not_called()
        result = self.ops.handle({'op': 'confirm_action', 'args': {'pending_id': self.pid, 'code': self.code}})
        self.assertTrue(result['ok'])
        self.ops.execute.assert_called_once_with('restart_service', {'unit': 'synthetic.service'})
        again = self.ops.handle({'op': 'confirm_action', 'args': {'pending_id': self.pid, 'code': self.code}})
        self.assertTrue(again['ok'] is False)
        self.ops.execute.assert_called_once()
        self.runner.assert_not_called()


if __name__ == '__main__':
    unittest.main()
