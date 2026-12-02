"""Source locators and cluster similarities are not record-level execution evidence."""
from dataclasses import replace
import json
from pathlib import Path
import sqlite3

import pytest

from deploy.mimi_cli import kb_disposition as kb


@pytest.mark.parametrize('source,symbol,expected', [
    ('# def test_probe():\n', 'test_probe', False),
    ('s = "def test_probe():"\n', 'test_probe', False),
    ('def test_probe_extra(): pass\n', 'test_probe', False),
    ('class Wrong:\n    def test_probe(self): pass\n', 'Wanted::test_probe', False),
    ('def outer():\n    def test_probe(): pass\n', 'test_probe', False),
    ('def test_probe(: pass\n', 'test_probe', False),
    ('def test_probe(): pass\n', 'test_probe', True),
    ('async def test_probe(): pass\n', 'test_probe', True),
    ('class TestScope:\n    def test_probe(self): pass\n', 'TestScope::test_probe', True),
])
def test_source_locator_requires_exact_python_definition(tmp_path, monkeypatch, source, symbol, expected):
    (tmp_path / 'test_probe.py').write_text(source)
    proof = f'test_probe.py::{symbol}'
    monkeypatch.setattr(kb, 'CLUSTER_REGISTRY', (replace(kb.CLUSTER_REGISTRY[0], test_proofs=(proof,)),))
    assert kb._verify_test_proofs_on_disk(tmp_path) == {proof: expected}


@pytest.mark.parametrize('receipts_present', [False, True])
def test_missing_or_empty_receipts_never_execute_catalog(tmp_path, receipts_present):
    if receipts_present:
        (tmp_path / 'receipts').mkdir()
        for name in ('v18_repair_bench_120.json', 'w04_risk_triage_resolved.json'):
            (tmp_path / 'receipts' / name).write_text('{}')
    evidence = kb._load_repair_bench_evidence(kb.REPO_ROOT, tmp_path)
    assert len(evidence['all_repair_case_ids']) == 120
    assert evidence['executed_repair_case_ids'] == set()
    assert evidence['executed_patch_ids'] == set()
    assert evidence['resolved_risk_ids'] == set()
    assert evidence['external_blocked_risk_ids'] == set()


@pytest.mark.parametrize('seed_id', [None, 'R03', 'R01'])
@pytest.mark.parametrize('has_upstream_fix', [False, True])
def test_cluster_receipts_and_source_names_do_not_prove_record_behavior(tmp_path, monkeypatch, seed_id, has_upstream_fix):
    proof = 'test_candidate.py::test_probe'
    # Even a failing body used to qualify: the classifier never executes it.
    (tmp_path / 'test_candidate.py').write_text('def test_probe():\n    assert False\n')
    cluster = replace(kb.CLUSTER_REGISTRY[0], seed_ids=('R03', 'R01'), test_proofs=(proof,))
    monkeypatch.setattr(kb, 'CLUSTER_REGISTRY', (cluster,))
    monkeypatch.setattr(kb, '_SEED_TO_CLUSTER', {'R03': cluster, 'R01': cluster})
    receipts = tmp_path / 'receipts'
    receipts.mkdir()
    (receipts / 'v18_repair_bench_120.json').write_text(json.dumps({
        'seed_results': [{'case_id': cluster.repair_case_ids[0], 'fault_detected': True, 'clean_control_passed': True}],
        'patch_results': [{'challenge_id': cluster.patch_template_ids[0], 'red_reproduced': True,
                           'fail_to_pass': True, 'pass_to_pass': True}],
    }))
    (receipts / 'w04_risk_triage_resolved.json').write_text(json.dumps({
        'risks': [{'id': cluster.risk_ids[0], 'status': 'resolved'}],
    }))
    with sqlite3.connect(':memory:') as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript('''
            CREATE TABLE metadata(key TEXT, value TEXT);
            INSERT INTO metadata VALUES ('import_mode','FULL_ARCHIVE');
            CREATE TABLE evidence_record(record_key TEXT, round_id TEXT, project TEXT,
                category TEXT, title TEXT, availability TEXT, raw_json TEXT);
            CREATE TABLE seed_evidence(record_key TEXT, seed_id TEXT);
            CREATE TABLE record_source(record_key TEXT, url TEXT);
            CREATE TABLE source_url(url TEXT);
            CREATE TABLE regression_seed(seed_id TEXT);
            CREATE TABLE risk_observation(risk_id TEXT);
        ''')
        conn.execute('INSERT INTO evidence_record VALUES (?,?,?,?,?,?,?)', (
            'A:probe', 'A', 'Mimi', 'mcp', 'tools/list', 'RAW_VERIFIED',
            json.dumps({'record_key': 'A:probe', 'round': 'A',
                        'source_record': {'fix': 'fixed' if has_upstream_fix else '', 'status': 'closed'}}),
        ))
        if seed_id:
            conn.execute('INSERT INTO seed_evidence VALUES (?,?)', ('A:probe', seed_id))
        payload = kb.classify_kb_records(conn, repo_root=tmp_path, runtime_dir=tmp_path, expected_count=1)
    record = payload['records'][0]
    assert record['disposition'] == 'APPLICABLE_REPRO_PENDING'
    assert record['db_decision'] == 'APPLICABLE'
    assert record['test_proofs'] == []
    assert record['candidate_test_proofs'] == [proof]
    assert record['seed_ids'] == ([seed_id] if seed_id else [])
    assert payload['cross_references']['test_proofs_verified'] == 0
    assert payload['cross_references']['test_sources_found'] == 1


