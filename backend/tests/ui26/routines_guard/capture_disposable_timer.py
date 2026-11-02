"""ExecStart for C0's unique disposable Linux source service only."""
from pathlib import Path
import sys
BACKEND=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(BACKEND),str(BACKEND/'core')]
from deploy.hermes.ui26_routines_hook import capture_source_timer
if __name__=='__main__':
    root,job,*command=sys.argv[1:]
    raise SystemExit(capture_source_timer(root,job,command))
