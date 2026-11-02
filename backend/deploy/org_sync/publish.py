#!/usr/bin/env python3
"""Source-side PR publisher. Never import source history, force push, or auto-merge."""
from __future__ import annotations
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from export import Refusal, stop_check
from sync import synchronize, report_actions

BRANCH = 'sync/sanitized-main'


def command(args, cwd, env=None, ok=(0,)):
    stop_check()
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True)
    if p.returncode not in ok:
        # Git/GH errors may echo private remote URL or content. Do not print them.
        raise Refusal('publisher command failed; reconcile checkout/remote state')
    return p.stdout.strip()


def publish(target, export_dir, policy, repository, token):
    if not token:
        raise Refusal('Set source Actions secret MIMI_ORG_SYNC_TOKEN: target-only fine-grained Contents and Pull requests write')
    if not re.fullmatch(r'[\w.-]+/[\w.-]+', repository):
        raise Refusal('invalid target repository')
    if os.environ.get('GITHUB_EVENT_NAME') not in (None, 'push', 'workflow_dispatch', 'schedule'):
        raise Refusal('unsupported event')
    target = Path(target).resolve()
    env = os.environ.copy()
    env.update({'GH_TOKEN': token, 'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_COUNT': '1',
                'GIT_CONFIG_KEY_0': 'http.https://github.com/.extraheader',
                'GIT_CONFIG_VALUE_0': 'AUTHORIZATION: basic ' + base64.b64encode(('x-access-token:'+token).encode()).decode()})
    def git(*args, ok=(0,)):
        return command(['git', *args], target, env, ok)
    if git('status', '--porcelain'):
        raise Refusal('target checkout must be clean')
    remote = git('remote', 'get-url', 'origin')
    if remote not in ('https://github.com/'+repository, 'https://github.com/'+repository+'.git'):
        raise Refusal('target remote mismatch')
    git('fetch', '--prune', 'origin', 'refs/heads/main:refs/remotes/origin/main')
    branch_info = git('ls-remote', '--heads', 'origin', 'refs/heads/'+BRANCH)
    expected_branch = branch_info.split()[0] if branch_info else None
    if expected_branch:
        git('fetch', 'origin', 'refs/heads/'+BRANCH+':refs/remotes/origin/'+BRANCH)
        git('switch', '--create', BRANCH, '--track', 'origin/'+BRANCH)
    else:
        git('switch', '--create', BRANCH, 'origin/main')
    git('config', 'user.name', 'Mimi source sync')
    git('config', 'user.email', 'sync@example.invalid')
    # An existing branch keeps every prior commit. New target main is incorporated by
    # ordinary merge, never branch recreation/rebase/force. Conflicts stop publication.
    git('merge', '--no-edit', 'origin/main')
    git('merge-base', '--is-ancestor', 'origin/main', 'HEAD')
    result = synchronize(export_dir, target, policy)
    reconciliation = report_actions(result)
    # Also scan retained organization files using gitleaks. No findings printed.
    command(['gitleaks', 'dir', '.', '--redact', '--no-banner', '--config', str(Path(__file__).with_name('gitleaks.toml').resolve()), '--exit-code', '1'], target)
    git('add', '--all')
    if git('status', '--porcelain'):
        git('commit', '-m', 'Sync sanitized source main snapshot')
    # Refuse stale main and changed sync branch before a normal fast-forward push.
    live_main = git('ls-remote', '--heads', 'origin', 'refs/heads/main').split()[0]
    if live_main != git('rev-parse', 'origin/main'):
        raise Refusal('target main advanced during sync; rerun')
    live_branch = git('ls-remote', '--heads', 'origin', 'refs/heads/'+BRANCH)
    if (live_branch.split()[0] if live_branch else None) != expected_branch:
        raise Refusal('sync branch advanced during sync; rerun')
    if expected_branch:
        git('merge-base', '--is-ancestor', expected_branch, 'HEAD')
    git('push', 'origin', 'HEAD:refs/heads/'+BRANCH)
    # Do not create an empty PR after a no-op run.
    if not git('diff', '--name-only', 'origin/main...HEAD'):
        return 'No changes to propose.'
    prs = json.loads(command(['gh', 'pr', 'list', '--repo', repository, '--head', BRANCH,
                             '--base', 'main', '--state', 'open', '--json', 'number,url'], target, env))
    if len(prs) > 1:
        raise Refusal('multiple open sync PRs; reconcile explicitly')
    title = 'Sync sanitized Mimi source snapshot'
    body = ('Clean source snapshot plus factual PR progress. Open work is not integrated. '
            'No runtime deployment or overall RC acceptance is implied. '
            'Target-owned additions and workflows are retained. Review and normal CI are required; no automatic merge.')
    body += '\n\n' + reconciliation
    if prs:
        command(['gh', 'pr', 'edit', str(prs[0]['number']), '--repo', repository,
                 '--title', title, '--body', body], target, env)
        return prs[0]['url']
    return command(['gh', 'pr', 'create', '--repo', repository, '--base', 'main',
                    '--head', BRANCH, '--title', title, '--body', body], target, env)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--target', type=Path, required=True)
    p.add_argument('--export', dest='export_dir', type=Path, required=True)
    p.add_argument('--repository', required=True)
    p.add_argument('--policy', type=Path, default=Path(__file__).with_name('private-policy.json'))
    a = p.parse_args()
    try:
        print(publish(a.target, a.export_dir, json.loads(a.policy.read_text()), a.repository,
                      os.environ.get('MIMI_ORG_SYNC_TOKEN', '')))
        return 0
    except Refusal as e:
        print(str(e), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        print('Publisher refused; inspect inventory and workflow configuration.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