# Reuse real local execution, never prewritten PASS receipts.
from deploy.mimi_cli.tests.test_v18_kb_full_closure import (  # noqa: E402
    _build_synthetic_full_archive_db,
    bind_local_record_execution,
    local_record_execution,
)
import hashlib
import xml.etree.ElementTree as ET


@pytest.fixture
def bound_record(tmp_path, local_record_execution):
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    for name in ('execution.xml', 'failed.xml'):
        (runtime / name).write_bytes((local_record_execution[0] / name).read_bytes())
    execution = (runtime, runtime / 'execution.xml', local_record_execution[2])
    db = tmp_path / 'kb.sqlite3'
    _build_synthetic_full_archive_db(db)
    candidate = bind_local_record_execution(db, execution)
    return db, runtime, candidate


def _classified(bound_record, candidate_override=None):
    db, runtime, candidate = bound_record
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        payload = kb.classify_kb_records(conn, runtime_dir=runtime, expected_count=9,
                                        candidate_sha=candidate_override or candidate)
    return {r['record_key']: r for r in payload['records']}


def test_positive_execution_separates_covered_reproduced_and_unbound(bound_record):
    rows = _classified(bound_record)
    assert rows['A:coding-021']['disposition'] == 'COVERED_WITH_EVIDENCE'
    assert rows['B:oc65136']['disposition'] == 'COVERED_WITH_EVIDENCE'
    assert rows['C:HERMES-08']['disposition'] == 'REPRODUCED'
    assert rows['C:NOVEL-01']['disposition'] == 'APPLICABLE_REPRO_PENDING'
    assert rows['C:OC-04']['disposition'] == 'DUPLICATE_OF'


