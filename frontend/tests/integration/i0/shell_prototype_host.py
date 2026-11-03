"""Explicit legacy shell-only scope; no feature/business acceptance claims.

Copy frozen assets verbatim except test-only feature/routing configuration. The
actual shell/runtime remains under test, including its labelled sample state.
The default browser-check scope uses the fully composed host instead.
"""
import argparse
from pathlib import Path
import shutil
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from server.app import App, create_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--normal', action='store_true', help='Unconfigured shell without business modules')
    parser.add_argument('--port', type=int, default=18264)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='i0-shell-prototype-', dir='/tmp') as directory:
        root = Path(directory)
        shutil.copyfile(ROOT/'index.html', root/'index.html')
        shutil.copytree(ROOT/'web', root/'web')
        (root/'web/shell/feature-registry.generated.js').write_text('export const featureEntries = [];\n')
        # Route legacy sample actions back to the original shell switch.
        # No U02/U04/U23 adapter is claimed in this explicitly separate scope.
        routing = root/'web/shell/action-map.js'
        if not args.normal:
            routing.write_text(re.sub(r'"U[0-9]+"', '"I0"', routing.read_text()))
        server = create_server(App(root, fixture=not args.normal), args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == '__main__':
    main()
