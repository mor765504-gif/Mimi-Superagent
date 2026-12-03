"""Input-runner boundary regressions, not live WPE/business acceptance.

No product WebDriver client or session-bound runner is provisioned in this
checkout. Real guest closure requires that dependency and a working Lima
transport; stock WPEWebDriver packages do not satisfy the probe contract.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.browser_runtime.engine import EnvironmentTransportError
from adapters.browser_runtime.wpe_driver import LimaWPEBackend, WPENativeDriver


class GuestInputTests(unittest.TestCase):
    def test_text_reaches_process_runner_without_shell_interpretation(self):
        # Synthetic runner, real subprocess and independent file readback. This
        # establishes payload delivery only, not guest/browser input acceptance.
        with tempfile.TemporaryDirectory(prefix='wpe-input-') as td:
            path = Path(td) / 'received.json'
            text = '中文 🧪\n\"; $(touch SHOULD_NOT_EXIST) `id` \\ end'

            def runner(action, payload):
                proc = subprocess.run(
                    [sys.executable, '-B', '-c',
                     'import json,sys; from pathlib import Path; '
                     'p=json.load(sys.stdin); '
                     'Path(sys.argv[1]).write_text(json.dumps(p)); '
                     'print(json.dumps({"typed_len":len(p["text"])}))', str(path)],
                    input=json.dumps(payload), text=True, capture_output=True,
                    check=True, cwd=td, timeout=5,
                )
                self.assertEqual(action, 'type_text')
                return json.loads(proc.stdout)

            backend = LimaWPEBackend(input_runner=runner, production=True)
            result = asyncio.run(backend.type_text(text))
            self.assertEqual(json.loads(path.read_text()), {'text': text, 'typed_len': len(text)})
            self.assertEqual(result, {'typed_len': len(text)})
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()), ['received.json'])

    def test_existing_action_acknowledgements_and_async_runner(self):
        calls = []

        async def runner(action, payload):
            calls.append((action, dict(payload)))
            return payload

        async def exercise():
            backend = LimaWPEBackend(input_runner=runner, production=True)
            self.assertEqual(await backend.click(10, 20), {'clicked': [10, 20]})
            self.assertEqual(await backend.key('Enter'), {'key': 'Enter'})
            self.assertEqual(await backend.scroll(-2, 100), {'dx': -2, 'dy': 100})
            self.assertEqual(await backend.type_text(''), {'typed_len': 0})

        asyncio.run(exercise())
        self.assertEqual([call[0] for call in calls], ['click', 'key', 'scroll', 'type_text'])

    def test_missing_wrong_and_boolean_acknowledgements_are_rejected(self):
        for result in ({}, {'ok': True}, {'typed_len': 0}, {'typed_len': True},
                       {'typed_len': 1.0}, {'typed_len': '1'}, None, 'WAIT',
                       {'typed_len': 1, 'status': 'WAIT'},
                       {'typed_len': 1, 'status': 'UNKNOWN'},
                       {'typed_len': 1, 'ok': False},
                       {'typed_len': 1, 'error': 'unsupported'}):
            with self.subTest(result=result):
                backend = LimaWPEBackend(input_runner=lambda *_: result, production=True)
                with self.assertRaisesRegex(RuntimeError, 'unconfirmed|fail_closed'):
                    asyncio.run(backend.type_text('x'))

    def test_other_action_mismatches_are_rejected(self):
        async def exercise():
            for method, args, result in (
                ('click', (10, 20), {'clicked': [10, 21]}),
                ('key', ('Enter',), {'key': 'Escape'}),
                ('scroll', (0, 100), {'dx': 0}),
            ):
                with self.subTest(method=method):
                    backend = LimaWPEBackend(input_runner=lambda *_: result, production=True)
                    with self.assertRaisesRegex(RuntimeError, 'wpe_input_unconfirmed'):
                        await getattr(backend, method)(*args)
        asyncio.run(exercise())

    def test_runner_cannot_rewrite_expected_acknowledgement(self):
        def runner(action, payload):
            payload['clicked'][0] = 999
            return payload

        backend = LimaWPEBackend(input_runner=runner, production=True)
        with self.assertRaisesRegex(RuntimeError, 'wpe_input_unconfirmed'):
            asyncio.run(backend.click(10, 20))

    def test_unsupported_action_never_reaches_runner(self):
        calls = []
        backend = LimaWPEBackend(input_runner=lambda *args: calls.append(args), production=True)
        with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
            asyncio.run(backend._run_input_action('execute_script', {}))
        self.assertEqual(calls, [])

    def test_missing_runner_stays_fail_closed_for_all_inputs(self):
        async def exercise():
            backend = LimaWPEBackend(production=True)
            for method, args in (('click', (1, 2)), ('key', ('Enter',)),
                                 ('type_text', ('x',)), ('scroll', (0, 10))):
                with self.subTest(method=method):
                    with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                        await getattr(backend, method)(*args)
        asyncio.run(exercise())

    def test_missing_probe_real_shell_does_not_confirm_navigation(self):
        def runner(argv, timeout=20):
            return subprocess.run(['/bin/bash', '-lc', argv[-1]],
                                  stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=timeout, check=False)

        with tempfile.TemporaryDirectory(prefix='wpe-no-probe-') as td:
            backend = LimaWPEBackend(rootfs_path=td, runner=runner, production=True)
            with self.assertRaisesRegex(RuntimeError, 'backend_unavailable_fail_closed'):
                asyncio.run(backend.navigate('http://127.0.0.1:1/'))
            self.assertEqual(asyncio.run(backend.current_url()), 'about:blank')

    def test_unconfirmed_input_sets_unknown_and_blocks_next_mutation(self):
        calls = []

        def runner(*args):
            calls.append(args)
            return {}

        driver = WPENativeDriver(backend=LimaWPEBackend(input_runner=runner, production=True),
                                 production=True)
        async def exercise():
            for text in ('first', 'second'):
                with self.assertRaises(EnvironmentTransportError) as err:
                    await driver.type_text(text)
                self.assertEqual(err.exception.code, 'COMMIT_UNKNOWN')
            self.assertEqual(driver.commit_status, 'UNKNOWN')
        asyncio.run(exercise())
        self.assertEqual(len(calls), 1)

    def test_runner_exception_remains_unknown_without_retry(self):
        calls = []

        async def runner(*args):
            calls.append(args)
            raise TimeoutError('unconfirmed')

        driver = WPENativeDriver(backend=LimaWPEBackend(input_runner=runner, production=True),
                                 production=True)
        with self.assertRaises(EnvironmentTransportError) as err:
            asyncio.run(driver.type_text('x'))
        self.assertEqual(err.exception.code, 'COMMIT_UNKNOWN')
        self.assertEqual(driver.commit_status, 'UNKNOWN')
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
