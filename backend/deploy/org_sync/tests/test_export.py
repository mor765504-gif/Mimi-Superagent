"""Synthetic fixtures only: no real source export, network, or publication."""
import ast
from contextlib import redirect_stderr
import copy
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export as ex
import sync
import publish

SHA = 'a' * 40
DATE = '2026-10-22T12:00:00Z'
POLICY = {
    'source_repository': 'private-owner/project',
    'replacements': {'private-owner': 'source-owner', 'Alice Private': 'Example User',
                     'alice-machine': 'example-device', 'ou_abcdef1234567890': 'ou_example_1'},
    'allowed_homes': ['/home/mimi', '/Users/fixture'],
}
PROGRESS = {'source_sha': SHA, 'source_main_commit_date': DATE, 'pull_requests': [
    {'number': 2, 'title': 'Pending session/evidence support', 'state': 'OPEN',
     'url': 'https://github.com/private-owner/project/pull/2'},
    {'number': 1, 'title': 'Merge generic core', 'state': 'MERGED',
     'url': 'https://github.com/private-owner/project/pull/1'}]}


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root/'source'
        self.src.mkdir()
        self.names = []

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text, executable=False):
        p = self.src/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if executable:
            p.chmod(0o755)
        self.names.append(name)
        return p

    def run_export(self, output='output', policy=None, progress=None):
        return ex.export(self.src, self.root/output, SHA,
                         PROGRESS if progress is None else progress,
                         POLICY if policy is None else policy, self.names)

    def snapshot(self, path):
        return {p.relative_to(path).as_posix(): (p.read_bytes(), p.stat().st_mode & 0o777)
                for p in path.rglob('*') if p.is_file()}

    def assert_refused(self):
        with self.assertRaises(ex.Refusal):
            self.run_export()
        self.assertFalse((self.root/'output').exists())
        self.assertFalse(list(self.root.glob('.org-sync-*')))


