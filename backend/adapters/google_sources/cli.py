"""`python -m adapters.google_sources`: one read pass of Gmail and Drive into Core.

  --dry-run   read from Google and print counts; nothing is sent to Core

Environment:
  ASSISTHUB_CORE_SOCKET          Core socket (ingest)
  ASSISTHUB_GOOGLE_CREDENTIALS   authorized-user JSON; falls back to ASSISTHUB_GCAL_CREDENTIALS,
                                 the same one-time consent covers Calendar, Gmail and Drive

Each source is read on its own: a Drive failure does not stop Gmail. Exit 0 when every
source was read and ingested, 1 when one failed, 2 on a configuration or Core problem.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleUnknown
from . import drive, gmail


def _credentials():
    path = os.environ.get("ASSISTHUB_GOOGLE_CREDENTIALS") or os.environ.get("ASSISTHUB_GCAL_CREDENTIALS")
    if not path:
        raise ValueError("ASSISTHUB_GOOGLE_CREDENTIALS is not set")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def run(api, core, now, dry_run=False):
    observed_at = now.isoformat()
    readers = {"gmail": lambda: gmail.read(api, observed_at), "drive": lambda: drive.read(api, now, observed_at)}
    report = {}
    for name, read in readers.items():
        try:
            envelopes = read()
        except (GoogleError, GoogleUnknown, ValueError, KeyError) as exc:
            report[name] = {"ok": False, "error": str(exc)[:200]}
            continue
        counts = {"read": len(envelopes)}
        if not dry_run:
            for envelope in envelopes:
                status = core.ingest(envelope)["status"]
                counts[status] = counts.get(status, 0) + 1
        report[name] = dict(counts, ok=counts.get("rejected", 0) == 0)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.google_sources")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        api = GoogleApi(_credentials())
        core = None if args.dry_run else CoreClient(os.environ.get("ASSISTHUB_CORE_SOCKET",
                                                                   "/run/assisthub-core/core.sock"))
        report = run(api, core, datetime.now(timezone.utc), dry_run=args.dry_run)
    except (OSError, ValueError, CoreError, CoreUnavailable) as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:200]}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if all(r["ok"] for r in report.values()) else 1
