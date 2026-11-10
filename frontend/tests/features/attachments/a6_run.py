"""Bounded local runner, preserving failed state; cross-machine runs belong to C0."""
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


def stop_check():
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists(): raise RuntimeError('STOP_REQUESTED')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--candidate',type=Path,required=True);p.add_argument('--backend',type=Path,required=True)
    p.add_argument('--native-original',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--fake-model',action='store_true');p.add_argument('--model');p.add_argument('--provider');p.add_argument('--base-url')
    p.add_argument('--credential-fd',type=int);p.add_argument('--context-length',type=int)
    p.add_argument('--c0-real-source',action='store_true');p.add_argument('--source-url')
    p.add_argument('--links-only',action='store_true')
    p.add_argument('--local-links',action='store_true')
    p.add_argument('--dependency-root',type=Path)
    a=p.parse_args();stop_check()
    if a.c0_real_source != bool(a.source_url):p.error('C0 real source requires explicit supported URL')
    if a.fake_model and any((a.model,a.provider,a.base_url,a.credential_fd is not None)):p.error('fake model has no provider override')
    if not a.fake_model and not all((a.model,a.provider,a.base_url,a.credential_fd is not None,a.context_length and a.context_length>=64000)):
        p.error('trusted model fields and separate credential FD required')
    out=a.output.resolve();out.mkdir(exist_ok=False,parents=True)
    for port in (18265,18266,18391):
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',port))==0: raise RuntimeError('port in use: '+str(port))
    scratch=Path(tempfile.mkdtemp(prefix='u09-a6-',dir='/tmp')).resolve()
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
    command=[sys.executable,'-s',str(HERE/'a6_host.py'),'--candidate',str(a.candidate.resolve()),'--backend',str(a.backend.resolve()),
        '--native',str(native),'--state-root',str(scratch/'state'),'--token-output-fd',str(writer)]
    if a.fake_model:command+=['--fake-model']
    else:
        if a.credential_fd is None:p.error('explicit model credential FD required')
        command+=['--model',a.model,'--provider',a.provider,'--base-url',a.base_url,'--credential-fd',str(a.credential_fd),'--context-length',str(a.context_length)]
    if a.c0_real_source: command+=['--c0-real-source','--source-url',a.source_url]
    if a.local_links: command+=['--local-links']
    if a.dependency_root: command+=['--dependency-root',str(a.dependency_root.resolve())]
    info=dict(state_parent=str(scratch),command=command,fixture_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (text,image)},
        runner_command=[sys.executable,*sys.argv],
        candidate=str(a.candidate.resolve()),backend=str(a.backend.resolve()),native_original=str(a.native_original.resolve()),
        model_boundary='EXPLICIT_FAKE_MODEL_HTTP' if a.fake_model else 'C0_SELECTED_MODEL_FD',
        source_boundary='REAL_IANA_C1' if a.local_links else ('C0_REAL_SECURE_FETCHER' if a.c0_real_source else 'CONTROLLED_PUBLIC_FETCH_TRANSPORT_FIXTURE'),delivery='NOT_RUN/needs_authorization')
    browser=None;host=None;result=None
    try:
        host_log=(out/'host.log').open('wb')
        host=subprocess.Popen(command,cwd=a.candidate,env=env,pass_fds=(writer,) if a.fake_model else (writer,a.credential_fd),stdout=host_log,stderr=host_log)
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
        browser_command=['node',str(HERE/'a6_browser.mjs'),str(out),str(reader),str(text),str(image)]
        if a.links_only:browser_command+=['--links-only']
        if a.local_links:browser_command+=['--local-links']
        info['browser_command']=browser_command
        with (out/'browser.log').open('wb') as log:
            result=subprocess.run(browser_command,env=env,pass_fds=(reader,),stdout=log,stderr=log,timeout=240)
        info['browser_exit']=result.returncode
    finally:
        os.close(reader)
        for child in (browser,host):
            if child and child.poll() is None:
                child.send_signal(signal.SIGTERM if child is browser else signal.SIGINT)
                try:child.wait(30)
                except subprocess.TimeoutExpired:child.terminate();child.wait(10)
        info['host_exit']=host.returncode if host else None
        for name in ('native-observation.json','runtime-sources.json','link-error.txt','local-cleanup.json'):
            source=scratch/'state'/name
            if source.exists():shutil.copyfile(source,out/name)
        (out/'command.json').write_text(json.dumps(info,indent=2)+'\n')
    stop_check()
    print(json.dumps(info))
    raise SystemExit(result.returncode if result else 2)


if __name__=='__main__': main()
