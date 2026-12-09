"""Focused U11 native timing checks; local file effects only, no network/Git.

Optional --integration-verifier delegates relocation/composition to I0's existing
native_checks.py unchanged. The loader selects named tests and imposes scheduling
barriers only; it never rewrites their domain assertions or authority implementation.
Each invocation requires a NEW output directory so old failures remain intact.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import sys
import threading
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
STOP = Path.home()/'.control-plane/failover/STOP_REQUESTED'
CASES = (
    'test_actual_native_approve_once_receipt_and_compensation',
    'test_actual_native_irreversible_preserves_original_result',
    'test_native_enrollment_deadline_update_rejects_stale_then_fresh_decision',
)
SOURCE_NAMES = {
    'hermes-api_server.py':'gateway/platforms/api_server.py',
    'hermes-api_server_runs.py':'gateway/platforms/api_server_runs.py',
    'hermes-agent-tool_executor.py':'agent/tool_executor.py',
    **{'hermes-tools-'+name+'.py':'tools/'+name+'.py' for name in
       ('approval_gateway_wait','approval_context','approval')},
    **{prefix+'-'+name+'.py':prefix+'/'+name+'.py' for prefix, names in
       [('tools', ('terminal_tool','approval_detection','approval_floors','approval_human_wait',
                   'terminal_tool_result','registry')), ('agent', ('terminal_approval_batch',))]
       for name in names},
    'model_tools.py':'model_tools.py',
}


def force_read_before_deadline_update(cls):
    setup = cls.asyncSetUp
    published_name = '_published_pending' if hasattr(cls, '_published_pending') else 'enrolled'
    published = getattr(cls, published_name)

    async def controlled_setup(self):
        await setup(self)
        self.a5_reached = threading.Event()
        self.a5_release = threading.Event()
        self.a5_updated = threading.Event()
        self.releases.append(self.a5_release)
        update = self.waiter._ui26_wait_deadline

        def controlled_update(event, deadline):
            self.a5_reached.set()
            if not self.a5_release.wait(5):
                raise TimeoutError('a5 native deadline scheduling barrier')
            update(event, deadline)  # Actual native metadata transaction, unchanged.
            self.a5_updated.set()
        self.waiter._ui26_wait_deadline = controlled_update

    async def controlled_published(self):
        a, event = await published(self)  # Actual initial authoritative read.
        self.assertTrue(await asyncio.to_thread(self.a5_reached.wait, 3))
        self.assertNotIn('deadline_source', a)
        self.a5_release.set()
        self.assertTrue(await asyncio.to_thread(self.a5_updated.wait, 3))
        current = self.authority.read(a['approval_id'], self.identity)
        self.assertEqual(current['deadline_source'], 'native_poll_event')
        self.assertEqual(current['status'], 'pending')
        self.assertGreater(current['version'], a['version'])
        self.assertEqual(current['request_id'], a['request_id'])
        print(json.dumps(dict(case=self._testMethodName, schedule='read-before-deadline-update',
            read_version=a['version'], current_version=current['version'],
            request_id=a['request_id'], status=current['status'])), flush=True)
        return a, event  # Preserve the stale snapshot; enrolled() must re-read it.

    cls.asyncSetUp = controlled_setup
    setattr(cls, published_name, controlled_published)


def main():
    command = [sys.executable, *sys.argv]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lab', type=Path, default=ROOT)
    parser.add_argument('--backend', type=Path, default=ROOT/'.local/backend')
    parser.add_argument('--native', type=Path, help='Pristine hierarchical native c075 source tree')
    parser.add_argument('--integration-verifier', type=Path, help='Fixed candidate I0 native_checks.py')
    parser.add_argument('--driver-snapshot', type=Path, help='Preserved pre-repair source; standalone only')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--case', action='append', choices=CASES)
    parser.add_argument('--schedule', choices=('forced', 'natural'), default='forced')
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args()
    if STOP.exists():
        raise SystemExit('STOP_REQUESTED; no checks started')
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    lab, backend, out = (p.resolve() for p in (args.lab, args.backend, args.output))
    if args.integration_verifier and (not args.native or args.driver_snapshot):
        parser.error('I0 composition requires --native and the actual backend test driver')
    if args.integration_verifier and (args.integration_verifier.resolve().parents[3] != lab
                                     or backend != lab/'.local/backend'):
        parser.error('I0 verifier must belong to --lab with its actual .local/backend')
    out.mkdir(parents=True, exist_ok=False)
    driver = (args.driver_snapshot or backend/'tests/ui26/approval/test_native_call_path.py').resolve()
    cases = args.case or list(CASES[:2])
    input_paths = [driver, backend/'deploy/hermes/patch_hermes_approval.py',
        backend/'core/assisthub_core/ui26_schema_approval.sql', lab/'web/features/approval/feature.js',
        Path(__file__).resolve()]
    if args.integration_verifier:
        input_paths.append(args.integration_verifier.resolve())
        input_paths.append(backend/'deploy/mimi_cli/ui26_host.py')
    if args.native:
        input_paths.extend(args.native.resolve()/name for name in SOURCE_NAMES.values())
    else:
        input_paths.extend((lab.parent/'sources' if name.startswith('hermes-') else
                            lab/'.local/native-source')/name for name in SOURCE_NAMES)
    def digests():
        return {str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in input_paths}
    before = digests()
    loaded = []

    def load_selected(module, *unused, **kwargs):
        cls = module.NativeCallPathTest
        selected = []
        for name in cases:
            if not hasattr(cls, name):
                raise ValueError('Required focused test missing: '+name)
            # The boundary test owns its two barriers; force only original cases.
            if args.schedule == 'forced' and name in CASES[:2]:
                focused = type('ForcedDeadline_'+name, (cls,), {'__module__':module.__name__})
                force_read_before_deadline_update(focused)
            else:
                focused = cls
            for _ in range(args.repeat):
                selected.append(focused(name))
        loaded.extend(test.id() for test in selected)
        return unittest.TestSuite(selected)

    log_path = out/'checks.txt'
    status = 1
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    sys.dont_write_bytecode = True
    with log_path.open('x') as log, patch('sys.stdout', log), patch('sys.stderr', log), \
            patch.object(unittest.defaultTestLoader, 'loadTestsFromModule', load_selected):
        if args.integration_verifier:
            sys.argv = [str(args.integration_verifier), 'approval', '--original', str(args.native.resolve()),
                '--patched', str(args.native.resolve()), '--output', str(out/'i0-relocation')]
            try:
                runpy.run_path(str(args.integration_verifier.resolve()), run_name='__main__')
            except SystemExit as result:
                status = result.code
        else:
            source = driver.read_text()
            source = source.replace('ROOT=Path(__file__).resolve().parents[3]', 'ROOT=Path('+repr(str(backend))+')')
            source = source.replace('LAB=ROOT.parent.parent', 'LAB=Path('+repr(str(lab))+')')
            if args.native:
                source = source.replace("SUPPLIED=LAB.parent/'sources'", 'SUPPLIED=Path('+repr(str(args.native.resolve()))+')')
                source = source.replace("FETCHED=LAB/'.local/native-source'", 'FETCHED=SUPPLIED')
                for old, new in SOURCE_NAMES.items():
                    source = source.replace("/'"+old+"'", "/'"+new+"'")
            module = types.ModuleType('u11_a5_native')
            module.__file__ = str(driver)
            sys.modules[module.__name__] = module
            exec(compile(source, str(driver), 'exec'), module.__dict__)
            status = 0 if unittest.TextTestRunner(verbosity=2).run(load_selected(module)).wasSuccessful() else 1
    after = digests()
    receipt = dict(status='PASS' if status == 0 and before == after and not STOP.exists() else 'FAIL',
        command=command,
        exit_status=status, platform=platform.platform(), python=sys.version, cases=loaded,
        schedule=args.schedule, repeat=args.repeat, source_sha256=before, source_unchanged=before==after,
        fixed_inputs=dict(lab='c553b433866b6d2249007e9b3a8f9e5637f8c1b2',
            backend='625182bf1b2fc886604d75dcec6314b100f49544',
            failed_combined_lab='7aa634361c80d9e2919a7c02d61a3ad34a39b418',
            failed_combined_backend='dc938d526f9be21482c39272c8edeedade6db05d',
            native='c07501ec411b5364e5b12b7258c25a6a4c758545', origin='C0 supplied; no Git verification'),
        evidence_level='actual pinned native method-source/waiter + real temporary Core/file effect; ancillary doubles retained',
        authority='I0 composed' if args.integration_verifier else 'owner direct',
        output=str(log_path), stop_requested=STOP.exists())
    (out/'receipt.json').write_text(json.dumps(receipt, indent=2)+'\n')
    print(json.dumps({k:receipt[k] for k in ('status','exit_status','authority','output','source_unchanged')}))
    return 0 if receipt['status']=='PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
