"""Offline post-checkout proof; no credentials, lazy fetch, or repair side effects."""
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPTS = ('.github/scripts/ci_doc_route.py', '.github/scripts/test_ci_doc_route.py',
           '.github/scripts/run_required_tests.py')


# Shared offline proof contract (kept identical in bootstrap and verifier).
def collect_refs(git):
    rows = git('for-each-ref', '--format=%(objectname) %(refname)').splitlines()
    refs = []
    for row in rows:
        oid, name = row.split(' ', 1)
        if not re.fullmatch(r'[0-9a-fA-F]{40}', oid) or not name.startswith('refs/'):
            raise ValueError('invalid ref')
        refs.append((oid, name))
    unique = {oid for oid, _ in refs}
    if len(refs) > 4096 or len(unique) > 1024:
        print('CHECKOUT_REF_LIMIT refs=' + str(len(refs)) + ' objects=' + str(len(unique)))
        raise ValueError('ref bound')
    return refs


def object_proof(git, revisions):
    def walk(category, roots, all_refs=False):
        if not roots and not all_refs:
            print('CHECKOUT_OBJECT_PROOF class=' + category + ' status=complete exit=0 missing=0')
            return True
        result = git('rev-list', '--objects', '--missing=print',
                     *(['--all'] if all_refs else []), *dict.fromkeys(roots), raw=True)
        missing = sum(line.startswith(b'?') for line in result.stdout.splitlines())
        status = 'command-failed' if result.returncode else ('missing' if missing else 'complete')
        print('CHECKOUT_OBJECT_PROOF class=' + category + ' status=' + status +
              ' exit=' + str(result.returncode) + ' missing=' + str(missing))
        return result.returncode == 0 and missing == 0

    if walk('all', revisions, all_refs=True):
        return
    # Diagnostic walks do not weaken the authoritative --all proof above.
    groups = {key: [] for key in ('requested_revisions', 'origin_heads',
                                  'cached_pull_refs', 'tags', 'other')}
    groups['requested_revisions'] = revisions
    for oid, name in collect_refs(git):
        if name.startswith(('refs/remotes/pull/', 'refs/pull/', 'refs/remotes/origin/pull/')):
            key = 'cached_pull_refs'
        elif name.startswith('refs/remotes/origin/'):
            key = 'origin_heads'
        elif name.startswith('refs/tags/'):
            key = 'tags'
        else:
            key = 'other'
        groups[key].append(oid)
    for key, roots in groups.items():
        walk(key, roots)
    raise RuntimeError('offline object proof failed')
# End shared offline proof contract.


# Shared materialization diagnostics (kept identical in bootstrap and verifier).
REQUIRED_SCRIPTS = ('.github/scripts/ci_checkout_verify.py', '.github/scripts/ci_doc_route.py',
                    '.github/scripts/test_ci_doc_route.py', '.github/scripts/run_required_tests.py')
SPARSE_KEYS = ('core.sparseCheckout', 'core.sparseCheckoutCone', 'index.sparse')


def sparse_state(git, root, label):
    flags = []
    fields = []
    for scope, config in (('effective', None), ('common', root / '.git/config'),
                          ('worktree', root / '.git/config.worktree')):
        for key, name in zip(SPARSE_KEYS, ('sparse', 'cone', 'index')):
            args = ['config'] + (['--file', str(config)] if config else [])
            result = git(*args, '--bool', '--get', key, raw=True)
            if result.returncode not in (0, 1):
                raise RuntimeError('sparse config read failed')
            enabled = result.stdout.strip() == b'true'
            flags.append(enabled)
            fields.append(scope + '_' + name + '=' + str(int(enabled)))
    entries = git('ls-files', '-t', '-z', raw=True)
    if entries.returncode:
        raise RuntimeError('index read failed')
    skipped = [entry[2:] for entry in entries.stdout.split(b'\0') if entry.startswith(b'S ')]
    extension = git('config', '--bool', '--get', 'extensions.worktreeConfig', raw=True)
    if extension.returncode not in (0, 1):
        raise RuntimeError('extension read failed')
    fields.append('worktree_extension=' + str(int(extension.stdout.strip() == b'true')))
    present = []
    for name in REQUIRED_SCRIPTS:
        path = root / name
        readable = path.is_file() and path.resolve().is_relative_to(root) and os.access(path, os.R_OK)
        present.append(readable)
    script_fields = ' '.join('script_' + key + '=' + str(int(value)) for key, value in
                             zip(('verify', 'route', 'route_test', 'suites'), present))
    print('CHECKOUT_SPARSE_STATE stage=' + label + ' ' + ' '.join(fields) +
          ' skip_worktree=' + str(len(skipped)) + ' required_present=' + str(sum(present)) +
          ' required_total=' + str(len(present)) + ' ' + script_fields)
    return any(flags) or bool(skipped), skipped, present
# End shared materialization diagnostics.


def verify():
    root = Path(os.environ['GITHUB_WORKSPACE'])
    if root.resolve() != root or Path.cwd() != root:
        raise ValueError('workspace')
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('GIT_') and k not in ('CI_REPAIR_TOKEN', 'GITHUB_TOKEN')}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1',
               GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL='')

    def git(*args, raw=False):
        try:
            result = subprocess.run(['git', '-c', 'protocol.allow=never', *args],
                                    cwd=root, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=120, check=False)
        except subprocess.TimeoutExpired:
            result = subprocess.CompletedProcess([], 124, b'', b'')
        if raw:
            return result
        if result.returncode:
            print('CHECKOUT_GIT_FAILED phase=verify exit=' + str(result.returncode))
            raise RuntimeError('git failed')
        return result.stdout.decode()

    dirty_sparse, _, present = sparse_state(git, root, 'post-checkout')
    if dirty_sparse or not all(present):
        raise ValueError('checkout materialization incomplete')
    revisions = ['HEAD']
    for key in ('CI_BASE_SHA', 'CI_HEAD_SHA', 'GITHUB_SHA'):
        sha = os.environ.get(key, '')
        if sha:
            if not re.fullmatch(r'[0-9a-fA-F]{40}', sha):
                raise ValueError('revision')
            revisions.append(sha)
    object_proof(git, revisions)
    for revision in revisions:
        git('cat-file', '-e', revision + '^{commit}')
        for name in SCRIPTS:
            git('cat-file', '-e', revision + ':' + name)
    for name in SCRIPTS:
        path = root / name
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError('missing script')
    print('CHECKOUT_OFFLINE_VERIFIED')


if __name__ == '__main__':
    try:
        verify()
    except Exception:
        print('CHECKOUT_OFFLINE_FAILED', file=sys.stderr)
        sys.exit(1)
