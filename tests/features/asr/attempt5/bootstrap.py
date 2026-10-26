"""Load selected frozen direct producers without modifying I0/U09 sources."""
import hashlib
import json
import os
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT/'tests/features/asr/evidence/attempt5'
BACK = ROOT/'.local/backend'
I0 = Path(os.environ.get('UI26_I0_ROOT', ROOT.parent/'I0')).resolve()
U09 = Path(os.environ.get('UI26_U09_ROOT', ROOT.parent/'U09')).resolve()
NATIVE = Path(os.environ.get('UI26_NATIVE_ROOT', I0/'.local/i0-attempt6/native-original')).resolve()
MANIFEST = json.loads((EVIDENCE/'selected-inputs.json').read_text())


def source_path(entry):
    return {'U10': ROOT, 'I0': I0, 'U09': U09}[entry['producer']]/entry['path']


def stop_check():
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():
        raise RuntimeError('STOP_REQUESTED')


def load(name, entry):
    path = ROOT/entry['snapshot'] if 'snapshot' in entry else source_path(entry)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise RuntimeError('selected_source_drift:'+name)
    module = types.ModuleType(name)
    module.__file__ = str(path)
    module.__package__ = name.rpartition('.')[0]
    sys.modules[name] = module
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


def setup(native_home):
    stop_check()
    # Must be set before importing native modules; never read installed home.
    os.environ['HERMES_HOME'] = str(native_home)
    sys.path[:0] = list(map(str, (ROOT, I0, BACK, BACK/'core', NATIVE)))
    # Live producer drift is reported; snapshots remain the selected execution
    # inputs. Non-snapshotted direct runtime sources must still match exactly.
    for name, entry in MANIFEST['files'].items():
        path = ROOT/entry['snapshot'] if 'snapshot' in entry else source_path(entry)
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('selected_source_drift:'+name)
    files = MANIFEST['files']
    load('adapters.multimodal.ui26_materials', files['u09_materials_backend'])
    load('server.shared.materials', files['u09_materials_shared'])
    load('deploy.mimi_cli.ui26_host', files['i0_native_host'])
    return (load('u10_a5_u09_feature', files['u09_feature']),
            __import__('server.features.asr.feature', fromlist=['register']))


def drift():
    return [name for name, entry in MANIFEST['files'].items()
            if not source_path(entry).is_file() or
            hashlib.sha256(source_path(entry).read_bytes()).hexdigest() != entry['sha256']]
