"""Permanent provenance controls; synthetic positives never prove business success."""
import hashlib
import json

import pytest

from engineering.parallel_control import run_closure_verification as runner

SHA = 'a' * 40
OLD_SHA = 'b' * 40
ARMS = ('deepseek_flash', 'gpt_astra', 'gpt_sol', 'gpt_neon', 'gemini_flash')


def write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding='utf-8')


def model_doc(sha=SHA, count=5):
    return {
        'repo_head': sha, 'suite': 'e2e_real_tasks',
        'task_ids': [f'task-{i}' for i in range(count)],
        'mimi_native_harness_arms': {
            arm: {'status': 'PASS', 'passed': count, 'applicable': count,
                  'executed': count, 'failed': 0, 'strict_pass_rate': 1.0}
            for arm in ARMS
        },
    }


@pytest.fixture
def run_gates(tmp_path, monkeypatch):
    # Isolate all runner effects. These command observations are test inputs only.
    run = {'command': 'synthetic-command', 'exit_code': 0,
           'executed_assertions': 1, 'passed': 1, 'failed': 0, 'errors': 0,
           'skipped_count': 0, 'duration_ms': 1, 'output_tail': '', 'stdout': '{}'}
    monkeypatch.setattr(runner, '_run_cmd', lambda *a, **kw: dict(run))
    monkeypatch.setattr(runner, '_evaluate_vps_bundle_probe', lambda *a: dict(run))
    monkeypatch.setattr(runner.cg, '_default_receipt_dir', lambda: tmp_path / 'default' / 'receipts')

    def execute(doc=None, *, matrix=None, candidate_sha=SHA):
        rdir = tmp_path / 'selected' / 'receipts'
        rdir.mkdir(parents=True, exist_ok=True)
        if doc is not None:
            write_json(rdir / 'v18_five_model_e2e_real.json', doc)
        if matrix is not None:
            write_json(rdir / 'feature_acceptance_matrix.json', matrix)
        runner.verify_all_69_gates(receipt_dir=rdir, candidate_sha=candidate_sha)
        return {p.stem: json.loads(p.read_text()) for p in (rdir / 'gates').glob('*.json')}
    return execute


@pytest.mark.parametrize('sha', [SHA, OLD_SHA, None])
def test_five_samples_never_close_rel02(run_gates, sha):
    rec = run_gates(model_doc(sha))['REL02']
    assert rec['status'] != 'PASS'
    assert rec['actual']['arm_statuses']['deepseek_flash']['passed'] == 5


def test_summary_cannot_prove_full_applicable_set(run_gates):
    assert run_gates(model_doc(count=1000))['REL02']['status'] != 'PASS'


def test_default_matrix_cannot_fill_selected_run(tmp_path, monkeypatch):
    default = tmp_path / 'unrelated' / 'receipts'
    monkeypatch.setattr(runner.cg, '_default_receipt_dir', lambda: default)
    path = default.parent / 'acceptance' / 'v18-final-closure' / 'feature_acceptance_matrix.json'
    write_json(path, {'candidate_sha': SHA, 'features': [{'feature_id': 'F15', 'candidate_sha': SHA, 'status': 'PASS'}]})
    assert runner._load_feature_acceptance_matrix(tmp_path / 'selected' / 'receipts', candidate_sha=SHA) == (None, {})


def test_no_manufactured_provenance(run_gates):
    receipts = run_gates(model_doc())
    assert len(receipts) == 69
    for rec in receipts.values():
        obs = rec['execution_observation']
        assert obs.get('verifier_isolated') is None
        assert obs.get('product_entry_connected') is None
        assert obs.get('surviving_mutants') is None
        assert rec['status'] != 'PASS'


@pytest.mark.parametrize('status', ['WAIT_HOST', 'WAIT_AUTH', 'NOT_RUN', 'UNVERIFIED'])
def test_wait_is_not_business_completion(run_gates, status):
    doc = model_doc()
    for arm in doc['mimi_native_harness_arms'].values():
        arm.update(status=status, passed=0, executed=0)
    assert run_gates(doc)['REL02']['status'] != 'PASS'


