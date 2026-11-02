"""One final preservation/evidence audit; no additional product scenarios."""
import hashlib
import json
from pathlib import Path
import socket

ROOT = Path(__file__).resolve().parents[3]
OWN = ROOT / 'tests/features/attachments'
OUT = OWN / 'evidence/attempt5'
assert not Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists(), 'STOP_REQUESTED'
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
prior = json.loads((OUT/'prior-a4-sha256.json').read_text())
for relative, expected in prior.items():
    assert digest(ROOT/relative) == expected, relative
fixed = json.loads((OUT/'fixed-inputs.json').read_text())
for name, expected in fixed['harness'].items():
    assert digest(OWN/name) == expected, name
assert digest(ROOT/fixed['identity_source']) == fixed['identity_source_sha256']
report = json.loads((OUT/'browser-links-rc-a10-a5-normal-report.json').read_text())
old = json.loads((OWN/'evidence/attempt4/browser-links-rc-a10-recorded-source-report.json').read_text())
assert report['status'] == 'PASS'
assert len(report['checks']) == 9 and all(c['status']=='PASS' for c in report['checks'])
assert report['boot']['fixture'] is False and report['boot']['threads'] == {}
assert len(report['boot']['mounted']) == len(set(report['boot']['mounted'])) == 25
assert report['failedMounts'] == report['gateFailures'] == report['exceptions'] == []
assert report['hostEvidence']['bootstrap']['app_fixture'] is False
assert report['hostEvidence']['schema_initialization'] == old['hostEvidence']['schema_initialization']
assert report['hostEvidence']['fixture_inputs'] == old['hostEvidence']['fixture_inputs']
assert report['served'] == old['served'], 'Served candidate bytes changed between a4/a5'
assert report['hostEvidence']['sources'] == old['hostEvidence']['sources'], 'Imported candidate modules changed'
# The only console errors are the two deliberately dropped responses.
assert len(report['consoleErrors']) == 2
assert [e['action'] for e in report['errors']] == ['attachment-link-apply','attachment-link-dismiss']
assert all(e['message']=='Failed to fetch' for e in report['errors'])
external = [url for url in report['browserRequests'] if isinstance(url,str)
            and url.startswith(('http:','https:')) and not url.startswith('http://127.0.0.1:18390/')]
assert external == [], external
ports = {}
for port in [18390,18391,18399]:
    with socket.socket() as connection:
        connection.settimeout(.5)
        ports[port] = connection.connect_ex(('127.0.0.1',port))
        assert ports[port] != 0, port
result = dict(status='PASS', stage='evidence_audit_not_acceptance',
    prior_a4_files_preserved=len(prior), fixed_harness_files=len(fixed['harness']),
    same_a4_a5_served_sources=len(report['served']), same_imported_sources=len(report['hostEvidence']['sources']),
    source_identity_check='Compare already-recorded a4/a5 source maps; no extra archive hash loop',
    same_fixture_inputs=True, same_registered_migration=True,
    mounted_count=25, startup_checks='2 PASS', original_link_checks='7 PASS',
    external_page_requests=external, port_connect_ex=ports, stop_requested=False,
    scope_review='Full three-file harness diff reviewed once: candidate-only fixture flag and additive evidence; assertions/scenarios/controls unchanged.',
    visual_review='Both fresh pre-click screenshots inspected: apply/dismiss visible and within viewport, details scrollable. Existing unavailable-route toast remains; isolated source/provider/senders are fixtures.')
with (OUT/'final-audit.json').open('x') as stream:
    json.dump(result,stream,indent=2); stream.write('\n')
print(json.dumps(result,indent=2))
