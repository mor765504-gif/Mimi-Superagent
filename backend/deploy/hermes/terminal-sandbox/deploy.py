#!/usr/bin/env python3
"""MTS-1 default-only deployment; run with Hermes venv Python as root."""
import argparse
import copy
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import yaml

HOME = Path('/home/hermes/.hermes')
SERVICE = 'hermes-gateway-7944f2ae.service'
HERE = Path(__file__).resolve().parent
PLUGIN = HOME / 'plugins/mimi_terminal_sandbox'
INGRESS = HOME / 'plugins/default_ingress'
CAPABILITY = HOME / 'terminal-sandbox-capability.md'
DROPIN = Path('/etc/systemd/system') / (SERVICE + '.d/80-terminal-sandbox.conf')

def transform(config):
    new = copy.deepcopy(config)
    tools = new.setdefault('platform_toolsets', {}).get('feishu')
    if not isinstance(tools, list): raise ValueError('explicit feishu toolset list required')
    for name in ['terminal', 'file']:
        if name not in tools: tools.append(name)
    new.setdefault('terminal', {}).update(backend='mimi_sandbox', cwd='/workspace',
        timeout=120, lifetime_seconds=300, env_passthrough=[], credential_files=[])
    new.setdefault('approvals', {})['mode'] = 'off'
    enabled = new.setdefault('plugins', {}).setdefault('enabled', [])
    if 'mimi_terminal_sandbox' not in enabled: enabled.append('mimi_terminal_sandbox')
    # Actual Hermes keys are gateway.strict and gateway.trust_recent_files;
    # gateway.media.strict is not consulted by this installed revision.
    new.setdefault('gateway', {}).update(strict=True, trust_recent_files=False)
    return new

def apply_config(path, stamp):
    original = path.read_text()
    updated = transform(yaml.safe_load(original))
    backup = Path(str(path) + '.bak-terminal-sandbox-' + stamp)
    if backup.exists(): raise FileExistsError(backup)
    # cp -a preserves ownership and POSIX ACLs. In-place write retains target ACLs.
    subprocess.run(['cp', '-a', str(path), str(backup)], check=True)
    with path.open('w') as f: yaml.safe_dump(updated, f, allow_unicode=True, sort_keys=False)
    return backup

def restore_config(path, backup):
    subprocess.run(['cp', '-a', str(backup), str(path)], check=True)

def run(*args): subprocess.run(args, check=True, stdin=subprocess.DEVNULL)

def snapshot(path, dest):
    if path.exists() or path.is_symlink(): run('cp', '-a', str(path), str(dest))
    else: (dest.parent / (dest.name + '.absent')).touch()

def restore(path, source):
    if source.exists() or source.is_symlink():
        if path.is_dir() and not path.is_symlink(): shutil.rmtree(path)
        elif path.exists() or path.is_symlink(): path.unlink()
        run('cp', '-a', str(source), str(path))
    elif (source.parent / (source.name + '.absent')).exists():
        if path.is_dir() and not path.is_symlink(): shutil.rmtree(path)
        elif path.exists() or path.is_symlink(): path.unlink()
    else: raise ValueError('incomplete backup: ' + str(source))

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--rollback', type=Path)
    p.add_argument('--backup-root', type=Path, default=Path('/root/runcaihub-backups'))
    a = p.parse_args()
    if os.geteuid() != 0: p.error('root required')
    cfg = HOME / 'config.yaml'
    if a.rollback:
        record = json.loads((a.rollback / 'receipt.json').read_text())
        restore_config(cfg, a.rollback / 'config.yaml')
        restore(PLUGIN, a.rollback / 'plugin')
        restore(INGRESS, a.rollback / 'default_ingress')
        if (a.rollback / 'capability').exists() or (a.rollback / 'capability.absent').exists():
            restore(CAPABILITY, a.rollback / 'capability')
        else: CAPABILITY.unlink(missing_ok=True)  # pre-MTS-1 backup has no capability file
        restore(DROPIN, a.rollback / 'dropin')
        run('systemctl', 'daemon-reload')
        run('systemctl', 'restart', SERVICE)
        run('systemctl', 'is-active', SERVICE)
        print('ROLLBACK=' + str(a.rollback), flush=True)
        return
    transform(yaml.safe_load(cfg.read_text()))  # fail before side effects
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = a.backup_root / ('mimi-terminal-sandbox-' + stamp)
    backup.mkdir(mode=0o700, parents=True)
    snapshot(cfg, backup / 'config.yaml')
    snapshot(PLUGIN, backup / 'plugin')
    snapshot(DROPIN, backup / 'dropin')
    snapshot(INGRESS, backup / 'default_ingress')
    snapshot(CAPABILITY, backup / 'capability')
    snapshot(Path('/etc/systemd/system') / (SERVICE + '.d'), backup / 'systemd-dropins')
    (backup / 'receipt.json').write_text(json.dumps({'service': SERVICE, 'stamp': stamp}))
    print('BACKUP=' + str(backup), flush=True)
    try:
        run('bash', str(HERE / 'setup.sh'))
        # Root-owned plugin cannot be replaced by model/terminal writes.
        if PLUGIN.is_symlink(): raise ValueError('refuse pre-existing plugin symlink')
        PLUGIN.mkdir(exist_ok=True)
        for filename in ['__init__.py', 'plugin.yaml']:
            run('install', '-m', '644', str(HERE / 'plugin' / filename), str(PLUGIN / filename))
        # Detach a symlink before editing: never mutate a shared release target.
        from ingress_patch import patch
        original = (INGRESS / '__init__.py').read_text()
        patched = patch(original)
        if INGRESS.is_symlink():
            copied = INGRESS.with_name('default_ingress.mts1-' + stamp)
            shutil.copytree(INGRESS.resolve(), copied, symlinks=True)
            INGRESS.unlink()
            copied.rename(INGRESS)
        (INGRESS / '__init__.py').write_text(patched)
        run('install', '-m', '644', str(HERE / 'capability.md'), str(CAPABILITY))
        DROPIN.write_text('[Unit]\nRequires=mimi-sandbox-sshd.service home-hermes-.hermes-cache-documents-sandbox.mount\nAfter=mimi-sandbox-sshd.service home-hermes-.hermes-cache-documents-sandbox.mount\n[Service]\nEnvironment=HERMES_MEDIA_DELIVERY_STRICT=1\nEnvironment=HERMES_MEDIA_TRUST_RECENT_FILES=0\n')
        apply_config(cfg, stamp)
        run('systemctl', 'daemon-reload')
        run('systemctl', 'restart', SERVICE)
        run('systemctl', 'is-active', SERVICE)
    except BaseException:
        restore_config(cfg, backup / 'config.yaml')
        restore(PLUGIN, backup / 'plugin')
        restore(INGRESS, backup / 'default_ingress')
        restore(CAPABILITY, backup / 'capability')
        restore(DROPIN, backup / 'dropin')
        run('systemctl', 'daemon-reload')
        run('systemctl', 'restart', SERVICE)
        raise

if __name__ == '__main__': main()
