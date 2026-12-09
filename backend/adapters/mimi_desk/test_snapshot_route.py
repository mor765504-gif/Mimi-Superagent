"""Exercise the checked-in Hermes snapshot's shared ingress and API auth handlers."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SNAPSHOT = (Path.home() / 'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017')


@unittest.skipUnless((SNAPSHOT / 'gateway/platforms/shared_ingress.py').is_file(),
                     'read-only Hermes routing snapshot is not present')
class MultiplexRouteSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_path_dispatches_and_requires_profile_scoped_bearer_key(self):
        sys.path.insert(0, str(SNAPSHOT))
        from aiohttp import web
        from aiohttp.test_utils import make_mocked_request
        from gateway.platforms import shared_ingress
        from gateway.platforms.api_server import APIServerAdapter, _api_request_profile

        adapter = object.__new__(APIServerAdapter)
        default_key = '-'.join(('default', 'key', 'only'))
        adapter._api_key = default_key
        app = web.Application()

        async def handler(request):
            denied = adapter._check_auth(request)
            return denied or web.Response(text=request.path)

        app.router.add_post('/v1/chat/completions', handler)
        app.freeze()
        adapter._shared_ingress_app = app
        runner = SimpleNamespace(_profile_adapters={'frugal': {'api_server': adapter}})

        async def dispatch(token):
            request = make_mocked_request('POST', '/p/frugal/v1/chat/completions',
                                          headers={'Authorization': 'Bearer ' + token})
            profile_token = _api_request_profile.set('frugal')
            try:
                return await shared_ingress.dispatch_profile_ingress(
                    runner, 'frugal', 'v1/chat/completions', request, scoped=True)
            finally:
                _api_request_profile.reset(profile_token)

        with patch('agent.secret_scope.get_secret', return_value='profile-scoped-key'), \
                patch('hermes_cli.auth.has_usable_secret', return_value=True):
            accepted = await dispatch('profile-scoped-key')
            self.assertEqual(accepted.status, 200)
            self.assertEqual(accepted.text, '/v1/chat/completions')
            rejected_default = await dispatch(default_key)
            self.assertEqual(rejected_default.status, 401)

        with patch('agent.secret_scope.get_secret', return_value=''), \
                patch('hermes_cli.auth.has_usable_secret', return_value=False):
            rejected_missing = await dispatch(default_key)
            self.assertEqual(rejected_missing.status, 401)
