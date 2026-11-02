"""Record exact targeted commands/output without overwriting earlier attempts."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'tests/features/attachments/evidence/attempt3'
if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():
    raise SystemExit('STOP_REQUESTED')
label, *command = sys.argv[1:]
target = OUT / (label + '.txt')
if target.exists():
    raise SystemExit('Evidence already exists: ' + str(target))
result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
target.write_bytes(result.stdout)
ledger = OUT / 'commands.json'
entries = json.loads(ledger.read_text()) if ledger.exists() else []
entries.append(dict(command=command, cwd=str(ROOT), exit=result.returncode, output=str(target.relative_to(ROOT))))
ledger.write_text(json.dumps(entries, indent=2) + '\n')
sys.stdout.buffer.write(result.stdout)
print('EXIT:', result.returncode)
raise SystemExit(result.returncode)
