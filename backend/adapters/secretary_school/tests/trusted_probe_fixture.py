"""Test-only inert system probes; never packaged into installed Student code."""
import json
import os
from pathlib import Path
import stat


def system_probe_command(name):
    """Return a fixed, root-owned canonical probe for the real runtime guard.

    The actual runtime still applies TrustedScenarioCommand to this exact path.
    Root ownership also keeps these fixtures valid under simulated geteuid()==1.
    No temporary executable, observation/evidence or acceptance is supplied.
    """
    if name not in ('true', 'false'):
        raise ValueError('unsupported_test_probe')
    configured = Path('/usr/bin')/name
    for node in (configured, *configured.parents):
        info = node.lstat()
        # Symlink permission bits do not control writes; its parent does.
        if info.st_uid != 0 or (not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o022):
            raise ValueError('mutable_system_test_probe: '+str(node))
    canonical = configured.resolve(strict=True)
    for node in (canonical, *canonical.parents):
        info = node.lstat()
        if info.st_uid != 0 or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022:
            raise ValueError('untrusted_canonical_test_probe: '+str(node))
    if not canonical.is_file() or not os.access(canonical, os.X_OK):
        raise ValueError('system_test_probe_unavailable')
    return [str(canonical)]


def probe_metadata():
    """Finite lstat facts only, for existing CI readiness/failure evidence."""
    # Diagnostic process only: the installed test parent needs no source Core
    # import. Its env-scrubbed runtime child validates using installed code.
    from assisthub_core.skills_release.runtime import TrustedScenarioCommand

    reports = []
    for name in ('true', 'false'):
        configured = Path('/usr/bin')/name
        report = dict(configured=str(configured), nodes=[])
        reports.append(report)
        paths = [configured]
        try:
            canonical = configured.resolve(strict=True)
            report['canonical'] = str(canonical)
            paths.append(canonical)
        except (OSError, RuntimeError) as error:
            report['resolve_error'] = type(error).__name__
        for node in dict.fromkeys(p for path in paths for p in (path, *path.parents)):
            fact = dict(path=str(node))
            report['nodes'].append(fact)
            try:
                info = node.lstat()
                fact.update(uid=info.st_uid, mode=oct(stat.S_IMODE(info.st_mode)),
                            link=os.readlink(node) if stat.S_ISLNK(info.st_mode) else None)
            except OSError as error:
                fact['error'] = type(error).__name__
        for label, path in zip(('configured_guard', 'canonical_guard'), paths):
            try:
                TrustedScenarioCommand([str(path)])
                report[label] = 'PASS'
            except (OSError, ValueError) as error:
                report[label] = type(error).__name__+': '+str(error)
    return reports


if __name__ == '__main__':
    print(json.dumps(probe_metadata(), sort_keys=True))
