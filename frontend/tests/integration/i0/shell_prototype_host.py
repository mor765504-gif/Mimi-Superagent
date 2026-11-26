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
    parser.add_argument(
        '--with-rebuild-css',
        action='store_true',
        help='Inject /web/styles/mimi-rebuild.css in the temporary copy when index.html has not wired it yet',
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='i0-shell-prototype-', dir='/tmp') as directory:
        root = Path(directory)
        shutil.copyfile(ROOT/'index.html', root/'index.html')
        shutil.copytree(ROOT/'web', root/'web')
        if args.with_rebuild_css:
            index_path = root/'index.html'
            html = index_path.read_text()
            link_tag = '<link rel="stylesheet" href="/web/styles/mimi-rebuild.css">'
            if link_tag not in html:
                html = html.replace('</head>', f'{link_tag}\n</head>', 1)
                index_path.write_text(html)
        (root/'web/shell/feature-registry.generated.js').write_text(
            'export const featureEntries = [];\nexport const bootstrap = [];\n'
        )
        # Route legacy sample actions back to the original shell switch.
        # No U02/U04/U23 adapter is claimed in this explicitly separate scope.
        routing = root/'web/shell/action-map.js'
        if not args.normal:
            text = re.sub(r'"U[0-9]+"', '"I0"', routing.read_text())
            if '"chat:restore-selection"' not in text:
                text = text.replace('"chat:send":', '"chat:restore-selection": "I0",\n  "chat:send":', 1)
            routing.write_text(text)
        server = create_server(App(root, fixture=not args.normal), args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == '__main__':
    main()
