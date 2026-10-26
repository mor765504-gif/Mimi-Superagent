"""Read-only local syntax/hash verification for attempt4; no systemd execution."""
import ast
import hashlib
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[3]
baseline = json.loads((OUT / 'baseline.json').read_text())
candidate = json.loads((OUT / 'candidate-files.json').read_text())
for item in candidate:
    path = ROOT / '.local/backend' / item['path']
    text = path.read_text()
    ast.parse(text, filename=str(path))
    compile(text, str(path), 'exec')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256'], str(path)
unchanged = [item for item in baseline['preimages']
             if not item['path'].endswith('/linux_disposable_timer.py')]
unchanged += baseline['original_linux_evidence']
for item in unchanged:
    path = Path(item['path'])
    if not path.is_absolute():
        path = ROOT / path
    assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256'], str(path)
print(json.dumps({'status': 'PASS', 'syntax_files': len(candidate),
                  'candidate_hashes_match': True, 'unchanged_hashes': len(unchanged),
                  'evidence_level': 'local syntax/config/scope only; no Linux execution'}))
