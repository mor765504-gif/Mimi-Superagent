"""Loopback smoke against serve_fixture.py. External producers remain fixtures."""
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = 'http://127.0.0.1:18370'

def request(path, body=None):
    req = Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                  headers={'Content-Type': 'application/json', 'X-Owner': 'forged-browser-owner'})
    try:
        with urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except HTTPError as response:
        return response.code, json.load(response)

status, data = request('/api/features/connections/sources')
assert status == 200
assert data['identity']['principal'] == 'alice'
assert len(data['sources']) == 5
# Browser already connected/disabled every source. This is real Core readback.
assert all(row['version'] == 2 and row['enabled'] is False for row in data['sources']), data
payload = dict(source='zotero', operation='connect', expected_version=2,
               request_key='http-forged-owner', principal='mallory')
status, denial = request('/api/features/connections/action', payload)
assert status == 400 and denial['error']['code'] == 'action_fields_invalid', denial
Path(__file__).with_name('browser-readback.json').write_text(json.dumps({
    'evidence_level': 'real_I0_Core_application_with_external_fixtures',
    'browser_actions': 'five connect then five disconnect clicks observed via CUA',
    'readback': data, 'forged_owner_denial': denial}, ensure_ascii=False, indent=2))
print('PASS HTTP source readback: 5 sources disabled at version 2; forged principal rejected 400')
