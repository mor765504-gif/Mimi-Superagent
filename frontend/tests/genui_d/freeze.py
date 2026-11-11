"""Freeze a declared fixture candidate, without Git; refresh after product owners finish."""
import argparse
import json
from pathlib import Path
import shutil
from source_manifest import SOURCE_TREES, source_path, source_mapping, source_hashes

parser = argparse.ArgumentParser()
parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[3])
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
root, out = args.root.resolve(), args.output.resolve()
if out.exists():
    raise SystemExit('Choose a new snapshot directory')
if out == root or out in root.parents:
    raise SystemExit('Output must not contain source')
before = source_hashes(root)
mapping = source_mapping(root)
for folder in SOURCE_TREES:
    shutil.copytree(source_path(root, folder), out / folder, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
shutil.copyfile(root / 'frontend/index.html', out / 'frontend/index.html')
if source_hashes(root) != before or source_hashes(out) != before:
    raise SystemExit('Source changed during freeze; reject this snapshot')
# Preserve legacy interactive shell path; the final server derives /d/final from original index.
html = (root / 'frontend/index.html').read_text().replace('/web/', '/frontend/web/').replace('/frontend/web/shell/main.js', '/frontend/tests/genui_d/shell-entry.mjs')
(out / 'frontend/tests/genui_d/shell.html').write_text(html)
(out / 'manifest.json').write_text(json.dumps({'scope': 'declared fixture candidate only; NOT final repair acceptance', 'sha256': source_hashes(out),
    'fixture_layout': 'canonical flat test fixture',
    'source_mapping': mapping, 'source_sha256': before,
    'derived_files': ['frontend/tests/genui_d/shell.html']}, indent=2))
# No private absolute origin is serialized.
print('Frozen fixture manifest written')
