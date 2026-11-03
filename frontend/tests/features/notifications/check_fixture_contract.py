"""Offline HTTP contract smoke; owns one fixture host, never launches Chrome."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import Request, urlopen

FRONTEND = Path(__file__).resolve().parents[3]
BASE = 'http://127.0.0.1:18420'


def get(path):
    with urlopen(BASE + path, timeout=2) as response:
        return json.load(response)


def post(path, body):
    request = Request(BASE + path, data=json.dumps(body).encode(),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=2) as response:
        return json.load(response)


def main():
    stop = Path.home()/'.control-plane/failover/STOP_REQUESTED'
    if stop.exists():
        raise RuntimeError('STOP_REQUESTED')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 18420))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    child = subprocess.Popen([sys.executable, '-B', str(Path(__file__).with_name('serve_fixture.py'))],
                             cwd=FRONTEND, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(150):
            if stop.exists():
                raise RuntimeError('STOP_REQUESTED')
            if child.poll() is not None:
                raise RuntimeError(child.stdout.read())
            try:
                get('/api/health')
                break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('fixture startup timeout')
        history = get('/api/features/target_role/sessions/session-a/messages')
        assert history['data'][0]['id'] == 'message-a'
        assert get('/api/features/target_role/sessions')['data'][0]['id'] == 'session-a'
        assert get('/api/features/target_role/targets')['seats'] == []
        for asset in ('/', '/web/features/target_role/feature.js',
                      '/web/shared/chat/session.js', '/web/features/notifications/feature.js'):
            with urlopen(BASE + asset) as response:
                assert response.status == 200
        initial = get('/api/features/notifications/test-evidence')
        assert initial['items'] == [] and initial['queue'] == []
        payload = dict(reference=dict(session_id='session-a', message_id='message-a'),
                       channel_id='private', action='notify', dedupe_key='contract-message')
        item = post('/api/features/notifications/send', payload)['item']
        assert item['status'] == 'queued' and item['delivered'] is False
        read = post('/api/features/notifications/items/' + item['notification_id'] + '/read', {})['item']
        assert read['read_at']
        assert post('/api/features/notifications/send', payload)['item']['outbox_id'] == item['outbox_id']
        evidence = get('/api/features/notifications/test-evidence')
        assert len(evidence['queue']) == 1
        envelope, row = evidence['queue'][0], evidence['reservations'][0]
        assert envelope['id'] == row['outbox_id'] == item['outbox_id']
        assert envelope['dedupe_key'] == row['outbox_key']
        assert json.loads(row['reference']) == item['reference']
        assert envelope['body']['content'] == history['data'][0]['content']
        assert evidence['items'][0]['read_at'] == read['read_at']
        print('PASS: host/assets, authorized native history, zero initial queue, explicit queued/not delivered, read persistence, dedup, Core/source/outbox identity')
    finally:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        print('Owned host cleanup exit:', child.returncode)


if __name__ == '__main__':
    main()
