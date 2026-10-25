"""Disposable actual I0 assembly + U12/Core. Source/channel transports are fixtures."""
from pathlib import Path
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
ROOT = Path(__file__).resolve().parents[3]
I0 = ROOT.parent/'I0'
sys.path[:0] = [str(ROOT), str(I0), str(ROOT/'.local/backend'), str(ROOT/'.local/backend/core')]
from server.app import App, create_server
from server.features.notifications.feature import register
spec = importlib.util.spec_from_file_location('u12_fixtures',ROOT/'.local/backend/core/tests/test_ui26_notifications.py')
fixtures = importlib.util.module_from_spec(spec); spec.loader.exec_module(fixtures)

def main():
    setup = fixtures.NotificationTests(); setup.setUp()
    try:
        with tempfile.TemporaryDirectory(prefix='u12-assembly-') as directory:
            root = Path(directory)
            shutil.copy2(I0/'index.html', root/'index.html')
            shutil.copytree(I0/'web',root/'web',ignore=shutil.ignore_patterns('features'))
            shutil.copytree(ROOT/'web/features/notifications',root/'web/features/notifications')
            (root/'docs/worklines').mkdir(parents=True)
            shutil.copy2(I0/'docs/worklines/index.json',root/'docs/worklines/index.json')
            subprocess.run(['node','--input-type=module','-e',
                'import {buildRegistry} from "./tools/build-feature-registry.mjs"; await buildRegistry(process.argv[1]);',str(root)], cwd=I0,check=True)
            app = App(root=root,fixture=True,services={'notifications':setup.service})
            app.set_auth_provider(lambda request: setup.auth)
            register(app); app.features.append('notifications')
            server = create_server(app,18420)
            print('U12 fixture assembly listening 18420; all data disposable; no remote send',flush=True)
            try: server.serve_forever()
            except KeyboardInterrupt: pass
            finally: server.server_close()
    finally: setup.doCleanups()

if __name__ == '__main__': main()
