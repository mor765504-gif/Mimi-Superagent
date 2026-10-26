"""Record fixed replay inputs and corroborate a4's exact existing failure stack."""
import difflib
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OWN = ROOT / 'tests/features/attachments'
OUT = OWN / 'evidence/attempt5'
CANDIDATE = ROOT / '.local/rc-a10/I0'
assert not Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists(), 'STOP_REQUESTED'
digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
names = ['isolated_host.py', 'isolated_links_host.py', 'browser-links-check.mjs']
changes = ''.join(''.join(difflib.unified_diff(
    (OUT/'before'/name).read_text().splitlines(True), (OWN/name).read_text().splitlines(True),
    fromfile='a4/'+name, tofile='a5/'+name)) for name in names)
with (OUT/'harness-change.diff').open('x') as stream:
    stream.write(changes)
old = json.loads((OWN/'evidence/attempt4/browser-links-rc-a10-recorded-source-report.json').read_text())
stacks = [arg['description'] for row in old['consoleErrors'] for arg in row
          if arg.get('subtype') == 'error']
assert len(stacks) == 2 and all('prototype.js:643:151' in stack for stack in stacks)
def excerpt(relative, first, last):
    p = CANDIDATE / relative
    return dict(path=str(p), sha256=digest(p), first=first, last=last,
                text='\n'.join(p.read_text().splitlines()[first-1:last]))
cause = dict(
    evidence_level='preserved exact a4 browser stack plus direct producer source corroboration',
    old_report='tests/features/attachments/evidence/attempt4/browser-links-rc-a10-recorded-source-report.json',
    stacks=stacks,
    conclusion="The exact failing expression is f.id in m.links rendering, not a speaker's b.id. Fixture bootstrap inserts a mimi message with links:['f1']; U06 discards sample FEED even in fixture mode. Later U18/U22 refresh reaches the retained sample message and missing feed reference. Normal bootstrap clears THREADS and other demo domain records, using I0's fixture=False mode.",
    limitation='a4 did not capture runtime THREADS/FEED at the exception; the state chain is source-corroborated, not a new paused-debugger observation.',
    producers=[excerpt('web/shell/prototype.js', 633, 645),
               excerpt('web/shell/prototype.js', 882, 895),
               excerpt('web/shell/prototype.js', 899, 916),
               excerpt('web/features/mimi_feed_source/feature.js', 120, 130),
               excerpt('web/features/workshop_redo/feature.js', 50, 68),
               excerpt('web/features/routines_guard/feature.js', 26, 49),
               excerpt('server/shared/ui26_host.py', 22, 32),
               excerpt('server/app.py', 95, 108)])
with (OUT/'startup-cause.json').open('x') as stream:
    json.dump(cause, stream, indent=2); stream.write('\n')
fixed = dict(package='U09', attempt=5,
    operator_baselines=dict(lab='ab3660746b9d4d3b31382a09038d2444dd022b17',backend='d77f3da6a0187a3f7c14cc515b23e3587f74f4ca'),
    archive=json.loads((ROOT/'.local/rc-a10/inputs.json').read_text()),
    identity_source='.local/rc-a10/inputs.json', identity_source_sha256=digest(ROOT/'.local/rc-a10/inputs.json'),
    candidate_root=str(CANDIDATE), backend_root=str(CANDIDATE/'.local/backend'),
    harness={name:digest(OWN/name) for name in names},
    bootstrap='candidate App(fixture=False); legacy leaf App(fixture=True)',
    synthetic_boundaries='auth, fixed source page, fixed analysis, fixed clock, in-memory senders',
    scope='existing boot plus seven link checks only; no schema/unit/other product suites')
with (OUT/'fixed-inputs.json').open('x') as stream:
    json.dump(fixed, stream, indent=2); stream.write('\n')
print(changes)
print(json.dumps(dict(status='PASS', preserved_a4_stack_count=len(stacks),fixed_inputs=fixed),indent=2))