class ExportTests(FixtureCase):
    def test_generic_code_preserved_and_private_paths_excluded(self):
        for n in ('core/session.py', 'core/evidence.py', 'core/profile.py',
                  'sre/state/collect.py', 'deploy/hermes/persona/build.py',
                  'deploy/hermes/persona/tests/fixtures/src/card.json'):
            self.put(n, '{"name": "fixture"}\n' if n.endswith('.json') else 'value = "fixture"\n')
        self.put('vps/production.py', 'private data')
        self.put('docs/evidence/raw.md', 'private data')
        self.put('deploy/org_sync/private-policy.json', 'private data')
        self.put('.github/workflows/owned.yml', 'private data')
        self.put('.github/requirements-ci.txt', 'pytest\n')
        self.put('deploy/app/.env.example', 'API_KEY=${API_KEY}\n')
        self.put('deploy/hermes/persona/card.json', 'PRIVATE PERSONA')
        self.put('untracked.py', 'untracked = True\n')
        self.names.remove('untracked.py')
        self.run_export()
        names = self.snapshot(self.root/'output')
        for n in ('core/session.py', 'core/evidence.py', 'core/profile.py', 'sre/state/collect.py',
                  'deploy/hermes/persona/build.py', 'deploy/hermes/persona/tests/fixtures/src/card.json',
                  '.github/requirements-ci.txt', 'deploy/app/.env.example'):
            self.assertIn(n, names)
        for n in ('vps/production.py', 'docs/evidence/raw.md', 'deploy/org_sync/private-policy.json',
                  '.github/workflows/owned.yml', 'untracked.py'):
            self.assertNotIn(n, names)
        self.assertNotIn(b'PRIVATE PERSONA', names['deploy/hermes/persona/card.json'][0])

    def test_deterministic_byte_identical_and_modes(self):
        self.put('core/run.sh', '#!/bin/bash\necho fixture\n', executable=True)
        self.run_export('one')
        self.run_export('two')
        self.assertEqual(self.snapshot(self.root/'one'), self.snapshot(self.root/'two'))
        self.assertEqual((self.root/'one/core/run.sh').stat().st_mode & 0o777, 0o755)

    def test_sanitize_pii_and_keep_placeholders_fixture_ids_doc_ips(self):
        text = ('Alice Private /Users/alice/project alice-machine alice@personal.org '
                '10.2.3.4 8.8.8.8 192.0.2.1 198.51.100.9 203.0.113.1 127.0.0.1 '
                '${TOKEN} ou_fixture_123456789 ou_abcdef1234567890 private-owner '
                'https://github.com/private-owner/project/pull/2')
        self.put('docs/example.md', text)
        self.run_export()
        out = (self.root/'output/docs/example.md').read_text()
        for v in ('Alice Private', '/Users/alice', 'alice-machine', 'alice@personal.org', '10.2.3.4', '8.8.8.8'):
            self.assertNotIn(v, out)
        for v in ('${TOKEN}', 'ou_fixture_123456789', 'ou_example_1', '192.0.2.1', '198.51.100.9',
                  '203.0.113.1', '127.0.0.1', 'https://github.com/private-owner/project/pull/2'):
            self.assertIn(v, out)
        self.assertNotIn(' private-owner ', out)

    def test_unknown_secret_signatures_fail_before_masking(self):
        secrets = ['gh'+'p_'+'a1B2'*10, 's'+'k-proj-'+'z1Y2'*12,
                   '-----BEGIN PRIVATE'+' KEY-----',
                   'password = "Unrecognized-credential-9472"',
                   'client_secret = "alice@personal.org"',
                   'Authorization: Bearer '+'aB92'*10,
                   'https://subscriptions.vendor.org/subscription/?token=UnrecognizedCredential',
                   'oc_'+'abd124'*8]
        for i, secret in enumerate(secrets):
            with self.subTest(case=i):
                self.names = []
                self.put('docs/secret.md', secret)
                self.assert_refused()

    def test_assignment_scan_handles_long_encoded_assets_within_timeout(self):
        import subprocess
        script = ("import importlib.util; "
                  f"s=importlib.util.spec_from_file_location('ex', {ex.__file__!r}); "
                  "m=importlib.util.module_from_spec(s);s.loader.exec_module(m); "
                  "assert m.ASSIGNMENT.search('x'*400000) is None")
        try:
            subprocess.run([sys.executable, '-c', script], check=True,
                           capture_output=True, timeout=5)
        except subprocess.TimeoutExpired:
            self.fail('assignment scan exceeded bounded asset deadline')

    def test_raw_credential_diagnostic_has_location_without_value(self):
        value = 'Unrecognized-credential-9472'
        self.put('docs/diagnostic.md', 'first line\npassword = "' + value + '"\n')
        with self.assertRaises(ex.Refusal) as caught:
            self.run_export()
        message = str(caught.exception)
        self.assertIn('ASSIGNMENT (unknown credential literal)', message)
        self.assertIn('path="docs/diagnostic.md"', message)
        self.assertIn('line=2', message)
        self.assertNotIn(value, message)
        self.assertFalse((self.root / 'output').exists())

    def test_systemd_template_unit_is_not_a_personal_email(self):
        text = "reverse = 'service\\n\\tworker@one.service\\n'\n"
        self.put('core/fixture.py', text)
        self.run_export()
        self.assertEqual((self.root/'output/core/fixture.py').read_text(), text)

    def test_reviewed_synthetic_literal_does_not_allow_a_new_secret(self):
        policy = copy.deepcopy(POLICY)
        policy['reviewed_synthetic_literals'] = {'core/fixture.py': ['sk-' + 'a1B2'*10]}
        self.put('core/fixture.py', 'token = "sk-' + 'a1B2'*10 + '"\n')
        self.run_export(policy=policy)
        (self.src/'core/fixture.py').write_text('token = "sk-' + 'Q3r4'*10 + '"\n')
        with self.assertRaises(ex.Refusal):
            self.run_export('new-secret', policy=policy)

    def test_invalid_policy_exception_shapes_refused(self):
        invalid = [
            {'reviewed_synthetic_literals': {'core/fixture.py': 'password-secret'}},
            {'public_binary_fixtures': {'tests/logo.png': ''}},
            {'exclude_patterns': '**'},
            {'replacements': {1: 'fixture'}},
            {'forbidden_patterns': ['PRIVATE_INVALID_PATTERN(']},
            {'replacement_patterns': [{'pattern': 'x', 'replacement': r'\g<PRIVATE_GROUP>'}]},
            {'replacement_patterns': [{'pattern': 'x', 'replacement': r'\2'}]},
        ]
        for extra in invalid:
            with self.subTest(field=next(iter(extra))):
                policy = copy.deepcopy(POLICY)
                policy.update(extra)
                with self.assertRaises(ex.Refusal) as caught:
                    ex.Privacy(policy)
                self.assertNotIn('PRIVATE_INVALID_PATTERN', str(caught.exception))
                self.assertNotIn('PRIVATE_GROUP', str(caught.exception))

    def test_status_map_exception_is_exact_and_file_scoped(self):
        policy = json.loads((Path(ex.__file__).parent / 'private-policy.json').read_text())
        name = 'adapters/capability_contracts/mapping.py'
        entry = "'needs_authorization': 'unavailable'"
        privacy = ex.Privacy(policy)
        privacy.scan(entry, name)
        privacy.scan(entry, 'adapters/capability_contracts/tests/test_contracts.py')
        for text, path in ((entry, 'other.py'),
                           ("'needs_authorization': 'unexpected-value'", name),
                           (entry + "\npassword = 'unexpected-value'", name)):
            with self.subTest(path=path, text=text):
                with self.assertRaises(ex.Refusal):
                    privacy.scan(text, path)

    def test_attendance_dynamic_header_exception_is_exact_and_scoped(self):
        policy = json.loads((Path(ex.__file__).parent / 'private-policy.json').read_text())
        name = 'core/assisthub_core/tools/attendance.py'
        source = (Path(ex.__file__).parents[2] / name).read_text()
        matches = [m.group() for m in ex.ASSIGNMENT.finditer(source)
                   if source.count('\n', 0, m.start()) + 1 == 49]
        self.assertEqual(len(matches), 1)
        entry = matches[0]
        privacy = ex.Privacy(policy)
        privacy.scan(entry, name)
        for text, path in ((entry, 'other.py'),
                           (entry.replace('Authorization', 'Authorization_new'), name),
                           (entry + "\npassword = 'unexpected-value'", name)):
            with self.assertRaises(ex.Refusal):
                privacy.scan(text, path)

    def test_multiline_reviewed_literal_preserves_diagnostic_line(self):
        policy = copy.deepcopy(POLICY)
        literal = 'reviewed\nfixture'
        policy['reviewed_synthetic_literals'] = {'core/fixture.py': [literal]}
        source = 'prefix ' + literal + ' password = "unknown-value-9472"\n'
        masked = ex.Privacy(policy).credential_text(source, 'core/fixture.py')
        self.assertEqual([i for i, c in enumerate(masked) if c == '\n'],
                         [i for i, c in enumerate(source) if c == '\n'])
        self.put('core/fixture.py', source)
        with self.assertRaises(ex.Refusal) as caught:
            self.run_export(policy=policy)
        self.assertIn('line=2', str(caught.exception))
        self.assertNotIn('unknown-value-9472', str(caught.exception))

    def test_source_provenance_only_exempts_repository_prefix(self):
        value = 'https://github.com/private-owner/project/blob/main/alice-machine.md?name=Alice Private'
        privacy = ex.Privacy(POLICY)
        cleaned = privacy.sanitize(value)
        self.assertIn('https://github.com/private-owner/project/', cleaned)
        self.assertNotIn('alice-machine', cleaned)
        self.assertNotIn('Alice Private', cleaned)
        privacy.scan(cleaned)
        secret_url = 'https://github.com/private-owner/project?token=gh' + 'p_' + 'a1B2'*10
        with self.assertRaises(ex.Refusal):
            privacy.scan(privacy.sanitize(secret_url))

    def test_neutral_card_preserves_example_cardinality(self):
        card = json.loads((ex.HERE/'templates/card.json').read_text())['data']
        self.assertEqual(card['mes_example'].count('<START>'), len(card['extensions']['assisthub']['examples']))

    def test_private_deployment_address_is_not_a_public_fixture_exception(self):
        policy = json.loads((ex.HERE/'private-policy.json').read_text())
        address = '23.27.96.243'
        self.assertNotIn(address, policy['public_network_addresses'])
        privacy = ex.Privacy(policy)
        result = privacy.sanitize('Historical server: '+address)
        self.assertNotIn(address, result)
        with self.assertRaises(ex.Refusal):
            privacy.scan('Historical server: '+address)

    def test_private_deployment_address_regex_form_is_also_redacted(self):
        policy = json.loads((ex.HERE/'private-policy.json').read_text())
        private = r'23\.27\.96\.243'
        privacy = ex.Privacy(policy)
        self.assertEqual(privacy.sanitize(private), r'192\.0\.2\.10')
        with self.assertRaises(ex.Refusal):
            privacy.scan(private)

    def test_placeholder_credentials_preserved(self):
        self.put('core/config.py', 'api_key = "${API_KEY}"\npassword = "example-password"\n')
        self.run_export()
        self.assertEqual((self.root/'output/core/config.py').read_bytes(), (self.src/'core/config.py').read_bytes())

    def test_negative_final_scan_catches_sanitizer_failure(self):
        self.put('docs/user.md', 'Alice Private')
        with patch.object(ex.Privacy, 'sanitize', lambda self, t: t):
            self.assert_refused()

    def test_included_symlink_refused_and_excluded_private_tree_never_read(self):
        outside = self.root/'outside.txt'
        outside.write_text('fixture')
        (self.src/'core').mkdir()
        (self.src/'core/link.py').symlink_to(outside)
        self.names = ['core/link.py']
        self.assert_refused()
        self.names = ['vps/outside.txt']
        (self.src/'vps').symlink_to(self.root, target_is_directory=True)
        self.run_export()
        self.assertFalse((self.root/'output/vps').exists())

    def test_traversal_absolute_git_and_backslash_refused(self):
        for name in ('../out', '/tmp/out', 'core/../out', 'core//out', '.git/config', 'core\\out', 'core/./x'):
            with self.subTest(name=name):
                self.names = [name]
                self.assert_refused()

    def test_unknown_binary_and_unknown_text_extension(self):
        self.put('core/unknown.blob', 'fixture')
        self.assert_refused()
        self.names = []
        p = self.put('core/unknown.py', 'fixture')
        p.write_bytes(b'\x00\xffprivate')
        self.assert_refused()

    def test_exact_public_binary_fixture_hash_required(self):
        p = self.put('tests/logo.png', 'public synthetic fixture')
        policy = copy.deepcopy(POLICY)
        policy['public_binary_fixtures'] = {'tests/logo.png': ex.digest(p.read_bytes())}
        self.run_export(policy=policy)
        self.assertEqual((self.root/'output/tests/logo.png').read_bytes(), p.read_bytes())
        p.write_bytes(b'changed')
        with self.assertRaises(ex.Refusal):
            self.run_export('other', policy=policy)
        self.assertFalse((self.root/'other').exists())

    def test_python_and_shell_syntax_validation(self):
        self.put('core/broken.py', 'def invalid(\n')
        self.assert_refused()
        self.names = []
        self.put('core/broken.sh', 'if then\n')
        self.assert_refused()

    def test_case_variant_git_metadata_path_refused(self):
        for part in ('.GiT', '.git.', '.git ', 'bad\x7fname', 'bad:name'):
            with self.subTest(part=part):
                self.names = []
                self.put('core/' + part + '/config.md', 'fixture\n')
                self.assert_refused()

    def test_monorepo_prefixed_inventory_refused(self):
        self.put('backend/core/code.py', 'value = 1\n')
        with self.assertRaisesRegex(ex.Refusal, 'component-relative'):
            self.run_export()
        self.assertFalse((self.root/'output').exists())

    def test_file_size_limit_refuses_text_and_reviewed_binary(self):
        p = self.put('tests/large.txt', 'x' * 33)
        for reviewed in (False, True):
            policy = copy.deepcopy(POLICY)
            if reviewed:
                policy['public_binary_fixtures'] = {'tests/large.txt': ex.digest(p.read_bytes())}
            with self.subTest(reviewed=reviewed), patch.object(ex, 'MAX_FILE_BYTES', 32, create=True):
                output = 'reviewed' if reviewed else 'text'
                with self.assertRaisesRegex(ex.Refusal, 'file size limit'):
                    self.run_export(output, policy=policy)
                self.assertFalse((self.root/output).exists())
                self.assertFalse(list(self.root.glob('.org-sync-*')))

    def test_total_size_limit_refuses_combined_files(self):
        self.put('docs/one.md', 'x' * 64)
        self.put('docs/two.md', 'x' * 64)
        with patch.object(ex, 'MAX_TOTAL_BYTES', 100, create=True):
            with self.assertRaisesRegex(ex.Refusal, 'total size limit'):
                self.run_export()
        self.assertFalse((self.root/'output').exists())
        self.assertFalse(list(self.root.glob('.org-sync-*')))

    def test_inventory_count_limit_refuses_before_reading(self):
        self.names = ['core/a.py', 'core/b.py']
        with patch.object(ex, 'MAX_TRACKED_FILES', 1, create=True):
            with self.assertRaisesRegex(ex.Refusal, 'inventory count limit'):
                self.run_export()
        self.assertFalse((self.root/'output').exists())

    def test_template_symlink_refused(self):
        tool = self.root/'tool'
        (tool/'templates').mkdir(parents=True)
        outside = self.root/'outside.md'
        outside.write_text('fixture\n')
        (tool/'templates/README.md').symlink_to(outside)
        with patch.object(ex, 'HERE', tool), patch.object(ex, 'REPLACED', {'README.md': 'README.md'}):
            self.assert_refused()

    def test_template_binary_control_bytes_refused(self):
        tool = self.root/'tool'
        (tool/'templates').mkdir(parents=True)
        (tool/'templates/README.md').write_bytes(b'fixture\x00data')
        with patch.object(ex, 'HERE', tool), patch.object(ex, 'REPLACED', {'README.md': 'README.md'}):
            self.assert_refused()

    def test_subscription_example_marker_only_exempts_example_host(self):
        for marker in ('example.', '.invalid', '${TOKEN}'):
            with self.subTest(marker=marker):
                with self.assertRaises(ex.Refusal):
                    ex.Privacy(POLICY).scan('https://provider.vendor.org/sub/?token=UnknownCredential&note=' + marker)
        self.put('docs/sub.md', 'https://provider.vendor.org/sub/?token=UnknownCredential&note=example.')
        self.assert_refused()
        self.names = []
        self.put('docs/sub.md', 'https://api.example.com/sub/?token=example-token')
        self.run_export()

    def test_progress_states_and_no_acceptance_claims(self):
        self.run_export()
        t = (self.root/'output/docs/program/SYNC_PROGRESS.md').read_text()
        for v in (SHA, DATE, 'OPEN', 'MERGED', 'Unmerged work is not integrated',
                  'neither runtime deployment nor overall RC acceptance'):
            self.assertIn(v, t)
        bad = copy.deepcopy(PROGRESS)
        bad['source_sha'] = 'b'*40
        with self.assertRaises(ex.Refusal):
            self.run_export('bad', progress=bad)

    def test_existing_destination_and_inside_source_refused(self):
        (self.root/'output').mkdir()
        with self.assertRaises(ex.Refusal):
            self.run_export()
        with self.assertRaises(ex.Refusal):
            ex.export(self.src, self.src/'nested', SHA, PROGRESS, POLICY, [])

    def test_stop_requested_refuses(self):
        with patch.object(ex, 'stop_check', side_effect=ex.Refusal('STOP_REQUESTED')):
            self.assert_refused()

    def test_cli_redacts_errors(self):
        policy = self.root/'policy.json'
        policy.write_text('{BAD PRIVATE VALUE')
        progress = self.root/'progress.json'
        progress.write_text('{}')
        args = ['export.py', '--source', str(self.src), '--destination', str(self.root/'output'),
                '--source-sha', SHA, '--progress-json', str(progress), '--policy', str(policy)]
        err = io.StringIO()
        with patch.object(sys, 'argv', args), redirect_stderr(err):
            self.assertEqual(ex.main(), 1)
        self.assertNotIn('BAD PRIVATE VALUE', err.getvalue())


