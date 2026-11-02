"""Local exercise of a6 effect evidence; not Linux credential execution."""
import ast
import asyncio
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


proof = load('a6_proof', HERE / 'verify_cross_uid_linux_a6.py')
product = load('a6_product', HERE.parents[2] / '.local/backend/deploy/hermes/ui26_connections_bridge.py')


class EffectEvidenceTests(unittest.TestCase):
    def test_a5_identity_and_policy_functions_are_preserved(self):
        def functions(path):
            source = path.read_text()
            return {node.name: ast.get_source_segment(source, node) for node in ast.parse(source).body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        old = functions(HERE / 'a6-baseline/verify_cross_uid_linux_a4.py')
        new = functions(HERE / 'verify_cross_uid_linux_a6.py')
        for name in old.keys() - {'serve', 'child', 'main'}:
            with self.subTest(name=name):
                self.assertEqual(old[name], new[name])

    def test_effect_evidence_rejects_missing_extra_or_reset_effects(self):
        good = dict(adapter_effects=['connect', 'disconnect'], connect_calls=1, disconnect_calls=1)
        self.assertEqual(proof.effect_evidence([dict(adapter_effects=[]), good]), good)
        for records in ([], [dict(adapter_effects=[])],
                        [dict(adapter_effects=['connect']), good],
                        [dict(adapter_effects=[]), dict(good, connect_calls=2)],
                        [dict(adapter_effects=[]), dict(good, adapter_effects=['disconnect'])],
                        [dict(adapter_effects=[]), dict(good, adapter_effects=['connect', 'disconnect', 'connect'])]):
            with self.subTest(records=records), self.assertRaises(proof.IdentityError):
                proof.effect_evidence(records)

    def test_actual_server_effect_snapshots_and_denied_calls(self):
        with tempfile.TemporaryDirectory(prefix='u07-a6-counts-') as tmp:
            stage = Path(tmp).resolve()
            (stage / 'config').mkdir(mode=0o700)
            endpoint = stage / 'bridge.sock'
            config = stage / 'config/bridge.json'
            config.write_text(json.dumps(dict(socket=str(endpoint),
                bindings={'isolated': dict(profile='isolated', bot_id='isolated-bot')})))
            config.chmod(0o600)
            output = io.StringIO()
            async def run():
                active = {}
                async def start(runner):
                    active['runner'] = runner
                    await product.start_from_config(runner)
                def clients(size):
                    self.assertEqual(size, 1)
                    client = product.BridgeClient(endpoint, 'isolated', 'isolated', 'isolated-bot')
                    self.assertTrue(client.call('connect')['healthy'])
                    self.assertFalse(client.call('disconnect')['healthy'])
                    active['runner']._ui26_connections_bridge.allowed_peer_uids = {os.getuid()+1}
                    for operation in ('connect', 'disconnect'):
                        with self.assertRaises(product.BridgeError) as caught:
                            client.call(operation)
                        self.assertEqual((caught.exception.code, caught.exception.status),
                                         ('wecom_bridge_peer_denied', 403))
                    return b'x'
                with patch.object(proof.sys, 'stdin', SimpleNamespace(buffer=SimpleNamespace(read=clients))):
                    await proof.serve(SimpleNamespace(stage=stage),
                        SimpleNamespace(start_from_config=start, stop_bridge=product.stop_bridge))
            with patch.dict(os.environ), patch.dict(sys.modules), contextlib.redirect_stdout(output):
                asyncio.run(run())
            records = [json.loads(line) for line in output.getvalue().splitlines()]
            final = proof.effect_evidence(records)
            self.assertEqual(final['connect_calls'], 1)
            self.assertEqual(final['disconnect_calls'], 1)
            self.assertFalse(endpoint.exists())


if __name__ == '__main__':
    unittest.main()
