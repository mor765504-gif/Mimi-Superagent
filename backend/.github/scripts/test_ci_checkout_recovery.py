"""Synthetic-only tests. All real Git invocations are under TemporaryDirectory.

Run: python3 -B .github/scripts/test_ci_checkout_recovery.py
The HTTPS fetch is intercepted in-process and sent ONLY to a disposable file remote.
No actual repository Git operation, credential, network, or workflow run is used.
"""
import base64
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
WORKFLOW = HERE.parent / 'workflows/convergence-tests.yml'
SOURCE = WORKFLOW.read_text()
BLOCKS = re.findall(r"          python3 -B - <<'PY'\n(.*?)          PY\n", SOURCE, re.S)
BOOTSTRAP = ''.join(line[10:] + '\n' for line in BLOCKS[0].splitlines())
REAL_RUN = subprocess.run
GIT = os.environ.get('CI_FIXTURE_GIT') or shutil.which('git')
TOKEN = 'synthetic-token-never-persist'
ORIGIN = 'https://github.com/fixture/backend.git'


@contextlib.contextmanager
def cd(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


class Recovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='checkout-recovery-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                        GIT_TERMINAL_PROMPT='0')
        self.src = self.root / 'source'
        self.src.mkdir()
        self.git(self.src, 'init', '-q')
        self.git(self.src, 'config', 'user.name', 'Fixture')
        self.git(self.src, 'config', 'user.email', 'fixture@example.invalid')
        for name in ('ci_checkout_verify.py', 'ci_doc_route.py', 'test_ci_doc_route.py', 'run_required_tests.py'):
            p = self.src / '.github/scripts' / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('# synthetic fixture\n')
        (self.src / 'keep').mkdir()
        (self.src / 'keep/ok').write_text('keep\n')
        (self.src / 'historical').write_text('historical blob only in base\n')
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'base')
        self.base = self.git(self.src, 'rev-parse', 'HEAD').strip()
        self.blob = self.git(self.src, 'rev-parse', 'HEAD:historical').strip()
        (self.src / 'historical').unlink()
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'head')
        self.head = self.git(self.src, 'rev-parse', 'HEAD').strip()
        self.remote = self.root / 'remote.git'
        self.git(self.root, 'clone', '-q', '--bare', str(self.src), str(self.remote))
        self.git(self.remote, 'config', 'uploadpack.allowFilter', 'true')
        self.git(self.remote, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
        self.work = self.root / 'workspace'
        self.git(self.root, 'clone', '-q', '--filter=blob:none', '--no-checkout',
                 '--depth=1', self.remote.as_uri(), str(self.work))
        self.git(self.work, 'sparse-checkout', 'set', '--no-cone', '/keep/')
        self.git(self.work, 'checkout', '-q')
        # Simulate later fetch-depth:0 retaining blob:none metadata.
        self.git(self.work, 'fetch', '-q', '--unshallow', 'origin')
        self.git(self.work, 'remote', 'set-url', 'origin', ORIGIN)
        self.ci = dict(self.env, GITHUB_WORKSPACE=str(self.work),
                       GITHUB_SERVER_URL='https://github.com', GITHUB_REPOSITORY='fixture/backend',
                       CI_BASE_SHA=self.base, CI_HEAD_SHA=self.head, GITHUB_SHA=self.head,
                       CI_REPAIR_TOKEN=TOKEN)
        self.fetches = []

    def git(self, directory, *args):
        self.assertTrue(Path(directory).resolve().is_relative_to(self.root))
        result = REAL_RUN([GIT, *args], cwd=directory, env=self.env,
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)
        return result.stdout

    def bootstrap(self, mode='success', cwd=None, source=BOOTSTRAP):
        def run(argv, **kwargs):
            self.assertTrue(Path(kwargs['cwd']).resolve().is_relative_to(self.root))
            self.assertNotIn(TOKEN, ' '.join(argv))
            if 'fetch' in argv:
                self.fetches.append(argv)
                child = kwargs['env'].copy()
                self.assertNotIn('CI_REPAIR_TOKEN', child)
                self.assertEqual(child['GIT_CONFIG_COUNT'], '4')
                self.assertEqual(child['GIT_CONFIG_KEY_0'], 'http.' + ORIGIN + '.extraheader')
                self.assertIn(base64.b64encode(('x-access-token:' + TOKEN).encode()).decode(),
                              child['GIT_CONFIG_VALUE_0'])
                if mode in ('failure', 'incomplete'):
                    return subprocess.CompletedProcess(argv, 1 if mode == 'failure' else 0, b'', b'')
                # Synthetic transport substitution; production code has no fixture bypass.
                argv = list(argv)
                argv[1:1] = ['-c', 'url.' + self.remote.as_uri() + '.insteadOf=' + ORIGIN]
                child = {k: v for k, v in child.items() if not k.startswith('GIT_CONFIG_')}
                child.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                             GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='remote.origin.partialclonefilter',
                             GIT_CONFIG_VALUE_0='')
                kwargs['env'] = child
            else:
                self.assertNotIn('CI_REPAIR_TOKEN', kwargs['env'])
                self.assertEqual(argv[1:3], ['-c', 'protocol.allow=never'])
                self.assertEqual(kwargs['env']['GIT_ALLOW_PROTOCOL'], '')
                # Exercise the pre-GIT_NO_LAZY_FETCH case too.
                kwargs['env'].pop('GIT_NO_LAZY_FETCH', None)
                if 'rev-list' in argv and mode == 'rev-list-timeout':
                    raise subprocess.TimeoutExpired(argv, 180)
                if 'rev-list' in argv and mode == 'rev-list-error':
                    return subprocess.CompletedProcess(argv, 128, b'raw-private-path-and-token', b'private-error')
            argv[0] = GIT
            return REAL_RUN(argv, **kwargs)
        output = io.StringIO()
        with patch.dict(os.environ, self.ci, clear=True), cd(cwd or self.work), \
             patch('subprocess.run', side_effect=run), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                exec(compile(source, '<inline-prepare>', 'exec'), {})
                code = 0
            except SystemExit as error:
                code = error.code
        self.assertNotIn(TOKEN, output.getvalue())
        self.assertNotIn('AUTHORIZATION', output.getvalue())
        self.assertNotIn('raw-private-path-and-token', output.getvalue())
        self.assertNotIn('private-error', output.getvalue())
        return code, output.getvalue()

    def test_repair_and_offline_materialization(self):
        self.assertIn('?' + self.blob, self.git(self.work, 'rev-list', '--objects', '--all', '--missing=print'))
        self.assertFalse((self.work / '.github/scripts/run_required_tests.py').exists())
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertIn('REPAIRED', output)
        self.assertEqual(len(self.fetches), 1)
        self.assertTrue((self.work / '.github/scripts/run_required_tests.py').is_file())
        self.assertEqual(self.git(self.work, '-c', 'protocol.allow=never', 'cat-file', '-p', self.blob),
                         'historical blob only in base\n')
        config = (self.work / '.git/config').read_text()
        self.assertNotIn('promisor', config)
        self.assertNotIn('partialclonefilter', config)
        for path in (self.work / '.git').rglob('*'):
            if path.is_file():
                data = path.read_bytes()
                self.assertNotIn(TOKEN.encode(), data)
                self.assertNotIn(base64.b64encode(('x-access-token:' + TOKEN).encode()), data)
        self.offline_verify()
        self.fetches.clear()
        self.ci.pop('CI_REPAIR_TOKEN')
        self.assertIn('NOOP', self.bootstrap()[1])
        self.assertFalse(self.fetches)

    def offline_verify(self, fails=False):
        spec = importlib.util.spec_from_file_location('verify_checkout', HERE / 'ci_checkout_verify.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.dict(os.environ, self.ci, clear=True), cd(self.work):
            if fails:
                with self.assertRaises(Exception):
                    module.verify()
            else:
                module.verify()

    def test_failure_preserves_partial_metadata(self):
        for mode in ('failure', 'incomplete'):
            before = (self.work / '.git/config').read_bytes()
            code, output = self.bootstrap(mode)
            self.assertEqual(code, 1)
            self.assertNotIn('REPAIRED', output)
            self.assertEqual(before, (self.work / '.git/config').read_bytes())
            self.assertFalse((self.work / '.github/scripts/run_required_tests.py').exists())
        self.offline_verify(fails=True)

    def test_fresh_workspace_no_token_needed(self):
        fresh = self.root / 'fresh'
        fresh.mkdir()
        self.ci['GITHUB_WORKSPACE'] = str(fresh)
        self.ci.pop('CI_REPAIR_TOKEN')
        code, output = self.bootstrap(cwd=fresh)
        self.assertEqual(code, 0, output)
        self.assertIn('FRESH', output)
        self.assertFalse(self.fetches)

    def test_shallow_and_worktree_config(self):
        self.git(self.work, 'fetch', '-q', '--depth=1', self.remote.as_uri())
        self.git(self.work, 'config', 'extensions.worktreeConfig', 'true')
        self.git(self.work, 'config', '--worktree', 'remote.origin.promisor', 'true')
        self.git(self.work, 'config', '--worktree', 'remote.origin.partialclonefilter', 'blob:none')
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertEqual(self.git(self.work, 'rev-parse', '--is-shallow-repository').strip(), 'false')
        self.assertNotIn('promisor', (self.work / '.git/config.worktree').read_text())
        self.offline_verify()
        print('Synthetic fixture runtime:', self.git(self.root, '--version').strip())

    def cached_pull(self):
        # Detached side history, absent from active origin heads/tags/event SHAs.
        self.git(self.src, 'checkout', '-q', '--detach', self.base)
        (self.src / 'private-cached-pr-file').write_text('unique cached PR blob\n')
        self.git(self.src, 'add', '.')
        self.git(self.src, 'commit', '-qm', 'old PR merge fixture')
        cached = self.git(self.src, 'rev-parse', 'HEAD').strip()
        blob = self.git(self.src, 'rev-parse', 'HEAD:private-cached-pr-file').strip()
        self.git(self.remote, 'fetch', '-q', str(self.src), cached + ':refs/pull/99/merge')
        self.git(self.remote, 'config', 'uploadpack.hideRefs', 'refs/pull/')
        self.git(self.work, '-c', 'url.' + self.remote.as_uri() + '.insteadOf=' + ORIGIN,
                 'fetch', '-q', '--filter=blob:none', 'origin',
                 cached + ':refs/remotes/pull/99/merge')
        self.assertIn('?' + blob, self.git(self.work, 'rev-list', '--objects', '--all', '--missing=print'))
        return cached, blob

    def test_cached_pull_counterexample_and_hydration(self):
        cached, blob = self.cached_pull()
        refs = self.git(self.work, 'for-each-ref', '--format=%(objectname) %(refname)')
        config = (self.work / '.git/config').read_bytes()
        # Reproduce the old coverage gap without replacing/weakening --all proof.
        legacy = BOOTSTRAP.replace('*dict.fromkeys(revisions + cached_ids)', '*dict.fromkeys(revisions)')
        code, output = self.bootstrap(source=legacy)
        self.assertEqual(code, 1, output)
        self.assertIn('class=all status=missing exit=0 missing=1', output)
        self.assertIn('class=cached_pull_refs status=missing exit=0 missing=1', output)
        self.assertIn('class=requested_revisions status=complete exit=0 missing=0', output)
        self.assertIn('class=origin_heads status=complete exit=0 missing=0', output)
        self.assertNotIn('private-cached-pr-file', output)
        self.assertEqual(config, (self.work / '.git/config').read_bytes())
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertTrue(any(cached in argv for argv in self.fetches))
        self.assertEqual(refs, self.git(self.work, 'for-each-ref', '--format=%(objectname) %(refname)'))
        self.assertEqual('unique cached PR blob\n', self.git(self.work, '-c', 'protocol.allow=never',
                                                          'cat-file', '-p', blob))
        self.offline_verify()

    def test_cached_tag_and_other_ref_categories(self):
        cached, _ = self.cached_pull()
        self.git(self.work, 'update-ref', 'refs/tags/local-cache', cached)
        self.git(self.work, 'update-ref', 'refs/remotes/retired/cache', cached)
        before = self.git(self.work, 'for-each-ref', '--format=%(objectname) %(refname)')
        legacy = BOOTSTRAP.replace('*dict.fromkeys(revisions + cached_ids)', '*dict.fromkeys(revisions)')
        code, output = self.bootstrap(source=legacy)
        self.assertEqual(code, 1, output)
        self.assertIn('class=tags status=missing exit=0 missing=1', output)
        self.assertIn('class=other status=missing exit=0 missing=1', output)
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertEqual(before, self.git(self.work, 'for-each-ref', '--format=%(objectname) %(refname)'))

    def test_rev_list_failure_diagnostic_preserves_metadata(self):
        before = (self.work / '.git/config').read_bytes()
        code, output = self.bootstrap(mode='rev-list-error')
        self.assertEqual(code, 1, output)
        self.assertIn('class=all status=command-failed exit=128 missing=0', output)
        self.assertIn('class=requested_revisions status=command-failed exit=128 missing=0', output)
        for key in ('origin_heads', 'cached_pull_refs', 'tags', 'other'):
            self.assertIn('class=' + key, output)
        self.assertEqual(before, (self.work / '.git/config').read_bytes())
        self.assertNotIn('REPAIRED', output)

    def test_rev_list_timeout_diagnostic(self):
        before = (self.work / '.git/config').read_bytes()
        code, output = self.bootstrap(mode='rev-list-timeout')
        self.assertEqual(code, 1, output)
        self.assertIn('class=all status=command-failed exit=124 missing=0', output)
        self.assertEqual(before, (self.work / '.git/config').read_bytes())
        self.assertNotIn('REPAIRED', output)

    def latent_sparse(self):
        self.git(self.work, 'config', '--local', 'extensions.worktreeConfig', 'true')
        for key in ('core.sparseCheckout', 'core.sparseCheckoutCone', 'index.sparse'):
            self.git(self.work, 'config', '--local', key, 'true')
            self.git(self.work, 'config', '--worktree', key, 'false')

    def post_checkout_diagnostic(self):
        blocks = re.findall(r"          python3 -B - <<'MATERIALIZATION'\n(.*?)          MATERIALIZATION\n", SOURCE, re.S)
        code = ''.join(line[10:] + '\n' for line in blocks[0].splitlines())
        def run(argv, **kwargs):
            self.assertEqual(Path(kwargs['cwd']), self.work)
            self.assertNotIn('CI_REPAIR_TOKEN', kwargs['env'])
            argv[0] = GIT
            return REAL_RUN(argv, **kwargs)
        output = io.StringIO()
        with patch.dict(os.environ, self.ci, clear=True), cd(self.work), \
             patch('subprocess.run', side_effect=run), contextlib.redirect_stdout(output):
            exec(compile(code, '<post-checkout-diagnostic>', 'exec'), {})
        self.assertNotIn(TOKEN, output.getvalue())
        return output.getvalue()

    def checkout_v4_sequence(self):
        # Relevant action order; no hard reset, cleanup, remote, or auth needed.
        self.git(self.work, 'sparse-checkout', 'disable')
        self.git(self.work, 'config', '--local', '--unset-all', 'extensions.worktreeConfig')
        self.git(self.work, '-c', 'protocol.allow=never', 'checkout', '--force', '--detach', self.head)

    def test_latent_common_sparse_checkout_v4_counterexample(self):
        self.latent_sparse()
        legacy = BOOTSTRAP
        begin = legacy.index('    # Both files must remain false')
        end = legacy.index("    print('CHECKOUT_PREPARE_REPAIRED')", begin)
        legacy = legacy[:begin] + "    git('sparse-checkout', 'disable')\n" + legacy[end:]
        code, output = self.bootstrap(source=legacy)
        self.assertEqual(code, 0, output)
        self.assertIn('class=all status=complete exit=0 missing=0', output)
        self.checkout_v4_sequence()
        self.assertFalse((self.work / '.github/scripts/ci_checkout_verify.py').exists())
        diagnostic = self.post_checkout_diagnostic()
        self.assertIn('stage=after-checkout', diagnostic)
        self.assertIn('script_verify=0', diagnostic)
        self.offline_verify(fails=True)
        # Recover the same failed fixture and repeat the action's exact toggle.
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertIn('common_sparse=1', output)
        self.git(self.work, 'config', '--local', 'extensions.worktreeConfig', 'true')
        self.checkout_v4_sequence()
        self.assertTrue((self.work / '.github/scripts/ci_checkout_verify.py').is_file())
        self.assertIn('script_verify=1', self.post_checkout_diagnostic())
        self.offline_verify()

    def test_latent_flags_defeat_noop_and_preserve_source(self):
        self.assertEqual(self.bootstrap()[0], 0)
        self.latent_sparse()
        (self.work / 'keep/ok').write_text('local source change must survive\n')
        self.fetches.clear()
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertNotIn('CHECKOUT_PREPARE_NOOP', output)
        self.assertEqual((self.work / 'keep/ok').read_text(), 'local source change must survive\n')
        self.assertIn('common_sparse=1', output)
        self.assertIn('worktree_sparse=0', output)
        self.assertIn('stage=after effective_sparse=0', output)

    def test_preserves_existing_excluded_source_content(self):
        # Restore an excluded script with local edits before sparse disable.
        path = self.work / '.github/scripts/ci_doc_route.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# existing local content must survive\n')
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertEqual(path.read_text(), '# existing local content must survive\n')
        self.assertIn('script_verify=1 script_route=1 script_route_test=1 script_suites=1', output)

    def test_skip_worktree_without_sparse_flags(self):
        self.assertEqual(self.bootstrap()[0], 0)
        for config in (self.work / '.git/config', self.work / '.git/config.worktree'):
            if config.exists():
                for key in ('core.sparseCheckout', 'core.sparseCheckoutCone', 'index.sparse'):
                    self.git(self.work, 'config', '--file', str(config), key, 'false')
        name = '.github/scripts/ci_checkout_verify.py'
        self.git(self.work, 'update-index', '--skip-worktree', name)
        (self.work / name).unlink()
        code, output = self.bootstrap()
        self.assertEqual(code, 0, output)
        self.assertIn('skip_worktree=1', output)
        self.assertIn('required_present=3 required_total=4', output)
        self.assertIn('skip_worktree=0 required_present=4 required_total=4', output)
        self.assertTrue((self.work / name).is_file())
        self.offline_verify()

    def test_wrong_origin_rejected(self):
        self.git(self.work, 'remote', 'set-url', 'origin', 'https://github.com/other/repo.git')
        self.assertEqual(self.bootstrap()[0], 1)
        self.assertFalse(self.fetches)

    def test_outside_workspace_rejected(self):
        self.assertEqual(self.bootstrap(cwd=self.src)[0], 1)
        self.assertFalse(self.fetches)

    def test_user_worktree_rejected(self):
        shutil.rmtree(self.work / '.git')
        (self.work / '.git').write_text('gitdir: ../source/.git\n')
        self.assertEqual(self.bootstrap()[0], 1)
        self.assertFalse(self.fetches)

    def test_missing_script_fails_after_success(self):
        self.assertEqual(self.bootstrap()[0], 0)
        (self.work / '.github/scripts/run_required_tests.py').unlink()
        self.offline_verify(fails=True)


