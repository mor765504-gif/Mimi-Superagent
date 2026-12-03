"""Loopback test server exposing real target_role Seam-1 routes for JS contract tests."""
import json
from pathlib import Path
import sys
import threading

REPO_ROOT = Path(__file__).resolve().parents[4]
FRONTEND_ROOT = REPO_ROOT / 'frontend'
for entry in (str(REPO_ROOT), str(FRONTEND_ROOT), str(REPO_ROOT / 'core')):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from deploy.mimi_cli.tests.test_v17_w01_run_control import ControlledHermesRuntime
from server.app import App, create_server
from server.features.target_role.feature import register as register_target_role
from server.features.target_role.hermes import HermesClient


def main() -> None:
    runtime = ControlledHermesRuntime()
    identity = {
        'authenticated': True,
        'principal': 'js-tester',
        'profile': 'default',
        'allowed_sessions': ['s1'],
        'allowed_seats': [],
    }
    app = App(root=FRONTEND_ROOT, services={'target_role': {'hermes': HermesClient(runtime.base_url)}})
    app.set_auth_provider(lambda _: dict(identity))
    register_target_role(app)

    # Test-only control endpoints under /api/features/_test_control so JS can
    # release gates or switch steer_mode deterministically without sleeps.
    @app.route('POST', '/api/features/_test_control/release')
    def release(request):
        rid = (request.json or {}).get('run_id')
        runtime.release(rid)
        return {'released': rid}

    @app.route('POST', '/api/features/_test_control/mode')
    def mode(request):
        body = request.json or {}
        if 'steer_mode' in body:
            runtime.steer_mode = body['steer_mode']
        if 'auto_complete' in body:
            runtime.auto_complete = bool(body['auto_complete'])
        return {'ok': True}

    @app.route('GET', '/api/features/_test_control/state')
    def state(request):
        with runtime.lock:
            return {
                'posts': [p[1].get('message') for p in runtime.posts],
                'stop_calls': list(runtime.stop_calls),
                'upstream_interrupted_on_disconnect': runtime.upstream_interrupted_on_disconnect,
                'runs': {k: dict(v) for k, v in runtime.runs.items()},
            }

    server = create_server(app, 0)
    print(json.dumps({'port': server.server_port}), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        runtime.close()


if __name__ == '__main__':
    main()
