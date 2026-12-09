"""Optional selection leaves must not enter the default installed closure."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from adapters.secretary_school.tests.test_student_input_wiring import WiringFixture


REPO = Path(__file__).resolve().parents[3]


class FiniteSelectionRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='school-selection-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name).resolve()
        cls.root.chmod(0o700)
        cls.app = cls.root/'app'
        # Use the same static distribution as the existing closure repro; do
        # not accidentally resolve optional leaves from the source checkout.
        values = {}
        for node in ast.parse((REPO/'deploy/mimi_cli/payload.py').read_text()).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                try:
                    values[node.targets[0].id] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    pass
        names = sum((values[k] for k in ('STUDENT_FILES', 'FOUNDATION_CORE_FILES', 'REGISTERED_CORE_FILES',
            'LARK_STATUS_FILES', 'NOTIFY_FILES', 'WECOM_CARD_FILES')), ())
        for name in names:
            target = cls.app/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO/name, target)

    def run_finite(self, checks):
        script = '''
import builtins,json,sys
from pathlib import Path
sys.path[:0] = [sys.argv[1],sys.argv[1]+'/core']
from adapters.secretary_school.core_runtime import build_student_selection_handlers
from adapters.secretary_school.runtime import refused
from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
assert Path(sys.modules['adapters.secretary_school.core_runtime'].__file__).is_relative_to(Path(sys.argv[1]))
assert not (Path(sys.argv[1])/'adapters/share_intake').exists()
root=Path(sys.argv[2]); signer=TurnSigner(b's'*32,owner='owner',chat='chat')
verifier=TurnVerifier(b's'*32,owner='owner',chat='chat')
config=dict(owner='owner',chat='chat',core=dict(socket=str(root/'worker.sock'),host_socket=str(root/'host.sock')))
entries={kind:dict(kind=kind,principal=dict(sender='owner',chat='chat',profile='secretary-school'),
    school=dict(site_ref='site',account_ref='account',term_ref='term',course_ref='course',cohort_ref='cohort'),
    checkpoint_dir=str(root/(kind+'-cp'))) for kind in ('manual','document')}
path=root/'inputs.json';path.write_text(json.dumps(dict(version=1,bindings=entries)));path.chmod(0o600)
events={kind:dict(sender='owner',chat='chat',profile='secretary-school',event_id=kind+'-event',
    text='student input '+kind+' '+kind+' selected') for kind in entries}
args={kind:dict(school_selector=kind,selector='selected') for kind in entries}
def invoke(handlers,kind,credential=None):
    name='import_student_'+kind
    credential=signer.issue(events[kind],name,args[kind]) if credential is None else credential
    return handlers[0 if kind=='manual' else 1](name,args[kind],credential,events[kind])
calls=[]
def unexpected(*a,**kw):
    calls.append('unexpected');raise AssertionError('host port used before admission')
authority=type('Authority',(),{'check_manual':staticmethod(unexpected)})()
deps=dict(client=object(),selection_loader=unexpected,selection_authority=authority,
    manual_consent=unexpected,document_consent=unexpected,document_context=unexpected)
'''+checks
        result = subprocess.run([sys.executable, '-I', '-B', '-c', script,
            str(self.app), str(self.root)], cwd=self.root,
            env=dict(PATH='/usr/bin:/bin', PYTHONDONTWRITEBYTECODE='1',
                PYTHONNOUSERSITE='1', TMPDIR=str(self.root)),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_absent_bindings_and_each_absent_host_port_refuse_without_leaf_imports(self):
        self.run_finite('''
original=builtins.__import__
def guarded(name,*a,**kw):
    if name.startswith(('adapters.share_intake','adapters.multimodal')) or name in (
            'manual_consumer','manual_port','document_consumer','document_port'):
        raise AssertionError('optional leaf imported: '+name)
    return original(name,*a,**kw)
builtins.__import__=guarded
handlers=build_student_selection_handlers(None,verifier,config,**deps)
for kind in entries: assert invoke(handlers,kind)==refused()
config['student_inputs_file']=str(path)
for missing in ('selection_loader','selection_authority','manual_consent','document_consent','document_context'):
    selected=dict(deps);selected[missing]=None
    handlers=build_student_selection_handlers(None,verifier,config,**selected)
    kinds=entries if missing.startswith('selection_') else (('manual',) if missing=='manual_consent' else ('document',))
    for kind in kinds: assert invoke(handlers,kind)==refused(),missing
assert not calls
assert not any(n.startswith(('adapters.share_intake','adapters.multimodal')) for n in sys.modules)
''')

    def test_configured_missing_leaf_is_unknown_without_host_use_or_success(self):
        self.run_finite('''
config['student_inputs_file']=str(path)
handlers=build_student_selection_handlers(None,verifier,config,**deps)
for kind in entries:
    assert invoke(handlers,kind)==dict(status='unknown',data=None,gaps=[kind+'_submission_unknown'])
assert not calls
''')

    def test_invalid_turn_is_checked_before_optional_import_or_host_use(self):
        self.run_finite('''
config['student_inputs_file']=str(path)
original=builtins.__import__
def guarded(name,*a,**kw):
    if name.startswith(('adapters.share_intake','adapters.multimodal')):
        calls.append('import');raise AssertionError('optional leaf imported before authentication')
    return original(name,*a,**kw)
builtins.__import__=guarded
handlers=build_student_selection_handlers(None,verifier,config,**deps)
for kind in entries:
    assert invoke(handlers,kind,credential={})==dict(status='unknown',data=None,gaps=[kind+'_submission_unknown'])
assert not calls
''')


class ConfiguredSelectionRuntimeTests(WiringFixture, unittest.TestCase):
    def test_manual_does_not_load_document_or_multimodal_leaves(self):
        import builtins
        original = builtins.__import__
        attempted = []

        def guarded(name, *args, **kwargs):
            if name.startswith('adapters.multimodal') or name in ('document_consumer', 'document_port'):
                attempted.append(name)
                raise ImportError('document leaf unavailable')
            return original(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=guarded):
            self.rebuild()
            result = self.call('manual')
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(attempted, [])
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))

    def test_document_does_not_load_manual_consumer_or_port(self):
        import builtins
        original = builtins.__import__
        attempted = []

        def guarded(name, *args, **kwargs):
            if name in ('manual_consumer', 'manual_port'):
                attempted.append(name)
                raise ImportError('manual leaf unavailable')
            return original(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=guarded):
            self.rebuild()
            result = self.call('document')
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(attempted, [])
        self.assertEqual(self.counts(), (1, 1, 0, 0, 0))


if __name__ == '__main__':
    unittest.main()