@pytest.mark.parametrize('mutation', [
    'raw', 'key', 'candidate', 'digest', 'missing_report', 'source', 'nodeid',
    'unbound_index', 'seed_only_index', 'boolean_only', 'missing_reproduction',
    'independent_key', 'independent_hash', 'independent_candidate', 'skipped',
])
def test_record_binding_and_independent_execution_fail_closed(bound_record, mutation):
    db, runtime, candidate = bound_record
    path = runtime / 'B-oc65136.json'
    receipt = json.loads(path.read_text())
    if mutation in ('raw', 'key', 'candidate'):
        field = {'raw': 'raw_sha256', 'key': 'record_key', 'candidate': 'candidate_sha'}[mutation]
        receipt[field] = 'wrong'
    elif mutation == 'source':
        receipt['source_sha256'][receipt['assertions'][0]['nodeid'].split('::')[0]] = '0' * 64
    elif mutation == 'nodeid':
        # Actual passing test, but for a different raw record: not transferable.
        receipt['assertions'] = [{'nodeid': 'adapters/plugin_gateway/tests/test_v18_w04_gateway_risks.py::test_h01_ensure_connected_closes_transport_on_tools_list_failure', 'stage': a['stage']}
                                 for a in receipt['assertions']]
    elif mutation == 'missing_report':
        receipt['junit_path'] = 'missing.xml'
    elif mutation == 'boolean_only':
        receipt['assertions'] = []
        receipt.update(verified=True, covered=True, reproduced=True)
    elif mutation == 'missing_reproduction':
        receipt['assertions'] = [a for a in receipt['assertions'] if a['stage'] != 'reproduction']
    with sqlite3.connect(db) as conn:
        if mutation == 'digest':
            conn.execute("UPDATE receipt_index SET evidence_sha256=? WHERE record_key='B:oc65136'", ('0' * 64,))
        if mutation == 'unbound_index':
            conn.execute("DELETE FROM receipt_index WHERE record_key='B:oc65136'")
        if mutation == 'seed_only_index':
            conn.execute("UPDATE receipt_index SET record_key=NULL, seed_id='R06' WHERE record_key='B:oc65136'")
        if mutation.startswith('independent_') or mutation == 'skipped':
            report = ET.parse(runtime / 'execution.xml')
            case = next(c for c in report.iter('testcase') if c.get('name') == 'test_omission_compression_response_and_stale_tool')
            if mutation == 'skipped':
                ET.SubElement(case, 'skipped')
            else:
                prop = {'independent_key': 'kb_record_key', 'independent_hash': 'kb_raw_sha256',
                        'independent_candidate': 'kb_candidate_sha'}[mutation]
                next(p for p in case.findall('./properties/property') if p.get('name') == prop).set('value', 'wrong')
            report.write(runtime / 'changed.xml')
            receipt['junit_path'] = 'changed.xml'
            conn.execute("UPDATE receipt_index SET evidence_sha256=? WHERE record_key='B:oc65136'",
                         (hashlib.sha256((runtime / 'changed.xml').read_bytes()).hexdigest(),))
    path.write_text(json.dumps(receipt))
    row = _classified(bound_record)['B:oc65136']
    assert row['disposition'] == 'APPLICABLE_REPRO_PENDING'
    assert row['test_proofs'] == []


def test_genuine_failed_product_execution_does_not_become_coverage(bound_record):
    db, runtime, candidate = bound_record
    path = runtime / 'B-oc65136.json'
    receipt = json.loads(path.read_text())
    receipt['junit_path'] = 'failed.xml'
    path.write_text(json.dumps(receipt))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE receipt_index SET evidence_sha256=? WHERE record_key='B:oc65136'",
                     (hashlib.sha256((runtime / 'failed.xml').read_bytes()).hexdigest(),))
    report = ET.parse(runtime / 'failed.xml')
    assert len(list(report.iter('failure'))) == 1
    assert _classified(bound_record)['B:oc65136']['disposition'] == 'APPLICABLE_REPRO_PENDING'


def test_fixed_candidate_mismatch_does_not_reuse_execution(bound_record):
    rows = _classified(bound_record, candidate_override='0' * 40)
    for key in ('A:coding-021', 'B:oc65136', 'C:HERMES-08'):
        assert rows[key]['disposition'] == 'APPLICABLE_REPRO_PENDING'


def test_missing_clean_control_retains_reproduced_only(bound_record):
    _, runtime, _ = bound_record
    path = runtime / 'A-coding-021.json'
    receipt = json.loads(path.read_text())
    receipt['assertions'] = [a for a in receipt['assertions'] if a['stage'] != 'clean_control']
    path.write_text(json.dumps(receipt))
    assert _classified(bound_record)['A:coding-021']['disposition'] == 'REPRODUCED'


def test_reproduction_receipt_cannot_self_promote_to_full_inventory_closure(bound_record):
    _, runtime, _ = bound_record
    path = runtime / 'C-HERMES-08.json'
    receipt = json.loads(path.read_text())
    node = receipt['assertions'][0]['nodeid']
    receipt['assertions'].extend({'nodeid': node, 'stage': stage}
                                 for stage in ('regression', 'clean_control', 'console_inventory_end_to_end'))
    path.write_text(json.dumps(receipt))
    assert _classified(bound_record)['C:HERMES-08']['disposition'] == 'REPRODUCED'


def test_nonseed_coverage_still_requires_record_bound_risk_or_patch_resolution(bound_record):
    db, _, _ = bound_record
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM seed_evidence WHERE record_key='A:coding-021'")
    assert _classified(bound_record)['A:coding-021']['disposition'] == 'REPRODUCED'
