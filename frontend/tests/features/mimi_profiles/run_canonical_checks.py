"""Owned, deadline-bounded child for detecting integration deadlocks."""
import subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[4]
try:
 result=subprocess.run([sys.executable,'-m','unittest','discover','-s','frontend/tests/features/mimi_profiles','-p','test_canonical.py'],cwd=root,timeout=100)
 raise SystemExit(result.returncode)
except subprocess.TimeoutExpired:
 print('FAIL: canonical integration child exceeded 100s deadline',file=sys.stderr);raise SystemExit(124)
