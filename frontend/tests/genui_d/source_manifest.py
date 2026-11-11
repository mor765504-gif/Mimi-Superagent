"""Content identities only; never machine paths, sessions, credentials or Git effects."""
import hashlib
from pathlib import Path

SOURCE_TREES = ('core', 'deploy/hermes', 'frontend/web', 'frontend/server', 'frontend/tests/genui_d')

def source_files(root):
    files = [root / 'frontend/index.html']
    for tree in SOURCE_TREES:
        files.extend(p for p in (root / tree).rglob('*') if p.is_file() and
                     '__pycache__' not in p.parts and p.suffix != '.pyc')
    return sorted(files)

def source_hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in source_files(root)}

def final_html(root):
    html = (root / 'frontend/index.html').read_text()
    source = 'src="/web/shell/main.js"'
    if html.count(source) != 1:
        raise ValueError('Expected exactly one original shell entry')
    return html.replace(source, 'src="/frontend/tests/genui_d/shell-entry.mjs?final"')
