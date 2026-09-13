"""Opt-in shadow command; plan is offline, once requires explicit runtime config."""
import argparse
import json
import os
from pathlib import Path

from compute_policy import hard_limits
from prompt_bundle import get_prompts, prompt_metadata
from shadow_pipeline import prepare


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('plan', 'once'))
    parser.add_argument('--role', required=True, choices=('course', 'ra', 'astra'))
    parser.add_argument('--input', required=True, type=Path, help='ACL-filtered JSON evidence payload')
    parser.add_argument('--request-key', help='Stable unique identity for this source snapshot and prompt version')
    parser.add_argument('--periodic', action='store_true')
    args = parser.parse_args(argv)
    try:
        raw = args.input.read_bytes()
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError('input_too_large')
        payload = json.loads(raw)
        prompts = get_prompts(args.role, periodic=args.periodic)
        prepared = prepare(args.role, payload, *prompts, periodic=args.periodic)
        if args.command == 'plan':
            print(json.dumps({'mode': 'offline_plan', 'network_calls': 0, 'role': args.role,
                              'route': prepared['route'], 'model': prepared['body']['model'],
                              'reasoning': prepared['body']['reasoning'],
                              'max_output_tokens': prepared['body']['max_output_tokens'],
                              'request_hash': prepared['request_hash'],
                              'prompt': prompt_metadata(args.role, periodic=args.periodic),
                              'input_tokens': None, 'reserved_usd': None,
                              'shadow_only': True}, ensure_ascii=False))
            return 0
        if os.environ.get('INTELLIGENCE_SHADOW_ENABLED') != 'true':
            raise ValueError('shadow_runtime_not_enabled')
        # No default spending limits are silently installed by this entrypoint.
        if any(os.environ.get(name) is None for name in (
            'ASSISTHUB_BUDGET_MONTHLY_USD', 'ASSISTHUB_BUDGET_DAILY_USD', 'ASSISTHUB_BUDGET_PER_RUN_USD')):
            raise ValueError('explicit_budget_limits_required')
        limits = hard_limits()
        from response_transport import ResponsesTransport, safe_opener
        from shared_ledger import SharedLedger
        from shadow_store import ShadowStore
        from shadow_runner import ShadowRunner, exact_counter
        from worker import connect
        base, key = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com'), os.environ.get('OPENAI_API_KEY', '')
        opener = safe_opener()
        transport = ResponsesTransport(opener, base, key)
        runner = ShadowRunner(SharedLedger(connect, limits), transport, ShadowStore(connect),
                              exact_counter(opener, base, key), get_prompts)
        outcome = runner.run(args.request_key, args.role, payload, periodic=args.periodic)
        # Private candidates are stored in the DB, not printed into service logs.
        print(json.dumps({k: outcome.get(k) for k in ('status', 'shadow_only', 'request_key',
                         'reservation_id', 'error_code', 'durable_result')}))
        return 0 if outcome['status'] == 'review' else 1
    except Exception as exc:
        # Input and exception bodies can contain private records or credentials.
        print(json.dumps({'status': 'failed', 'shadow_only': True, 'error_type': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