class SyncTests(FixtureCase):
    def prepare_sync(self):
        self.put('core/code.py', 'version = 1\n')
        self.run_export('old')
        target = self.root/'target'
        import shutil
        shutil.copytree(self.root/'old', target)
        for name in sync.RETAIN:
            p = target/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('organization owned\n')
        wf = target/'.github/workflows/owned.yml'
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text('organization workflow\n')
        (target/'local-addition.md').write_text('organization addition\n')
        self.put('core/code.py', 'version = 2\n')
        self.names.remove('core/code.py') # put appended duplicate; retain exactly one entry
        self.run_export('new')
        return target

    def test_preserve_org_only_files_and_workflow_and_idempotent(self):
        target = self.prepare_sync()
        sync.synchronize(self.root/'new', target, POLICY)
        for name in sync.RETAIN:
            self.assertEqual((target/name).read_text(), 'organization owned\n')
        self.assertEqual((target/'.github/workflows/owned.yml').read_text(), 'organization workflow\n')
        self.assertTrue((target/'local-addition.md').exists())
        before = self.snapshot(target)
        sync.synchronize(self.root/'new', target, POLICY)
        self.assertEqual(before, self.snapshot(target))

    def test_managed_edit_kept_while_unrelated_files_update(self):
        target = self.prepare_sync()
        (target/'core/code.py').write_text('local = True\n')
        result = sync.synchronize(self.root/'new', target, POLICY)
        self.assertEqual((target/'core/code.py').read_text(), 'local = True\n')
        self.assertEqual(result['warnings'], [{'path': 'core/code.py', 'reason': 'no recoverable source base'}])

    def test_removal_only_previously_managed(self):
        target = self.prepare_sync()
        self.names.remove('core/code.py')
        self.run_export('removed')
        sync.synchronize(self.root/'removed', target, POLICY)
        self.assertFalse((target/'core/code.py').exists())
        self.assertTrue((target/'local-addition.md').exists())

    def test_first_adoption_requires_explicit_baseline(self):
        target = self.prepare_sync()
        (target/ex.MANIFEST).unlink()
        before = self.snapshot(target)
        with self.assertRaises(ex.Refusal):
            sync.synchronize(self.root/'new', target, POLICY)
        self.assertEqual(before, self.snapshot(target))
        sync.synchronize(self.root/'new', target, POLICY, self.root/'old'/ex.MANIFEST)
        self.assertEqual((target/'core/code.py').read_text(), 'version = 2\n')

    def test_new_target_owned_collision_kept_and_symlink_refused(self):
        target = self.prepare_sync()
        self.put('core/new.py', 'new = True\n')
        self.run_export('collision')
        (target/'core/new.py').write_text('owned = True\n')
        result = sync.synchronize(self.root/'collision', target, POLICY)
        self.assertEqual((target/'core/new.py').read_text(), 'owned = True\n')
        self.assertEqual((target/'core/code.py').read_text(), 'version = 2\n')
        self.assertEqual(result['warnings'], [{'path': 'core/new.py', 'reason': 'new managed path collides with target addition'}])
        (target/'core/new.py').unlink()
        (target/'core/new.py').symlink_to(self.root/'outside')
        with self.assertRaises(ex.Refusal):
            sync.synchronize(self.root/'collision', target, POLICY)

    def test_tampered_export_and_inventory_workflow_rejected(self):
        target = self.prepare_sync()
        (self.root/'new/core/code.py').write_text('tampered = True\n')
        with self.assertRaises(ex.Refusal):
            sync.synchronize(self.root/'new', target, POLICY)
        with self.assertRaises(ex.Refusal):
            sync.managed_path('.github/workflows/inject.yml')


