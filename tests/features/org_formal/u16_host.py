"""U15-owned runner for the current U16 isolated composition, without its patch.

Uses real I0/U15/U16 code and temporary Core/registry. Observations are seeded
fixtures, never evidence of live host coverage. No files in U16/I0 are written.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import signal
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
U16 = ROOT.parent / 'U16'
I0 = ROOT.parent / 'I0'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, choices=(18450,), default=18450)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    evidence = args.evidence.resolve()
    if not evidence.is_relative_to(ROOT / 'tests/features/org_formal/attempt2'):
        parser.error('Evidence must stay in U15 attempt2 tests')
    evidence.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location('u16_isolated_app', U16 / 'tests/features/org_actual/isolated_app.py')
    producer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(producer)
    with tempfile.TemporaryDirectory(prefix='u15-u16-attempt2-') as directory:
        root = Path(directory)
        app, store = producer.prepare(root, False)
        server = None
        try:
            # Freeze the test clock and observation window, using the actual
            # service's supported clock port. Never patch product functions.
            now = datetime(2026, 10, 26, 0, 0, tzinfo=timezone.utc)
            app.services['org_actual'].clock = lambda: now
            rows = [json.loads(line) for line in (root / 'events.jsonl').read_text().splitlines()]
            for row in rows:
                if 'occurred_at' in row:
                    row['occurred_at'] = '2026-10-25T00:00:00Z'
                if 'started' in row:
                    row['started'] = '2026-10-25T23:50:00Z'
            (root / 'events.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
            coverage = json.loads((root / 'coverage.json').read_text())
            coverage['synced_at'] = now.isoformat()
            coverage['intervals'] = [{'start': '2026-10-16T00:00:00Z', 'end': now.isoformat(), 'evidence_ref': 'test-seeded-window'}]
            (root / 'coverage.json').write_text(json.dumps(coverage))
            for name in ('seats.json', 'events.jsonl', 'coverage.json'):
                (evidence / ('initial-' + name)).write_bytes((root / name).read_bytes())
            own = ROOT / 'web/features/org_formal/feature.js'
            copied = root / 'web/features/org_formal/feature.js'
            assert copied.read_bytes() == own.read_bytes(), 'Composition must use unmodified U15 source'
            sources = [own, ROOT / 'server/features/org_formal/feature.py', ROOT / 'server/features/org_formal/registry.py',
                       ROOT / 'contracts/seats.json', Path(__file__), ROOT / 'tests/features/org_formal/u16-browser.mjs',
                       U16 / 'web/features/org_actual/feature.js', U16 / 'server/features/org_actual/feature.py',
                       U16 / 'tests/features/org_actual/isolated_app.py',
                       U16 / '.local/backend/engineering/parallel_control/ui26_org_actual.py',
                       U16 / '.local/backend/core/assisthub_core/ui26_schema_org_actual.sql',
                       U16 / '.local/backend/core/assisthub_core/store.py', I0 / 'index.html', I0 / 'server/app.py',
                       I0 / 'web/shell/runtime.js', I0 / 'web/shell/prototype.js']
            manifest = {'assigned_lab_baseline': 'ef8e026d548bd1b90e7ec460a0b3d4e9e3605b01',
                        'assigned_backend_baseline': 'e42b527934ecdf7548ba4a0cde56e50a47466d04',
                        'identity_note': 'Assignment refs only; no Git commands run. Tested working bytes identified below.',
                        'source_sha256': {str(p.relative_to(ROOT.parent)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
                        'u15_copy_sha256': hashlib.sha256(copied.read_bytes()).hexdigest(),
                        'u15_request_applied': False, 'in_memory_product_patch': False, 'fixture_mode': False,
                        'evidence_level': 'real_isolated_Core_registry_application_with_fixture_observations',
                        'fixed_clock': now.isoformat(), 'python': sys.version,
                        'test_proposal': 'create-transcribe; create_seat(zhuanxie), version-checked undo',
                        'caller_permission_mutation': False}
            (evidence / 'candidate.json').write_text(json.dumps(manifest, indent=2) + '\n')
            server = producer.create_server(app, args.port)
            print(json.dumps({'url': f'http://127.0.0.1:{args.port}', 'root': str(root), **manifest}), flush=True)
            server.serve_forever()
        finally:
            if server:
                server.server_close()
            (evidence / 'final-seats.json').write_bytes((root / 'seats.json').read_bytes())
            # Preserve the actual Core journal/proposal rows as JSON evidence;
            # no private or canonical database is read or copied.
            tables = [row[0] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'ui26_org_%'")]
            journal = {table: [dict(row) for row in store.conn.execute('SELECT * FROM ' + table)] for table in tables}
            (evidence / 'core-journal.json').write_text(json.dumps(journal, indent=2) + '\n')
            store.close()


if __name__ == '__main__':
    main()
