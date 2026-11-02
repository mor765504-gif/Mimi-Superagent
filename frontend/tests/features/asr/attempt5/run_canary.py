"""C0 replayable API journey. No default provider, SSH, chat, ambient microphone."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

from bootstrap import setup, stop_check, drift, MANIFEST
from live_candidate import LiveASRCandidate, SESSION, short_wav


def safe_error(error):
    # Only our fixed refusal codes are reportable; never arbitrary provider or
    # request exception text. BailianClient already sanitizes its own outcomes.
    codes = frozenset(('STOP_REQUESTED', 'existing_hermes_uid_required',
        'c0_account_policy_review_required', 'trusted_projection_path_required',
        'root_managed_projection_required', 'root_managed_projection_ancestry_required',
        'existing_outbound_policy_not_confirmed', 'c0_explicit_mm_domain_check_required',
        'existing_managed_account_owner_port_required', 'existing_account_ledger_required',
        'account_owner_root_mismatch', 'existing_account_asr_binding_required',
        'new_isolated_state_required', 'new_absolute_state_required',
        'account_and_canary_roots_must_be_disjoint', 'canary_wav_size_denied',
        'canary_wav_duration_denied', 'canary_pcm16_wav_required',
        'short_synthetic_wav_file_required'))
    message = str(error)
    return message if message in codes else type(error).__name__


def api_journey(candidate, audio, *, explicit_submit, draft_insert=None, progress=None):
    """Same attempt only; draft_insert is the existing U01 owner-supplied port.

    No retry on exceptions/UNKNOWN. Reopen uses the same live MM owner; resumed
    consent may deny after reopen. A new explicit consent may read the same
    durable attempt; it cannot create another provider dispatch.
    """
    if explicit_submit is not True: raise ValueError('explicit_submit_required')
    def observe(name, value):
        if progress is not None: progress(name, value)
    prepared = candidate.prepare(audio)
    observe('prepared', prepared)
    attempt = prepared['attempt_id']
    done = candidate.operation('submit')
    observe('provider_outcome', done)
    stop_check()
    resumed = candidate.operation('resume')
    observe('same_attempt_resume', resumed)
    if any(item['attempt_id'] != attempt for item in (done, resumed)):
        raise AssertionError('canary_attempt_changed')
    listed = candidate.call('asr/jobs', query={'session_id': [SESSION]})
    observe('persisted_jobs', listed)
    if [row['attempt_id'] for row in listed['jobs']] != [attempt]:
        raise AssertionError('persisted_attempt_readback_changed')
    job, metadata = candidate.mm.load(attempt)
    if job.attempt_id != attempt:
        raise AssertionError('native_attempt_readback_changed')
    epoch = candidate.mm.guard.status()['store_epoch']
    with candidate.mm.guard.snapshot_fence(recovery_id='u10-a5-canary', expected_epoch=epoch,
            mode='reject', deadline=time.monotonic()+5) as ticket:
        snapshot = candidate.mm.guard.snapshot_manifest(ticket)
    candidate.reopen()
    after_reopen = candidate.operation('resume')
    observe('after_reopen_resume', after_reopen)
    # Explicit re-consent only to the SAME original durable job after the epoch
    # change; native/account dispatch claims prevent any resend.
    readback = candidate.operation('submit')
    observe('persisted_readback', readback)
    if readback['attempt_id'] != attempt:
        raise AssertionError('reopen_attempt_changed')
    insertion = 'NOT_RUN: existing U01 browser draft port required'
    if readback['state'] == 'completed' and draft_insert is not None:
        transcript = readback['capability_result']['data']['transcript_raw']
        insertion = draft_insert(session_id=SESSION, draft_id=prepared['draft_id'],
            revision=prepared['draft_revision'], attempt_id=attempt, text=transcript)
    return dict(prepared=prepared, provider_outcome=done, same_attempt_resume=resumed,
        persisted_jobs=listed, after_reopen_resume=after_reopen, persisted_readback=readback,
        snapshot=dict(contract=snapshot['contract'], store_id=snapshot['store_id'],
            store_epoch=snapshot['store_epoch'], dispatch_claimed_attempts=snapshot['dispatch_claimed_attempts'],
            files=snapshot['files']), draft_insertion=insertion)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--real-provider', action='store_true', required=True)
    parser.add_argument('--submit', action='store_true', required=True)
    parser.add_argument('--verified-account-policy', action='store_true', required=True)
    parser.add_argument('--confirmed-unmanaged-account', action='store_true', required=True)
    parser.add_argument('--host-projection', required=True, type=Path)
    parser.add_argument('--binding-file', required=True, type=Path)
    parser.add_argument('--state-root', required=True, type=Path)
    parser.add_argument('--audio', required=True, type=Path)
    args = parser.parse_args(argv)
    stop_check()
    if args.state_root.exists() or args.state_root.is_symlink():
        raise ValueError('new_isolated_state_required')
    if args.audio.is_symlink() or not args.audio.is_file() or args.audio.stat().st_size > 1024*1024:
        raise ValueError('short_synthetic_wav_file_required')
    raw = args.audio.read_bytes(); duration = short_wav(raw)
    # Setup only imports fixed code. Native home does not exist yet and the
    # candidate later creates the new state. No actual host file is read here.
    setup(args.state_root/'native-home')
    from real_provider import provider_factory
    from account_usage import totals
    factory, account = provider_factory(host_projection=args.host_projection,
        binding_file=args.binding_file, verified_account_policy=args.verified_account_policy,
        confirmed_unmanaged_account=args.confirmed_unmanaged_account)
    before = totals(account)
    candidate = LiveASRCandidate(args.state_root, factory)
    report = dict(evidence_level='isolated native/Core/U09/U10; real-provider mode selected; observed outcome below',
        fixed_inputs=MANIFEST['supplied'], selected_source_drift=drift(), account_before=before,
        audio=dict(bytes=len(raw), duration_s=duration, sha256=hashlib.sha256(raw).hexdigest()),
        independent_luna='NOT_RUN: C0 gate', final_candidate_acceptance='NOT_RUN: C0 gate')
    exit_code = 1
    from adapters.multimodal.production import atomic_json
    result_file = args.state_root/'canary-result.json'
    def record_step(name, value):
        report.setdefault('journey', {})[name] = value
        # Preserve the observed provider outcome even if later readback/fence
        # fails or the process stops. This contains no auth/grant/key material.
        atomic_json(result_file, report)
    try:
        report['journey'] = api_journey(candidate, raw, explicit_submit=args.submit, progress=record_step)
        report['native_messages'] = len(candidate.db._read_all('SELECT id FROM messages'))
        report['account_after'] = totals(account)
        report['outcome'] = report['journey']['provider_outcome']['state']
        # This is a canary observation only, never final acceptance.
        readback = report['journey']['persisted_readback']
        same_result = readback.get('capability_result') == report['journey']['provider_outcome'].get('capability_result')
        exit_code = 0 if (report['outcome'] == 'completed' and readback['state'] == 'completed'
                          and same_result and report['native_messages'] == 0) else 1
    except Exception as error:
        report['outcome'] = 'incomplete'
        # Do not serialize exception text/traceback: transports can carry auth.
        report['error_type'] = type(error).__name__
        report['error_code'] = safe_error(error)
        report['retry_policy'] = 'preserve all state; do not replay or refund'
        report['account_after'] = totals(account)
    finally:
        attempt = report.get('journey', {}).get('prepared', {}).get('attempt_id')
        if attempt is not None:
            state = account.snapshot()
            report['this_account_attempt'] = dict(attempt_id=attempt,
                reservation=state['attempts'].get(attempt), usage=state['usage'].get(attempt))
        candidate.close()
        atomic_json(result_file, report)
    print(json.dumps(dict(outcome=report['outcome'], report=str(args.state_root/'canary-result.json'))))
    return exit_code


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps(dict(outcome='refused', error_type=type(error).__name__, error_code=safe_error(error))))
        sys.exit(2)
