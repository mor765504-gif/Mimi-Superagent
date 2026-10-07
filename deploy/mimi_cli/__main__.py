"""python -m deploy.mimi_cli install|doctor|status --root <absolute-path>."""
import argparse
import json
from pathlib import Path

from .doctor import observe
from .install import FakeExecutor, install
from .status import status


def main(argv=None):
    parser = argparse.ArgumentParser(description='Mimi local foundation; service activation is a later gate.')
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('install')
    setup.add_argument('--root', type=Path, required=True)
    setup.add_argument('--config', type=Path, required=True)
    setup.add_argument('--executor', choices=('plan', 'fake'), default='plan')
    setup.add_argument('--fake-fail', choices=('daemon-reload', 'enable:mimi-core.service'))
    for command in ('doctor', 'status'):
        commands.add_parser(command).add_argument('--root', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'install':
            if args.fake_fail and args.executor != 'fake':
                raise ValueError('fake_failure_requires_fake_executor')
            result = install(args.root, args.config,
                             executor=FakeExecutor(args.fake_fail) if args.executor == 'fake' else None)
        else:
            result = observe(args.root) if args.command == 'doctor' else status(args.root)
        print(json.dumps(result, sort_keys=True))
        return 0 if result['state'] in ('prepared', 'healthy') else 1
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        # Emit finite local reasons only; never dump JSON values, secret paths or remote text.
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).replace('_', '').isalnum() else type(exc).__name__
        print(json.dumps({'state': 'failed', 'reason': reason}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
