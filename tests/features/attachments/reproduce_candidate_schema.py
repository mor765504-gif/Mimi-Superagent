"""Reproduce the old unconditional fixture SQL against the exact candidate Store."""
import os
from pathlib import Path
import sys
import tempfile
sys.dont_write_bytecode=True
backend=Path(os.environ['UI26_U09_BACKEND_ROOT']).resolve()
sys.path[:0]=[str(backend),str(backend/'core')]
from assisthub_core.store import Store
with tempfile.TemporaryDirectory(prefix='u09-a4-before-') as temp:
    root=Path(temp)
    store=Store(root/'core.db',root/'blobs')
    try:
        print('Store:',sys.modules[Store.__module__].__file__,flush=True)
        print('schema_version:',store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],flush=True)
        store.conn.executescript((backend/'core/assisthub_core/ui26_schema_attachments.sql').read_text())
    finally:
        store.close()
