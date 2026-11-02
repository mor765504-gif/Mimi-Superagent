"""Run the exact copied script with only filesystem/process endpoint ports set.

No AST extraction/reimplementation. Actual Sess JSONRPC, watch subprocess,
search/order/seen/digest/cleanup and patched publisher run from the copied file.
"""
import importlib.util
import os
from pathlib import Path
import sys

source, runtime = Path(sys.argv[1]), Path(sys.argv[2])
args = sys.argv[3:]
spec = importlib.util.spec_from_file_location('installed_round_under_test', source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.STATE = runtime / 'state'
module.SEEN = module.STATE / 'seen.json'
module.DIGEST_DIR = runtime / 'digests'
scratch_root = runtime / 'scratch-root'
scratch_root.mkdir(exist_ok=True)
module.tempfile.tempdir = str(scratch_root)
module.VENV = sys.executable
fixtures = Path(__file__).resolve().parent
module.MCP = str(runtime / 'fake-mcp')
module.WATCH = str(fixtures / 'fake_watch.py')
module.time.sleep = lambda _: None  # deterministic local fixture; no real pacing claim
sys.argv = [str(source), *args]
raise SystemExit(module.main())
