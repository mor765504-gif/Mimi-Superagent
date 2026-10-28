"""D03 actual local vertical. Run with D03_BACKEND_ROOT and D03_UI_ROOT explicitly set."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil
import time
import urllib.request

ui = Path(os.environ.get('D03_UI_ROOT', '')).resolve()
backend = Path(os.environ.get('D03_BACKEND_ROOT', '')).resolve()
if not os.environ.get('D03_UI_ROOT') or not (ui/'server/app.py').is_file():
    raise SystemExit('D03_UI_ROOT must point to the UI source root')
if not os.environ.get('D03_BACKEND_ROOT') or not (backend/'core/assisthub_core/server.py').is_file():
    raise SystemExit('D03_BACKEND_ROOT must point to the paired backend source root')
sys.path[:0] = [str(ui), str(backend), str(backend/'core')]
spec = importlib.util.spec_from_file_location('fixture', ui/'tests/integration/fixtures/d03_fixture_server.py')
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
chrome_bin = os.environ.get('CHROME_BIN', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
with tempfile.TemporaryDirectory(prefix='d03-vertical-') as directory:
    state=Path(directory); fixture=None; chrome=None
    try:
        fixture=module.Fixture(state)
        http_port=fixture.http.server_port
        with urllib.request.urlopen(f'http://127.0.0.1:{http_port}/api/features/enterprise_access/context') as response:
            access=json.load(response)
        print('ACTUAL_CORE_ACCESS',json.dumps(access,sort_keys=True),flush=True)
        if access.get('capabilities',{}).get('finance') != 'available' or access.get('capabilities',{}).get('meetings') != 'available' or not isinstance(access.get('operations'),dict):
            raise RuntimeError('actual integrated Core/access operation states not ready; no synthetic capability substitution')
        for operation in ('get_minutes', 'confirm_action', 'receipt', 'receipt_by_key'):
            assert access['operations'].get(operation) == 'available', (operation, access['operations'])
        req=urllib.request.Request(f'http://127.0.0.1:{http_port}/api/features/enterprise_meetings/save',data=json.dumps({'transcript_id':'t','expected_revision':0,'segments':[{'text':'synthetic source','start_ms':0,'end_ms':12}]}).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req) as response: assert json.load(response)['payload']['revision']==1
        chrome_log=(state/'chrome.log').open('w')
        chrome=subprocess.Popen([chrome_bin,'--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only','--password-store=basic','--use-mock-keychain','--no-proxy-server','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0','--user-data-dir='+str(state/'profile'),f'http://127.0.0.1:{http_port}/'],stdout=chrome_log,stderr=chrome_log)
        portfile=state/'profile/DevToolsActivePort'
        for _ in range(200):
            if portfile.is_file(): break
            if chrome.poll() is not None: raise RuntimeError('isolated Chrome exited before DevTools startup')
            time.sleep(.05)
        if not portfile.is_file(): raise RuntimeError('isolated Chrome DevTools startup timeout')
        cdp_port=int(portfile.read_text().splitlines()[0])
        observer=ui/'tests/integration/fixtures/d03_browser_cdp.mjs'
        result=subprocess.run(['node',str(observer),str(cdp_port),str(state),str(http_port)],capture_output=True,text=True,timeout=90)
        print(result.stdout, end=''); print(result.stderr, end='',file=sys.stderr)
        if result.returncode: raise RuntimeError('existing Chrome observer failed')
        browser_result=json.loads((state/'browser-composition-result.json').read_text())
        assert browser_result['status'] == 'PASS', browser_result
        assert fixture.checkpoints == [{'name':'before','tasks':0}, {'name':'after-confirm','tasks':1}, {'name':'unknown','tasks':1}, {'name':'recovered','tasks':1}], fixture.checkpoints
        with fixture.core.store._lock:
            assert fixture.core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
            assert fixture.core.store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0] == 1
            import sqlite3
            backup=sqlite3.connect(state/'core-evidence.sqlite')
            fixture.core.store.conn.backup(backup); backup.close()
        (state/'checkpoints.json').write_text(json.dumps(fixture.checkpoints,indent=2)+'\n')
        print('PASS real SQLite task counts and one intent:', fixture.checkpoints, flush=True)

    finally:
        try:
            if chrome is not None:
                try: chrome.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    chrome.terminate()
                    try: chrome.wait(timeout=5)
                    except subprocess.TimeoutExpired: chrome.kill(); chrome.wait(timeout=5)
        finally:
            if fixture is not None: fixture.close()
        if 'chrome_log' in locals(): chrome_log.close()
        if os.environ.get('D03_EVIDENCE_DIR'):
            dest=Path(os.environ['D03_EVIDENCE_DIR']); dest.mkdir(parents=True,exist_ok=True)
            for name in ('chrome.log','browser-composition-dom.html','browser-composition-result.json','browser-composition.png','core-evidence.sqlite','checkpoints.json'):
                if (state/name).is_file(): shutil.copy2(state/name,dest/name)