class PublisherTests(unittest.TestCase):
    def test_token_missing_before_any_commands(self):
        with patch.object(publish, 'command') as cmd:
            with self.assertRaisesRegex(ex.Refusal, 'MIMI_ORG_SYNC_TOKEN'):
                publish.publish(Path('.'), Path('.'), POLICY, 'example/project', '')
            cmd.assert_not_called()

    def fake_publisher(self, stale=False, sync_result=None, noop=False, scan_failure=False):
        calls = []
        status_calls = []
        main_sha = 'c'*40
        branch_sha = 'd'*40
        def execute(args, cwd, env=None, ok=(0,)):
            calls.append(args)
            if args[0] == 'gitleaks' and scan_failure:
                raise ex.Refusal('publisher command failed')
            if args[:3] == ['git', 'remote', 'get-url']:
                return 'https://github.com/example/project'
            if args[:3] == ['git', 'status', '--porcelain']:
                status_calls.append(True)
                return '' if len(status_calls) == 1 or noop else ' M core/code.py'
            if args[:2] == ['git', 'ls-remote']:
                if args[-1] == 'refs/heads/main':
                    return ('e'*40 if stale else main_sha) + '\trefs/heads/main'
                return branch_sha + '\trefs/heads/' + publish.BRANCH
            if args[:2] == ['git', 'rev-parse']:
                return main_sha
            if args[:2] == ['git', 'diff']:
                return '' if noop else 'core/code.py'
            if args[:3] == ['gh', 'pr', 'list']:
                return '[{"number": 7, "url": "https://github.com/example/project/pull/7"}]'
            return ''
        with patch.object(publish, 'command', side_effect=execute), patch.object(publish, 'synchronize', return_value=sync_result or {'warnings': []}), patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'push'}):
            if stale or scan_failure:
                with self.assertRaisesRegex(ex.Refusal, 'advanced' if stale else 'command failed'):
                    publish.publish(Path('.'), Path('.'), POLICY, 'example/project', 'synthetic-token')
            else:
                self.assertEqual(publish.publish(Path('.'), Path('.'), POLICY, 'example/project', 'synthetic-token'),
                                 'No changes to propose.' if noop else 'https://github.com/example/project/pull/7')
        return calls

    def test_existing_branch_retains_history_and_updates_same_pr(self):
        calls = self.fake_publisher()
        self.assertIn(['git', 'merge', '--no-edit', 'origin/main'], calls)
        self.assertIn(['git', 'merge-base', '--is-ancestor', 'd'*40, 'HEAD'], calls)
        self.assertIn(['git', 'push', 'origin', 'HEAD:refs/heads/'+publish.BRANCH], calls)
        self.assertTrue(any(c[:3] == ['gh', 'pr', 'edit'] for c in calls))
        self.assertFalse(any(c[:3] == ['gh', 'pr', 'create'] for c in calls))

    def test_stale_target_main_refuses_before_push(self):
        calls = self.fake_publisher(stale=True)
        self.assertFalse(any(c[:2] == ['git', 'push'] for c in calls))
        self.assertFalse(any(c[0] == 'gh' for c in calls))

    def test_tools_parse_and_no_force_push_or_automatic_merge(self):
        for name in ('export.py', 'sync.py', 'publish.py'):
            source = (Path(__file__).resolve().parents[1]/name).read_text()
            ast.parse(source)
        source = (Path(__file__).resolve().parents[1]/'publish.py').read_text()
        self.assertNotIn("'--force'", source)
        self.assertNotIn("'--force-with-lease'", source)
        self.assertNotIn("'--auto'", source)
        self.assertNotIn("'reset'", source)


if __name__ == '__main__':
    unittest.main()
