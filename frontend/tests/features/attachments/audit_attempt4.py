"""Verify recorded source identities, original evidence and owned local cleanup."""
import hashlib
import json
from pathlib import Path
import socket
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/attachments/evidence/attempt4'
stop=Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
assert not stop.exists(),'STOP_REQUESTED'
hash_file=lambda file:hashlib.sha256(file.read_bytes()).hexdigest()
prior=json.loads((OUT/'prior-evidence-sha256.json').read_text())
for file,value in prior.items():
    assert hash_file(ROOT/file)==value,file
fixed=json.loads((OUT/'fixed-inputs.json').read_text())
for file,value in fixed['harness'].items():
    assert hash_file(ROOT/'tests/features/attachments'/file)==value,file
assert hash_file(ROOT/fixed['candidate_identity_source'])==fixed['inputs_sha256']
report=json.loads((OUT/'browser-links-rc-a10-recorded-source-report.json').read_text())
for name,row in report['hostEvidence']['sources'].items():
    assert hash_file(Path(row['path']))==row['sha256'],name
for url,value in report['served'].items():
    file=Path(report['selection']['candidateRoot'])/('index.html' if url=='/' else url.lstrip('/'))
    assert hash_file(file)==value,url
ports={}
for port in [18390,18391,18399]:
    with socket.socket() as connection:
        connection.settimeout(.5)
        ports[port]=connection.connect_ex(('127.0.0.1',port))
        assert ports[port]!=0,'Owned port still listening '+str(port)
external=[url for url in report['browserRequests'] if isinstance(url,str) and url.startswith(('http:','https:')) and not url.startswith('http://127.0.0.1:18390/')]
assert external==[],external
result=dict(status='PASS',preserved_prior_files=len(prior),matched_harness_files=len(fixed['harness']),
            matched_import_sources=len(report['hostEvidence']['sources']),matched_served_sources=len(report['served']),
            port_connect_ex=ports,external_page_requests=external,stop_requested=False,
            visual_review='Final pre-click apply screenshot and local-only pre-click dismiss screenshot inspected; readable controls, scrollable details, native actions exercised. Existing unrelated unavailable-route toast remains visible.')
with (OUT/'final-audit.json').open('x') as stream:
    json.dump(result,stream,indent=2);stream.write('\n')
print(json.dumps(result,indent=2))
