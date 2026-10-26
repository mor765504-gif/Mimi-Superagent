"""Explicit U10 test-helper source input; all domain imports use host sys.path.

The standalone U10 bootstrap is deliberately never imported/executed. Its
import-only constants are supplied here; setup is forbidden. No frozen modules,
manual schemas, backend/sys.path overlays or second provider factory.
"""
import builtins
import hashlib
import os
from pathlib import Path
import types


def stop_check():
    if Path(os.environ.get('UI26_STOP_REQUEST_FILE', Path.home()/'.control-plane/failover/STOP_REQUESTED')).exists():
        raise RuntimeError('STOP_REQUESTED')


def load_a5(source_root, *, i0_root, backend_root):
    stop_check()
    root = Path(source_root).resolve()
    helper = root/'tests/features/asr/attempt5'
    bootstrap = types.ModuleType('i0_a13_import_constants')
    bootstrap.ROOT, bootstrap.BACK, bootstrap.I0 = root, Path(backend_root), Path(i0_root)
    bootstrap.stop_check = stop_check
    def forbidden(*args, **kwargs):
        raise RuntimeError('standalone_a5_bootstrap_forbidden')
    bootstrap.setup = forbidden
    selected = {'bootstrap': bootstrap}
    hashes = {}
    original_import = builtins.__import__
    def selected_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 0 and name in selected:
            return selected[name]
        return original_import(name, globals, locals, fromlist, level)
    for name in ('account_usage', 'live_candidate', 'real_provider'):
        path = helper/(name+'.py')
        raw = path.read_bytes()
        module = types.ModuleType('i0_a13_'+name)
        module.__file__ = str(path)
        module.__dict__['__builtins__'] = dict(vars(builtins), __import__=selected_import)
        selected[name] = module
        exec(compile(raw, str(path), 'exec'), module.__dict__)
        hashes[str(path.relative_to(root))] = hashlib.sha256(raw).hexdigest()
    adapter = helper/'browser_adapter.mjs'
    hashes[str(adapter.relative_to(root))] = hashlib.sha256(adapter.read_bytes()).hexdigest()
    return types.SimpleNamespace(**{k:v for k,v in selected.items() if k!='bootstrap'},
                                 adapter=adapter, hashes=hashes)
