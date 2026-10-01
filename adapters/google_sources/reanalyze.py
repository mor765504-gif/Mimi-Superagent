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
import signal
import sys
import threading
from datetime import datetime, timezone

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleUnknown
from . import uni_mail
from .cli import _credentials
from .llm import DeepSeek
from .watch import State, Watcher, account_scope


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


def run(args, api, core, model, state_path, account, now=lambda: datetime.now(timezone.utc)):
    watcher = Watcher(api, core, State(state_path), model, now=now, account=account)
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

    def cancel(signum, frame):
        watcher.cancelled.set()  # the current step finishes; no further model call or Core write

    previous = ({sig: signal.signal(sig, cancel) for sig in (signal.SIGINT, signal.SIGTERM)}
                if threading.current_thread() is threading.main_thread() else {})
    try:
        result = watcher.read_university(selected, since=args.since, reanalysis=args.reason)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return dict(out, result=result)


def main(argv=None):
    args = parse_args(argv)
    try:
        api = GoogleApi(_credentials())
        core = CoreClient(os.environ.get("ASSISTHUB_CORE_SOCKET", "/run/assisthub-core/core.sock")) \
            if args.apply else None
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:200]}), flush=True)
        return 2
    model = None
    if args.apply:
        try:
            model = DeepSeek()
        except ValueError:
            model = None
    try:
        out = run(args, api, core, model,
                  os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json"),
                  account=lambda: account_scope(api))
    except (GoogleError, GoogleUnknown, CoreError, CoreUnavailable, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:200]}), flush=True)
        return 1
    print(json.dumps(dict(out, ok="error" not in out), ensure_ascii=False, sort_keys=True), flush=True)
    return 0 if "error" not in out else 2


if __name__ == "__main__":
    sys.exit(main())
