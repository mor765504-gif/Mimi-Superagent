"""Bounded local combined-host/browser proof. No real credentials/provider.

Preserves state, logs, native source copy, incognito profiles and all failures.
Uses U10's actual client/mirror against mock HTTP + a synthetic account/key.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

ROOT = Path(__file__).resolve().parents[3]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', required=True, type=Path)
    p.add_argument('--u10-source', required=True, type=Path)
    p.add_argument('--native-original', required=True, type=Path)
    p.add_argument('--generic-materials', action='store_true', help='Check ASR with the shared generic materials policy enabled')
    p.add_argument('--outcomes', nargs='+', choices=('completed','unknown','denied'), default=['completed','unknown','denied'])
    args = p.parse_args()
    output = args.output.resolve(); output.mkdir(parents=True, exist_ok=False)
    state_parent = Path(tempfile.mkdtemp(prefix='u26-a13-', dir='/tmp')).resolve()
    native = state_parent/'native-source'
    shutil.copytree(args.native_original.resolve(), native, ignore=shutil.ignore_patterns('__pycache__', '.git'))
    (native/'.ui26-isolated-native').write_text('c07501ec411b5364e5b12b7258c25a6a4c758545\n')
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as wav:
        wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b'\x00\x01'*36064)
    audio_file = state_parent/'FAKE-synthetic-2.254.wav'; audio_file.write_bytes(audio.getvalue())
    env = {k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR','CHROME_BIN') if k in os.environ}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    results = []
    for outcome in args.outcomes:
        if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
        state = state_parent/outcome
        evidence = output/outcome; evidence.mkdir()
        reader, writer = os.pipe()
        command = [sys.executable, '-s', str(ROOT/'tools/run-ui26-model.py'), '--python', sys.executable,
            '--backend', str(ROOT/'.local/backend'), '--native', str(native), '--state-root', str(state),
            '--fake-model', '--fake-asr', '--asr-source-root', str(args.u10_source.resolve()),
            '--asr-fixture', outcome, '--session-token-output-fd', str(writer), '--port', '18265']
        if args.generic_materials:command.append('--generic-materials')
        with (evidence/'host.log').open('wb') as host_log:
            host = subprocess.Popen(command, cwd=ROOT, env=env, pass_fds=(writer,), stdout=host_log, stderr=host_log)
            os.close(writer)
            try:
                deadline = time.monotonic()+90
                while True:
                    if host.poll() is not None:raise RuntimeError('host_start_failed:'+outcome)
                    try:
                        with urllib.request.urlopen('http://127.0.0.1:18265/api/health',timeout=1) as response:
                            if response.status==200:break
                    except (OSError, TimeoutError):pass
                    if time.monotonic()>deadline:raise RuntimeError('host_start_timeout')
                    time.sleep(.1)
                browser = ['node', 'tools/tests/native/asr-browser.mjs', '--external-base-url', 'http://127.0.0.1:18265/',
                    '--token-input-fd', str(reader), '--audio', str(audio_file), '--submit-once',
                    '--remote-ui-input', subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()+'+working-a14' if args.generic_materials else '4ad8b04c944545f835eb7ce53178258bdbbc9eb2+working-a13',
                    '--remote-backend-input', '9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146', '--expect-fixture', outcome]
                with (evidence/'browser.log').open('wb') as browser_log:
                    result = subprocess.run(browser,cwd=ROOT,env=dict(env,UI26_EVIDENCE_DIR=str(evidence)),
                        pass_fds=(reader,),stdout=browser_log,stderr=browser_log,timeout=240)
            finally:
                os.close(reader)
                if host.poll() is None:host.send_signal(signal.SIGINT)
                try:host.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    host.terminate();host.wait(timeout=10)
        token_files = list(state.rglob('browser-session-token'))
        assert not token_files, 'UI token must stay FD-only in this exercise'
        leaf = json.loads((state/'asr-leaf-report.json').read_text())
        assert leaf['native_messages']==0 and leaf['native_agent_constructions']==0
        assert leaf['fixture_counts']['transport_calls']==(0 if outcome=='denied' else 1)
        assert leaf['fixture_counts']['key_calls']==(0 if outcome=='denied' else 1)
        assert 'FAKE-prior-attempt' not in leaf['journal_attempts']
        # Only local fake key is scanned; no actual binding/credentials are read.
        assert all(b'FAKE-ASR-TEST-KEY' not in file.read_bytes() for file in state.rglob('*') if file.is_file())
        entry = dict(outcome=outcome,browser_exit=result.returncode,host_exit=host.returncode,
                     state=str(state),command=command,browser_command=browser,leaf=leaf)
        results.append(entry)
        (output/'local-result.json').write_text(json.dumps(dict(boundary='LOCAL_FAKE_TRANSPORT_KEY_ACCOUNT_AUDIO',
            state_parent=str(state_parent),results=results),indent=2)+'\n')
        if result.returncode:raise RuntimeError('browser_failed:'+outcome)
    print(json.dumps(dict(status='PASS',outcomes=[r['outcome'] for r in results],evidence=str(output))))


if __name__=='__main__':main()
