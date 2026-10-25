"""Run only assigned U18 loopback ports with disposable Chrome profile/Store.
No shared browser, credentials, external provider, or production service.
"""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import urllib.request
from application_smoke import RedoTests, browser_root, app_for, create_server

ROOT=Path(__file__).resolve().parents[3]
EVIDENCE=ROOT/'tests/features/workshop_redo/evidence'
case=RedoTests('test_changed_spec_creates_new_task_and_preserves_source')
case.setUp()
server=chrome=None
try:
    case.launch()
    with tempfile.TemporaryDirectory(prefix='u18-a2-cdp-',dir='/tmp') as temporary:
        root=Path(temporary)/'site'
        root.mkdir()
        browser_root(root)
        server=create_server(app_for(case,root),18480)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        with (EVIDENCE/'a2-chrome.log').open('w') as log:
            chrome=subprocess.Popen(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                '--headless=new','--no-sandbox','--remote-debugging-address=127.0.0.1','--remote-debugging-port=18489',
                '--user-data-dir='+str(Path(temporary)/'profile'),'--no-first-run','--no-default-browser-check',
                '--disable-background-networking','--disable-sync','--disable-component-update','--disable-extensions',
                '--disable-breakpad','--disable-domain-reliability','--no-proxy-server',
                '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','about:blank'],stdout=log,stderr=log)
            for _ in range(100):
                try:
                    urllib.request.urlopen('http://127.0.0.1:18489/json/version',timeout=.2).close()
                    break
                except OSError:
                    time.sleep(.1)
            result=subprocess.run(['node',str(ROOT/'tests/features/workshop_redo/browser-a2.mjs')],timeout=100)
            chrome.wait(timeout=10)
            if result.returncode:
                raise RuntimeError(f'CDP check exited {result.returncode}')
        # Copy actual durable files before the disposable backend is torn down.
        snapshot=case.host.tasks(case.identity)
        retained=[]
        for attempt in snapshot['attempts']:
            for ref in attempt['result_refs']:
                source=Path(ref)
                if source.is_file():
                    target=EVIDENCE/('a2-retained-'+attempt['attempt_id']+'-'+source.name)
                    target.write_bytes(source.read_bytes())
                    retained.append({'attempt_id':attempt['attempt_id'],'source_ref':ref,'copy':target.name})
        (EVIDENCE/'a2-retained-manifest.json').write_text(json.dumps(retained,indent=2))
finally:
    if chrome and chrome.poll() is None:
        chrome.terminate()
        chrome.wait(timeout=10)
    if server:
        server.shutdown()
        server.server_close()
    case.tearDown()
