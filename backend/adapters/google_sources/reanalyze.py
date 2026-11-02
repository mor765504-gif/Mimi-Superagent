"""`python -m adapters.google_sources.reanalyze`: explicit, bounded re-reading of
university mail under a rule version.

  (--since YYYY-MM-DD | --message-id ID [--message-id ID ...])
  --rule-version V  --reason TEXT  --limit N  [--apply]

Without --apply this is a preview: it lists the candidates in scope (university mail,
newest message of each thread, no Core receipt yet under V) and changes nothing; no
model is called and no file or Core record is written. --apply sends exactly the
previewed selection (the first N by received time) through the watcher's staged path,
with the same sender/label/date authorization, and only when V is the rule version
this code implements. It never touches state.json: read marks are not cleared and
--backfill-since keeps its skip-what-was-read meaning. Output is one JSON line of ids
and counts; mail content is never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleUnknown
from . import uni_mail
from .mail_processing import DIR_NAME, exclusive_roots
from .cli import _credentials
from .llm import DeepSeek
from .watch import CLIStopState, State, Watcher, account_scope, stop_signals


def _positive(value):
    number = int(value)
    if number < 1:
        raise ValueError("must be positive")
    return number


def _reason(value):
    if not value.strip():
        raise ValueError("reason required")
    return value.strip()[:200]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.google_sources.reanalyze")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--since", type=lambda value: uni_mail.since_date(value).isoformat())
    scope.add_argument("--message-id", action="append", dest="message_ids")
    parser.add_argument("--rule-version", required=True)
    parser.add_argument("--reason", required=True, type=_reason)
    parser.add_argument("--limit", required=True, type=_positive)
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args(argv)


def run(args, api, core, model, state_path, account, now=lambda: datetime.now(timezone.utc), *, locks=None,
        cancel_event=None):
    """Embedded pass; host must protect signals before the first manager use.

    The host keeps nonthrowing, nonreentrant SIGINT/SIGTERM handlers active through
    all owned lease releases. cancel_event is input only, not a signal barrier.
    Active-writer fork is forbidden; see the explicit mail-writer host contract.
    """
    watcher = Watcher(api, core, State(state_path), model, now=now, account=account, cancel_event=cancel_event)
    return _run_watcher(args, watcher, locks=locks)


def _run_watcher(args, watcher, *, locks=None):
    if not args.apply:
        return _run_selected(args, watcher)
    try:
        with watcher.writer_fence(locks=locks) as held:
            if held is None:
                return {"mode": "apply", "error": ("mail_writer_cancelled" if watcher.stopped
                                                  else "mail_writer_busy")}
            return _run_selected(args, watcher, locks=held)
    finally:
        watcher.stop()
        watcher.join()


def _run_selected(args, watcher, *, locks=None):
    model = watcher.model
    current = args.rule_version == uni_mail.RULE_VERSION
    found = watcher.reanalysis_candidates(since=args.since, message_ids=args.message_ids or ())
    selected = [c["message_id"] for c in found["candidates"][:args.limit]]
    out = {"mode": "apply" if args.apply else "preview", "rule_version": args.rule_version,
           "rule_version_current": current, "reason": args.reason, "limit": args.limit,
           "candidates": len(found["candidates"]), "selected": selected,
           "already_current": found["already_current"], "excluded": found["excluded"],
           "not_found": found["not_found"]}
    if not args.apply:
        return out
    if not current:
        return dict(out, error="rule_version_not_current", implemented=uni_mail.RULE_VERSION)
    if model is None:
        return dict(out, error="no_model_key")
    if not selected:
        return dict(out, result={"read": 0})

    result = watcher.read_university(selected, since=args.since, reanalysis=args.reason, locks=locks)
    return dict(out, result=result)


def main(argv=None):
    args = parse_args(argv)
    state_path = os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json")
    stop_state = CLIStopState()
    try:
        with stop_signals(stop_state):
            admission = (exclusive_roots([Path(state_path).parent / DIR_NAME])
                         if args.apply else nullcontext(None))
            with admission as locks:
                if stop_state.stopped:
                    out, code = {"ok": False, "error": "mail_writer_cancelled"}, 2
                elif args.apply and locks is None:
                    out, code = {"ok": False, "error": "mail_writer_busy"}, 2
                else:
                    out, code = _main_owned(args, state_path, locks, stop_state)
    except (GoogleError, GoogleUnknown, CoreError, CoreUnavailable, OSError) as exc:
        out, code = {"ok": False, "error": str(exc)[:200]}, 1
    # Includes outer lease release and signal cleanup: never publish a success
    # receipt while either operation can still fail.
    print(json.dumps(out, ensure_ascii=False, sort_keys=True), flush=True)
    return code


def _main_owned(args, state_path, locks, stop_state):
    try:
        api = GoogleApi(_credentials())
        core = CoreClient(os.environ.get("ASSISTHUB_CORE_SOCKET", "/run/assisthub-core/core.sock")) \
            if args.apply else None
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)[:200]}, 2
    model = None
    if args.apply:
        try:
            model = DeepSeek()
        except ValueError:
            pass
    watcher = Watcher(api, core, State(state_path), model, account=lambda: account_scope(api),
                      signal_state=stop_state)
    out = _run_watcher(args, watcher, locks=locks)
    return dict(out, ok="error" not in out), 0 if "error" not in out else 2


if __name__ == "__main__":
    sys.exit(main())
