"""Run fixed owner assertions against this candidate and pinned source copies.

Only filesystem locations/output locations are relocated. Domain assertions and
verifiers are unchanged. No feature-owner working tree is imported or edited.
"""
import argparse
import os
from pathlib import Path
import sys
import types
import unittest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('kind', choices=('identity', 'approval'))
    parser.add_argument('--original', required=True, type=Path)
    parser.add_argument('--patched', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    lab = Path(__file__).resolve().parents[3]
    backend = lab/'.local/backend'
    original, patched, out = (p.resolve() for p in (args.original, args.patched, args.output))
    out.mkdir(parents=True, exist_ok=True)
    sys.path[:0] = [str(lab), str(backend), str(backend/'core')]
    if args.kind == 'identity':
        path = backend/'tests/ui26/target_role/test_message_identity.py'
        source = path.read_text()
        source = source.replace("ROOT = Path(__file__).resolve().parents[5]", 'ROOT = '+repr(lab))
        source = source.replace("SOURCE = ROOT/'.local/hermes-identity'", 'SOURCE = '+repr(original))
        source = source.replace("RUNTIME = SOURCE/'runtime'", 'RUNTIME = '+repr(patched))
        source = source.replace("SOURCE/'turn_finalizer.py'", "SOURCE/'agent/turn_finalizer.py'")
        source = source.replace("ROOT.parent/'sources/hermes-api_server.py'", "SOURCE/'gateway/platforms/api_server.py'")
        source = source.replace("ROOT.parent/'sources/hermes-api_server_runs.py'", "SOURCE/'gateway/platforms/api_server_runs.py'")
        for owner in ('U25', 'U09', 'U13', 'U05', 'U11'):
            source = source.replace("ROOT.parent/'"+owner+"/", "ROOT/'")
        source = source.replace("ROOT/'tests/features/target_role/evidence/repair-attempt3'", repr(out))
        consumer = (lab/'tests/features/target_role/native-consume.mjs').read_text()
        consumer = consumer.replace('../../../web/', (lab/'web').as_uri()+'/')
        consumer = consumer.replace('../../../../U25/web/', (lab/'web').as_uri()+'/')
        (out/'native-consume.mjs').write_text(consumer)
        source = source.replace("ROOT/'tests/features/target_role/native-consume.mjs'", repr(out/'native-consume.mjs'))
        # Add a cross-consumer assertion; no owner assertion is removed.
        source = source.replace("self.write('native-app.u13.json',record)", """self.write('native-app.u13.json',record)
                from deploy.hermes.ui26_actions import CoreActionService
                actions=CoreActionService(store,blocks,None)
                plain=await asyncio.to_thread(actions.plain,sid,mid,auth)
                self.assertIn('Read 4 hours',plain['text'])
                self.assertEqual((await asyncio.to_thread(blocks.get,sid,mid,auth))['message_id'],mid)
                self.write('native-app.u14.json',plain)""")
    else:
        path = backend/'tests/ui26/approval/test_native_call_path.py'
        source = path.read_text()
        source = source.replace("ROOT=Path(__file__).resolve().parents[3]", 'ROOT='+repr(backend))
        source = source.replace("u11=importlib.util.module_from_spec(spec);spec.loader.exec_module(u11)",
            "from deploy.hermes import patch_hermes_approval as u11")
        source = source.replace("SUPPLIED=LAB.parent/'sources'", 'SUPPLIED='+repr(original))
        source = source.replace("FETCHED=LAB/'.local/native-source'", 'FETCHED='+repr(original))
        mapping = {'hermes-api_server_runs.py':'gateway/platforms/api_server_runs.py',
            'hermes-api_server.py':'gateway/platforms/api_server.py',
            'hermes-agent-tool_executor.py':'agent/tool_executor.py',
            'hermes-tools-approval_gateway_wait.py':'tools/approval_gateway_wait.py',
            'hermes-tools-approval_context.py':'tools/approval_context.py',
            'hermes-tools-approval.py':'tools/approval.py',
            'tools-terminal_tool.py':'tools/terminal_tool.py',
            'tools-approval_detection.py':'tools/approval_detection.py',
            'tools-approval_floors.py':'tools/approval_floors.py',
            'tools-approval_human_wait.py':'tools/approval_human_wait.py'}
        mapping.update({'agent-terminal_approval_batch.py':'agent/terminal_approval_batch.py',
                        'tools-terminal_tool_result.py':'tools/terminal_tool_result.py',
                        'tools-registry.py':'tools/registry.py'})
        for old,new in mapping.items(): source=source.replace("/'"+old+"'", "/'"+new+"'")
        # Use the shared root composition for the ORIGINAL native caller tests.
        source = source.replace("self.bridge=u11.install_native_approval_bridge(self.adapter,self.authority,identity_for_run=lambda run:self.identity,compensation_for_call=compensation)", """from deploy.mimi_cli.ui26_host import compose
        old=self.authority
        class Transport:
            def request(inner,service,path,method='GET',body=None):
                if path.endswith('/approval'):return old.approve('native-run',body['choice'],body['request_id'])
                if path.endswith('/stop'):return old.stop('native-run')
                return dict(run_id='native-run',status='running')
        class Host:
            store=self.store
            def bind_ui26(inner,*args):pass
        services=compose(Host(),lab_root=LAB,identity_for=lambda selector:self.identity,
            native_for=lambda identity:None,u01_request=lambda *a,**k:None,
            approval=dict(transport=Transport(),action_bindings={},native_adapter=self.adapter,
                identity_for_run=lambda run:self.identity,compensation_for_call=compensation))
        self.authority=services['approval']
        self.bridge=services['ui26.approval_bridge']
        self.assertIs(self.bridge.authority,self.authority)""")
    module = types.ModuleType('candidate_native_'+args.kind)
    module.__file__ = str(path)
    module.PosixPath = Path
    sys.modules[module.__name__] = module
    (out/'relocated-test.py').write_text(source)
    exec(compile(source,str(path),'exec'),module.__dict__)
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(module))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