class WorkflowContract(unittest.TestCase):
    def test_inline_identical_and_syntax(self):
        self.assertEqual(len(BLOCKS), 2)
        self.assertEqual(BLOCKS[0], BLOCKS[1])
        diagnostics = re.findall(r"          python3 -B - <<'MATERIALIZATION'\n(.*?)          MATERIALIZATION\n", SOURCE, re.S)
        self.assertEqual(len(diagnostics), 2)
        self.assertEqual(diagnostics[0], diagnostics[1])
        compile(''.join(line[10:] + '\n' for line in diagnostics[0].splitlines()), '<post-diagnostic>', 'exec')
        compile(BOOTSTRAP, '<inline>', 'exec')
        marker = '# Shared offline proof contract'
        end = '# End shared offline proof contract.'
        proof = lambda text: text[text.index(marker):text.index(end)]
        self.assertEqual(proof(BOOTSTRAP), proof((HERE / 'ci_checkout_verify.py').read_text()))
        start = '# Shared materialization diagnostics'
        finish = '# End shared materialization diagnostics.'
        material = lambda text: text[text.index(start):text.index(finish)]
        self.assertEqual(material(BOOTSTRAP), material((HERE / 'ci_checkout_verify.py').read_text()))
        self.assertEqual(SOURCE.count('          python3 -B .github/scripts/ci_checkout_verify.py'), 2)
        self.assertEqual(SOURCE.count('          python .github/scripts/run_required_tests.py\n'), 1)
        self.assertEqual(SOURCE.count('          python .github/scripts/run_required_tests.py engineering/parallel_control/tests\n'), 1)
        self.assertEqual(SOURCE.count('      - uses: actions/checkout@v4\n'), 2)
        self.assertIn('CI_RUNNER_MODE', SOURCE)

    def media_step(self):
        required, engineering = SOURCE.split('\n  engineering:', 1)
        marker = '      - name: Ensure required media tools\n'
        self.assertEqual(required.count(marker), 1)
        self.assertNotIn(marker, engineering)
        step = required.split(marker, 1)[1].split('      - name:', 1)[0]
        self.assertIn("        if: steps.route.outputs.full != 'false'\n", step)
        self.assertIn('CI_MEDIA_RUNNER_ENVIRONMENT: ${{ runner.environment }}', step)
        self.assertIn('timeout-minutes: 5', step)
        body = step.split('        run: |\n', 1)[1]
        return ''.join(line[10:] + '\n' for line in body.splitlines())

    def media_run(self, environment, available='both', broken='', apt_failure='', runner_os='Linux'):
        # Shell functions simulate every media/package command: never run sudo/apt.
        stubs = r"""
        command() {
          if [[ "$1" == -v && ( "$2" == ffmpeg || "$2" == ffprobe ) ]]; then
            [[ "$available" == both || "$available" == "$2" ]]
          else
            builtin command "$@"
          fi
        }
        sudo() {
          echo "MOCK_SUDO $*"
          if [[ "$*" == 'apt-get update' ]]; then
            [[ "$apt_failure" != update ]]
          elif [[ "$*" == 'env DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends ffmpeg' ]]; then
            [[ "$apt_failure" != install ]] || return 1
            available=both
          else
            return 99
          fi
        }
        ffmpeg() { echo 'ffmpeg mock-version'; [[ "$broken" != ffmpeg ]]; }
        ffprobe() { echo 'ffprobe mock-version'; [[ "$broken" != ffprobe ]]; }
        """
        return REAL_RUN(['/bin/bash', '-euo', 'pipefail', '-c', stubs + self.media_step()],
                        env=dict(CI_MEDIA_RUNNER_ENVIRONMENT=environment, RUNNER_OS=runner_os,
                                 available=available, broken=broken, apt_failure=apt_failure),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=5)

    def test_media_hosted_installs_only_when_missing(self):
        for available in ('none', 'ffmpeg', 'ffprobe'):
            with self.subTest(available=available):
                result = self.media_run('github-hosted', available=available)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout.count('MOCK_SUDO'), 2)
                self.assertIn('ffmpeg mock-version', result.stdout)
                self.assertIn('ffprobe mock-version', result.stdout)
                self.assertIn('REQUIRED_MEDIA_READY', result.stdout)
        for environment in ('github-hosted', 'self-hosted'):
            result = self.media_run(environment)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('MOCK_SUDO', result.stdout)

    def test_media_shared_runner_never_installs(self):
        for available in ('none', 'ffmpeg', 'ffprobe'):
            result = self.media_run('self-hosted', available=available)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('MOCK_SUDO', result.stdout)
            self.assertIn('Provision this runner outside the job', result.stdout)
            self.assertNotIn('REQUIRED_MEDIA_READY', result.stdout)
        result = self.media_run('github-hosted', available='none', runner_os='macOS')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('MOCK_SUDO', result.stdout)

    def test_media_binary_and_apt_failures_propagate(self):
        for environment in ('github-hosted', 'self-hosted'):
            for broken in ('ffmpeg', 'ffprobe'):
                result = self.media_run(environment, broken=broken)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('not runnable', result.stdout)
                self.assertNotIn('MOCK_SUDO', result.stdout)
                self.assertNotIn('REQUIRED_MEDIA_READY', result.stdout)
        for failure in ('update', 'install'):
            result = self.media_run('github-hosted', available='none', apt_failure=failure)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('REQUIRED_MEDIA_READY', result.stdout)

    def test_s0_isolation_and_guard(self):
        text = (HERE.parent / 'workflows/mimi-ui-inspect.yml').read_text()
        self.assertIn('path: .ci/mimi-ui-inspect-source', text)
        self.assertIn('working-directory: .ci/mimi-ui-inspect-source', text)
        self.assertIn("github.event.repository.private == true && github.ref == 'refs/heads/ops/mimi-ui-readback-20261104'", text)
        self.assertIn('branches: [ops/mimi-ui-readback-20261104]', text)
        self.assertIn('persist-credentials: false', text)
        self.assertIn('if: always()', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
