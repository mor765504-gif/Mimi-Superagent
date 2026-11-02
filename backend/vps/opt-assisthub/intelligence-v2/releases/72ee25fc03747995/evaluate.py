#!/usr/bin/env python3
"""Reproducible real-data evaluation. No production promotion or outbound actions."""
import argparse, json, os, pathlib
from collections import Counter
from contracts import dumps,PROMPT_VERSION
from worker import connect,read_facts,enqueue,run_one


def evaluate_labels(rows, labels):
    """Compare one (latest) extraction per scope with the manual expectations.

    These checks cover admission status and selected source fields, not semantic
    correctness. Keep their verdict separate from the release quality gate.
    The function is pure so it can be exercised without a database or model call.
    """
    assignment_labels = {x['scope_key']: x for x in labels.get('assignment_labels', [])}
    chat_labels = {x['scope_key']: x for x in labels.get('chat_labels', []) if x.get('scope_key')}
    expected = {**assignment_labels, **chat_labels}
    by_scope = {r['scope_key']: r for r in rows}
    mismatches = []
    unexpected_rejects = []
    notes = []
    coverage_gaps = []
    if not expected:
        coverage_gaps.append({'reason': 'missing_labels'})
    for scope, count in Counter(r['scope_key'] for r in rows).items():
        if count > 1:
            mismatches.append({'scope_key': scope, 'reason': 'duplicate_extraction_scope'})
    all_labels = labels.get('assignment_labels', []) + labels.get('chat_labels', [])
    for scope, count in Counter(x.get('scope_key') for x in all_labels).items():
        if not scope:
            coverage_gaps.append({'reason': 'label_without_scope', 'count': count})
        elif count > 1:
            mismatches.append({'scope_key': scope, 'reason': 'duplicate_label_scope'})
    if labels.get('negative_controls'):
        coverage_gaps.append({'reason': 'negative_controls_not_evaluated',
                              'count': len(labels['negative_controls'])})

    for scope, label in expected.items():
        row = by_scope.get(scope)
        if row is None:
            mismatches.append({'scope_key': scope, 'reason': 'missing_latest_extraction'})
            continue
        validation = row.get('validation') or []
        task = [v for v in validation if v.get('kind') == 'task']
        expected_gate = label.get('expected_gate')
        expected_status = 'review' if expected_gate == 'review' else 'accepted'
        if scope.startswith('chat:'):
            # A valid candidate or an empty result cannot prove a prose expectation.
            coverage_gaps.append({'scope_key': scope,
                                  'reason': 'semantic_expectation_not_evaluated'})
            if any(v.get('status') == 'rejected' for v in validation):
                mismatches.append({'scope_key': scope, 'reason': 'chat_candidate_rejected'})
        else:
            if expected_gate not in ('review', 'eligible_if_evidence_and_confidence_pass'):
                coverage_gaps.append({'scope_key': scope, 'reason': 'unsupported_expected_gate'})
            elif not any(v.get('status') == expected_status for v in task):
                mismatches.append({'scope_key': scope, 'reason': 'expected_%s_task' % expected_status,
                                   'actual': task})
            for field in ('expected_canonical_status', 'expected_personal_owner'):
                if field in label:
                    coverage_gaps.append({'scope_key': scope, 'reason': 'expectation_not_evaluated',
                                          'field': field})

        for v in validation:
            if v.get('status') == 'rejected':
                unexpected_rejects.append({'scope_key': scope, 'kind': v.get('kind'),
                                           'index': v.get('index'), 'reasons': v.get('reasons') or []})
        if any(v.get('status') == 'review' for v in validation):
            notes.append({'scope_key': scope, 'reason': 'candidate_requires_review'})

        # Verify source authority against labels.  The model is never trusted for
        # due dates or submission status; these values come from input_payload facts.
        payload = row.get('input_payload') or {}
        if scope.startswith('assignment:'):
            focus = next((f for f in payload.get('facts', []) if f.get('fact_id') == scope), None)
            if focus is None:
                mismatches.append({'scope_key': scope, 'reason': 'missing_focus_fact'})
            else:
                if 'expected_official_due_at' in label and focus.get('due_at') != label.get('expected_official_due_at'):
                    mismatches.append({'scope_key': scope, 'reason': 'official_due_mismatch',
                                       'expected': label.get('expected_official_due_at'), 'actual': focus.get('due_at')})
                if focus.get('submission_status') != label.get('expected_submission_status'):
                    mismatches.append({'scope_key': scope, 'reason': 'submission_status_mismatch',
                                       'expected': label.get('expected_submission_status'), 'actual': focus.get('submission_status')})

    unknown = sorted(set(by_scope) - set(expected))
    if unknown:
        notes.append({'reason': 'unlabelled_scopes', 'scope_keys': unknown})
        coverage_gaps.append({'reason': 'unlabelled_scopes', 'scope_keys': unknown})
    counts = Counter()
    for row in rows:
        for v in row.get('validation') or []:
            counts[(v.get('kind', 'unknown'), v.get('status', 'unknown'))] += 1
    latest_counts = {
        'extractions': len(rows),
        'scopes': len(by_scope),
        'candidates': sum(counts.values()),
        'by_kind_status': [
            {'kind': k, 'status': s, 'count': n}
            for (k, s), n in sorted(counts.items())
        ],
        'accepted': sum(n for (k, s), n in counts.items() if s == 'accepted'),
        'review': sum(n for (k, s), n in counts.items() if s == 'review'),
        'rejected': sum(n for (k, s), n in counts.items() if s == 'rejected'),
    }
    if not rows:
        verdict = 'NOT_EVALUATED'
        label_verdict = 'NOT_EVALUATED'
    elif mismatches or unexpected_rejects:
        verdict = 'FAIL'
        label_verdict = 'FAIL'
    else:
        # Source authority and deterministic admission alone do not establish
        # task recall, ownership, dates, semantic links, or adversarial behavior.
        verdict = 'INCOMPLETE'
        label_verdict = 'INCOMPLETE' if coverage_gaps else 'PASS WITH NOTES'
    return {'llm_quality_verdict': verdict, 'label_check_verdict': label_verdict,
            'quality_scope': 'deterministic_label_checks_only',
            'promotion_ready': False, 'coverage_gaps': coverage_gaps,
            'latest_counts': latest_counts,
            'label_mismatches': mismatches, 'unexpected_rejects': unexpected_rejects,
            'notes': notes}

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument('--live',action='store_true',help='Call the configured LLM on the real-data branch')
    p.add_argument('--output',default='private/evaluation.json')
    a=p.parse_args(argv)
    if os.environ.get('INTELLIGENCE_TEST_DATABASE')!='isolated':
        raise SystemExit('Explicit isolated evaluation database required')
    with connect() as c:
        facts=read_facts(c)
        inventory={'fact_counts':dict(Counter(f['kind'] for f in facts)),
         'submitted':sum(f.get('submission_status')=='Submitted for grading' for f in facts),
         'unknown_submission':sum(f['kind']=='assignment' and f.get('submission_status') is None for f in facts),
         'official_due_present':sum(f['kind']=='assignment' and f.get('due_at') is not None for f in facts),
         'generic_titles':sum(f.get('title')=='Add submission' for f in facts),
         'nonempty_messages':sum(f['kind']=='message' and bool(f['text'].strip()) for f in facts)}
        if a.live: enqueue(c)
    if a.live:
        while run_one(promote=False):
            # Stop the evaluation on any failure: do not spend through an outage or credential error.
            with connect() as c:
                failed=c.execute("SELECT 1 FROM ai_processing_jobs WHERE prompt_version=%s AND last_error IS NOT NULL AND status IN ('failed','pending') LIMIT 1",(PROMPT_VERSION,)).fetchone()
            if failed: break
    with connect() as c:
        jobs=c.execute('SELECT status,count(*) count FROM ai_processing_jobs GROUP BY status').fetchall()
        failures=c.execute('SELECT prompt_version,status,last_error FROM ai_processing_jobs WHERE status=\'failed\'').fetchall()
        extractions=c.execute('SELECT model,count(*) count FROM ai_extractions GROUP BY model').fetchall()
        # A scope may have retries or an older prompt version.  Only the newest
        # successful extraction for the active v1.0.2 prompt is quality-scored.
        latest=c.execute('''SELECT DISTINCT ON (j.scope_key) j.scope_key,j.input_payload,
           e.id,e.model,e.input_hash,e.result,e.processed_at,
           (SELECT jsonb_agg(jsonb_build_object('kind',t.kind,'status',t.validation_status,
              'reasons',t.validation_reasons,'index',t.item_index) ORDER BY t.item_index)
              FROM task_candidates t WHERE t.extraction_id=e.id) validation
           FROM ai_extractions e JOIN ai_processing_jobs j ON j.id=e.job_id
           WHERE j.prompt_version=%s AND j.status='succeeded'
           ORDER BY j.scope_key,e.processed_at DESC,e.id DESC''',(PROMPT_VERSION,)).fetchall()
        candidates=c.execute('SELECT kind,validation_status,count(*) count FROM task_candidates GROUP BY kind,validation_status').fetchall()
        canonical=c.execute('SELECT count(*) count FROM task_intelligence').fetchone()['count']
        facts_after=read_facts(c)
    labels_path=pathlib.Path(__file__).with_name('evaluation_labels.json')
    labels=json.loads(labels_path.read_text()) if labels_path.exists() else {}
    quality=evaluate_labels([dict(r) for r in latest],labels)
    report={'prompt_version':PROMPT_VERSION,'inventory':inventory,'jobs':jobs,'failures':failures,
     'extractions':extractions,'candidates':candidates,'canonical_tasks':canonical,
     'raw_facts_unchanged':facts==facts_after,**quality}
    dest=pathlib.Path(a.output);dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(dumps(report)+'\n');dest.chmod(0o600)
    print(dumps(report))
    return report


if __name__ == '__main__':
    main()