@pytest.mark.parametrize('kind', ['stale_document', 'stale_row', 'duplicate', 'missing_sha', 'malformed'])
def test_matrix_rejects_unbound_or_ambiguous_evidence(tmp_path, kind):
    rdir = tmp_path / 'receipts'
    path = rdir / 'feature_acceptance_matrix.json'
    row = {'feature_id': 'F15', 'candidate_sha': SHA, 'status': 'PASS'}
    doc = {'candidate_sha': SHA, 'features': [row]}
    if kind == 'stale_document':
        doc['candidate_sha'] = OLD_SHA
    elif kind == 'stale_row':
        row['candidate_sha'] = OLD_SHA
    elif kind == 'duplicate':
        doc['features'].append(dict(row))
    elif kind == 'missing_sha':
        del doc['candidate_sha']
    write_json(path, doc)
    if kind == 'malformed':
        path.write_text('{', encoding='utf-8')
    assert runner._load_feature_acceptance_matrix(rdir, candidate_sha=SHA) == (None, {})


def test_current_matrix_retains_legitimate_rows(tmp_path):
    rdir = tmp_path / 'receipts'
    path = rdir / 'feature_acceptance_matrix.json'
    row = {'feature_id': 'F15', 'candidate_sha': SHA, 'status': 'WAIT_HOST', 'actual': 'device absent'}
    write_json(path, {'candidate_sha': SHA, 'features': [row]})
    assert runner._load_feature_acceptance_matrix(rdir, candidate_sha=SHA) == (path, {'F15': row})


def test_invalid_preferred_matrix_does_not_fall_through(tmp_path):
    rdir = tmp_path / 'receipts'
    row = {'feature_id': 'F15', 'candidate_sha': SHA, 'status': 'PASS'}
    write_json(rdir / 'feature_acceptance_matrix.json', {'candidate_sha': SHA, 'features': [row]})
    preferred = rdir.parent / 'acceptance' / 'v18-final-closure' / 'feature_acceptance_matrix.json'
    write_json(preferred, {'candidate_sha': OLD_SHA, 'features': [row]})
    assert runner._load_feature_acceptance_matrix(rdir, candidate_sha=SHA) == (None, {})


def make_receipt(observation, status='PASS'):
    return runner._make_receipt(
        gate_id='AC05', candidate_sha=SHA, attempt_id='negative-regression',
        status=status, evidence_level='CONTROLLED_PASS', expected={'exit_code': 0},
        actual={'exit_code': 0}, evidence_refs=['test://synthetic-input'],
        observation={'executed_assertions': 1, 'passed': 1, 'exit_code': 0, **observation},
        command='synthetic-command', gate_group='AC',
    )


@pytest.mark.parametrize('observation', [
    {'verifier_isolated': False}, {'product_entry_connected': False},
    {'surviving_mutants': ['FP04']}, {'failed': 1}, {'exit_code': 1},
])
def test_explicit_negative_observations_survive(observation):
    rec = make_receipt(observation)
    assert rec['status'] == 'FAIL'
    assert rec['actual']['receipt_validation_violations']
    for key, value in observation.items():
        assert rec['execution_observation'][key] == value


def test_bare_positive_labels_are_not_a_new_trust_path():
    rec = make_receipt({'verifier_isolated': True, 'product_entry_connected': True, 'surviving_mutants': []})
    assert rec['status'] == 'UNVERIFIED'
    assert rec['actual']['exit_code'] == 0
    assert rec['actual']['provenance_verification'] == 'NOT_RUN'
    for key in ('verifier_isolated', 'product_entry_connected', 'surviving_mutants'):
        assert rec['execution_observation'][key] is None
    assert rec['actual']['unverified_provenance_claims'] == {
        'verifier_isolated': True, 'product_entry_connected': True, 'surviving_mutants': [],
    }


