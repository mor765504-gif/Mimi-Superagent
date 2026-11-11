"""Content identities only; never machine paths, sessions, credentials or Git effects."""
import hashlib
from pathlib import Path

SOURCE_TREES = ('core', 'deploy/hermes', 'frontend/web', 'frontend/server', 'frontend/tests/genui_d')

def backend_root(root):
    root = Path(root).resolve()
    # Existing candidate fixture contract: Core at root, or paired backend/.
    backend = root if (root / 'core/assisthub_core/server.py').is_file() else root / 'backend'
    if not (backend / 'core/assisthub_core/server.py').is_file():
        raise ValueError('Missing fixture Core source: ' + str(backend))
    return backend


def source_path(root, logical):
    root = Path(root).resolve()
    if logical == 'core' or logical.startswith(('core/', 'deploy/')):
        return backend_root(root) / logical
    return root / logical


def source_files(root):
    files = [source_path(root, 'frontend/index.html')]
    for tree in SOURCE_TREES:
        folder = source_path(root, tree)
        if not folder.is_dir():
            raise ValueError('Missing fixture source tree: ' + str(folder))
        files.extend(p for p in folder.rglob('*') if p.is_file() and
                     '__pycache__' not in p.parts and p.suffix != '.pyc')
    return sorted(files)


def source_mapping(root):
    """Logical frozen keys to actual source paths relative to the selected root."""
    root = Path(root).resolve()
    backend = backend_root(root)
    mapping = {}
    for path in source_files(root):
        if path.is_relative_to(backend / 'core') or path.is_relative_to(backend / 'deploy'):
            logical = path.relative_to(backend).as_posix()
        else:
            logical = path.relative_to(root).as_posix()
        mapping[logical] = path.relative_to(root).as_posix()
    return dict(sorted(mapping.items()))


def source_hashes(root):
    root = Path(root).resolve()
    return {logical: hashlib.sha256((root / actual).read_bytes()).hexdigest()
            for logical, actual in source_mapping(root).items()}


def final_html(root):
    html = (root / 'frontend/index.html').read_text()
    source = 'src="/web/shell/main.js"'
    if html.count(source) != 1:
        raise ValueError('Expected exactly one original shell entry')
    return html.replace(source, 'src="/frontend/tests/genui_d/shell-entry.mjs?final"')
