"""I0 shared-launcher native attachment proof; preserves failures/state.

Reuses U09 a6 browser assertions; no signed-source transport or owner DI host.
Only the existing loopback ModelLeaf is used. C0 owns cross-machine execution.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]


def stop_check():
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists(): raise RuntimeError('STOP_REQUESTED')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--candidate',type=Path,required=True);p.add_argument('--backend',type=Path,required=True)
    p.add_argument('--native-original',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--fake-asr',action='store_true',help='Also retain the existing synthetic ASR authority/MM guard')
    a=p.parse_args();stop_check()
    if a.candidate.resolve()!=ROOT: p.error('candidate must be this assembled source root')
    out=a.output.resolve();out.mkdir(exist_ok=False,parents=True)
    for port in (18265,18391):
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',port))==0: raise RuntimeError('port in use: '+str(port))
    scratch=Path(tempfile.mkdtemp(prefix='i0-a14-materials-',dir='/tmp')).resolve()
    native=scratch/'native-source'
    shutil.copytree(a.native_original.resolve(),native,ignore=shutil.ignore_patterns('.git','__pycache__'))
    (native/'.ui26-isolated-native').write_text('c07501ec411b5364e5b12b7258c25a6a4c758545\n')
    text=scratch/'synthetic.txt';text.write_bytes(b'U09 a6 authored synthetic text fixture.\n')
    # Existing authored U09 image fixture; no user files or external image.
    import struct,zlib
    def chunk(kind,body):
        return struct.pack('!I',len(body))+kind+body+struct.pack('!I',zlib.crc32(kind+body)&0xffffffff)
    image=scratch/'synthetic.png';image.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!IIBBBBB',2,2,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0\xff\0\0\0\xff\0\0\0\0\xff\xff\xff\xff'))+chunk(b'IEND',b''))
    env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR','CHROME_BIN') if k in os.environ}
    env['PYTHONDONTWRITEBYTECODE']='1'
    reader,writer=os.pipe()
    command=[sys.executable,'-s',str(ROOT/'tools/run-ui26-model.py'),'--python',sys.executable,
        '--backend',str(a.backend.resolve()),'--native',str(native),'--state-root',str(scratch/'state'),
        '--session-token-output-fd',str(writer),'--fake-model','--generic-materials']
    if a.fake_asr: command.append('--fake-asr')
    info=dict(state_parent=str(scratch),command=command,
        fixture_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (text,image)},
        runner_command=[sys.executable,*sys.argv],candidate=str(ROOT),backend=str(a.backend.resolve()),
        native_original=str(a.native_original.resolve()),model_boundary='EXPLICIT_FAKE_MODEL_HTTP',
        ui_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        backend_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=a.backend,text=True).strip())
    browser=None;host=None;result=None
    try:
        host_log=(out/'host.log').open('wb')
        host=subprocess.Popen(command,cwd=a.candidate,env=env,pass_fds=(writer,),stdout=host_log,stderr=host_log)
        os.close(writer)
        deadline=time.monotonic()+90
        while True:
            stop_check()
            if host.poll() is not None:raise RuntimeError('host start failed')
            try:
                with urllib.request.urlopen('http://127.0.0.1:18265/api/health',timeout=1) as r:
                    if r.status==200:break
            except OSError:pass
            if time.monotonic()>deadline:raise RuntimeError('host start timed out')
            time.sleep(.1)
        browser_log=(out/'chrome.log').open('wb')
        browser=subprocess.Popen([os.environ.get('CHROME_BIN','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
            '--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update',
            '--disable-sync','--disable-extensions','--disable-features=MediaRouter,OptimizationHints','--metrics-recording-only',
            '--password-store=basic','--use-mock-keychain','--remote-debugging-port=18391','--user-data-dir='+str(scratch/'chrome'),
            '--proxy-server=http://127.0.0.1:18399','--proxy-bypass-list=127.0.0.1;localhost','about:blank'],env=env,stdout=browser_log,stderr=browser_log)
        deadline=time.monotonic()+30
        while True:
            try:
                with urllib.request.urlopen('http://127.0.0.1:18391/json/version',timeout=1):break
            except OSError:pass
            if browser.poll() is not None or time.monotonic()>deadline:raise RuntimeError('chrome unavailable')
            time.sleep(.1)
        browser_command=['node',str(HERE/'materials-browser.mjs'),str(out),str(reader),str(text),str(image),'--model-mode','EXPLICIT_FAKE_MODEL_HTTP']
        info['browser_command']=browser_command
        with (out/'browser.log').open('wb') as log:
            result=subprocess.run(browser_command,env=env,pass_fds=(reader,),stdout=log,stderr=log,timeout=420)
        info['browser_exit']=result.returncode
    finally:
        os.close(reader)
        for child in (browser,host):
            if child and child.poll() is None:
                child.send_signal(signal.SIGTERM if child is browser else signal.SIGINT)
                try:child.wait(30)
                except subprocess.TimeoutExpired:child.terminate();child.wait(10)
        info['host_exit']=host.returncode if host else None
        for name in ('materials-observation.json','materials-runtime-sources.json'):
            source=scratch/'state'/name
            if source.exists():shutil.copyfile(source,out/name)
        (out/'command.json').write_text(json.dumps(info,indent=2)+'\n')
    stop_check()
    # All original controls and cold-reload presentation assertions must pass.
    # Prior failed runs remain intact at their original paths.
    observation=json.loads((out/'materials-observation.json').read_text())
    assert observation['same_core_store'] and observation['reader_type']=='HermesMessageReader'
    assert observation['allowed_mimes']==(['audio/wav','image/png','text/plain'] if a.fake_asr else ['image/png','text/plain'])
    if a.fake_asr:
        assert observation['same_asr_mm_guard'] and observation['same_asr_request_authority']
    assert observation['model_calls']==1 and len(observation['agents'])==1
    assert all(row['session_id']=='session-a' for row in observation['all_message_rows'])
    assert [row['role'] for row in observation['all_message_rows']]==['user','assistant']
    assert not (scratch/'state/browser-session-token').exists(),'FD-only token required'
    print(json.dumps(info))
    raise SystemExit(result.returncode if result else 2)


if __name__=='__main__': main()