@pytest.mark.parametrize('status', ['FAIL', 'WAIT_AUTH', 'WAIT_HOST', 'MISSING_ARCHIVE', 'PARTIAL_OBSERVED'])
def test_original_nonpassing_verdict_preserved(status):
    assert make_receipt({}, status=status)['status'] == status


def test_rel02_observed_failure_preserved(run_gates):
    doc = model_doc()
    doc['mimi_native_harness_arms']['deepseek_flash'].update(status='PARTIAL_OR_FAIL', failed=1, passed=4)
    rec = run_gates(doc)['REL02']
    assert rec['status'] == 'FAIL'
    assert rec['actual']['arm_statuses']['deepseek_flash']['passed'] == 4


def test_stale_source_identity_retained(run_gates):
    rec = run_gates(model_doc(OLD_SHA))['REL02']
    assert rec['status'] == 'UNVERIFIED'
    assert rec['actual']['source_candidate_sha'] == OLD_SHA
    assert rec['actual']['candidate_matches'] is False
    assert rec['actual']['full_contract_verification'] == 'NOT_RUN'


def media_row(matrix_path):
    row = {'feature_id': 'F15', 'candidate_sha': SHA, 'status': 'PASS'}
    for key, name, content in (
        ('screenshot_refs', 'screen.png', b'synthetic-screen'),
        ('recording_refs', 'motion.webp', b'synthetic-motion'),
    ):
        path = matrix_path.parent / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        row[key] = [{'path': str(path), 'rel_path': name,
                     'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content)}]
    return row


def test_positive_current_matrix_media_is_retained_and_hashed(tmp_path):
    path = tmp_path / 'receipts' / 'feature_acceptance_matrix.json'
    row = media_row(path)
    write_json(path, {'candidate_sha': SHA, 'features': [row]})
    selected, rows = runner._load_feature_acceptance_matrix(path.parent, candidate_sha=SHA)
    assert selected == path and rows == {'F15': row}
    measured = runner._feature_media_identity(selected, rows['F15'])
    assert measured['content_verified'] is True
    assert measured['source_candidate_sha'] == SHA
    assert measured['matrix']['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert measured['provenance_verification'] == 'NOT_RUN'
    for key in ('screenshot_refs', 'recording_refs'):
        assert measured['media'][key][0]['sha256'] == row[key][0]['sha256']


@pytest.mark.parametrize('kind', ['tampered', 'missing', 'empty', 'wrong_hash', 'wrong_size',
                                 'unhashed', 'bare_string', 'outside', 'symlink'])
def test_media_negative_controls(tmp_path, kind):
    path = tmp_path / 'selected' / 'feature_acceptance_matrix.json'
    row = media_row(path)
    ref = row['screenshot_refs'][0]
    media = path.parent / ref['rel_path']
    if kind == 'tampered':
        media.write_bytes(b'tampered-screen')
    elif kind == 'missing':
        media.unlink()
    elif kind == 'empty':
        media.write_bytes(b'')
        ref.update(sha256=hashlib.sha256(b'').hexdigest(), bytes=0)
    elif kind == 'wrong_hash':
        ref['sha256'] = '0' * 64
    elif kind == 'wrong_size':
        ref['bytes'] += 1
    elif kind == 'unhashed':
        del ref['sha256']
    elif kind == 'bare_string':
        row['screenshot_refs'] = [str(media)]
    else:
        outside = tmp_path / 'outside.png'
        outside.write_bytes(media.read_bytes())
        if kind == 'outside':
            ref['rel_path'] = '../outside.png'
        else:
            media.unlink()
            media.symlink_to(outside)
    write_json(path, {'candidate_sha': SHA, 'features': [row]})
    assert runner._feature_media_identity(path, row)['content_verified'] is False
    # Invalid media never erases the original diagnostics.
    assert runner._load_feature_acceptance_matrix(path.parent, candidate_sha=SHA)[1]['F15'] == row


def test_foreign_candidate_records_actual_source_and_content(run_gates):
    head = runner.cg._current_repo_sha(runner.ROOT)
    assert head != SHA
    receipts = run_gates(model_doc())
    for rec in receipts.values():
        identity = rec['actual']['source_identity']
        assert identity['observed_git_head'] == head
        assert identity['requested_candidate_sha'] == SHA
        assert identity['candidate_matches_checkout'] is False
        assert identity['runner_content']['sha256'] == hashlib.sha256(
            runner.Path(runner.__file__).read_bytes()).hexdigest()
        assert rec['status'] != 'PASS'
    rel = receipts['REL02']['actual']
    content = next(item for item in rel['evidence_content'] if item['path'].endswith('v18_five_model_e2e_real.json'))
    assert content['sha256'] == hashlib.sha256(runner.Path(content['path']).read_bytes()).hexdigest()
    assert rel['source_candidate_sha'] == SHA  # reported identity is retained separately


def test_positive_current_candidate_retains_scoped_command_result(run_gates):
    head = runner.cg._current_repo_sha(runner.ROOT)
    rec = run_gates(candidate_sha=head)['AC01']
    assert rec['actual']['source_identity']['candidate_matches_checkout'] is True
    assert rec['actual']['passed'] == 1
    assert rec['actual']['proposed_status'] == 'PASS'
    assert rec['status'] == 'UNVERIFIED'  # synthetic command is not independent acceptance


def test_valid_media_flows_to_gate_without_business_promotion(run_gates, tmp_path):
    path = tmp_path / 'selected' / 'receipts' / 'feature_acceptance_matrix.json'
    row = media_row(path)
    rec = run_gates(matrix={'candidate_sha': SHA, 'features': [row]})['U05']
    assert rec['status'] == 'UNVERIFIED'
    assert rec['actual']['proposed_status'] == 'PASS'
    assert rec['actual']['feature_F15_status'] == 'PASS'
    assert rec['actual']['screenshot_count'] == rec['actual']['recording_count'] == 1
    assert rec['actual']['feature_media_content']['F15']['content_verified'] is True


def test_forged_full_contract_labels_do_not_supply_trusted_producer(run_gates):
    head = runner.cg._current_repo_sha(runner.ROOT)
    doc = model_doc(head, count=1000)
    doc.update(full_contract_verification='PASS', verifier_isolated=True,
               product_entry_connected=True, surviving_mutants=[], critical_pass_rate=1.0,
               strict_pass_rate=1.0, frozen_full_applicable_set=True,
               oracle_identity='T01', evidence_level='REAL_E2E')
    rec = run_gates(doc, candidate_sha=head)['REL02']
    assert rec['status'] == 'UNVERIFIED'
    assert rec['actual']['candidate_matches'] is True
    assert rec['actual']['source_identity']['candidate_matches_checkout'] is True
    assert rec['actual']['arm_statuses']['deepseek_flash']['passed'] == 1000
    assert rec['actual']['missing_trusted_producer']['owner'].startswith('T01')
    assert rec['actual']['full_contract_verification'] == 'NOT_RUN'


def test_tampered_media_fails_gate_without_erasing_diagnostics(run_gates, tmp_path):
    path = tmp_path / 'selected' / 'receipts' / 'feature_acceptance_matrix.json'
    row = media_row(path)
    (path.parent / 'screen.png').write_bytes(b'tampered')
    rec = run_gates(matrix={'candidate_sha': SHA, 'features': [row]})['U05']
    assert rec['status'] == 'FAIL'
    assert rec['actual']['feature_F15_status'] == 'PASS'
    media = rec['actual']['feature_media_content']['F15']
    assert media['content_verified'] is False
    assert media['media']['screenshot_refs'][0]['matches'] is False
