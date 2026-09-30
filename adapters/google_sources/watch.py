"""`python -m adapters.google_sources.watch`: near-real-time Gmail.

Every POLL_S seconds it asks Gmail what changed since the last history id (cheap: one
call when nothing happened). Changed inbox mail and the user's own sent threads are
stored in Core right away; new university mail is read in full, the model lists its
dated items, Core turns them into tasks and commitments, and the day is re-planned. The
calendar projection then picks the new commitments up.

  --once                 one pass, then exit (for tests and a manual run)
  --backfill-days N      first read every university mail of the last N days (skips mail
                         already read), then carry on watching
  --backfill-since DATE  backfill from YYYY-MM-DD inclusive (Malaysia calendar date)

State (no secrets): ASSISTHUB_MAIL_STATE, default /var/lib/assisthub-mail/state.json:
the last history id and which message ids were already read by the model.
Needs DEEPSEEK_API_KEY for the reading step; without it mail is still stored, and the
reading is reported as skipped rather than pretended.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleNotFound, GoogleUnknown
from . import gmail, uni_mail
from .cli import _credentials
from .llm import DeepSeek, ModelError

POLL_S = 30
SUBSYSTEM = "mail-reader"


def _log(**fields):
    print(json.dumps(dict(fields, at=datetime.now(timezone.utc).isoformat()), ensure_ascii=False, sort_keys=True),
          flush=True)


class State:
    def __init__(self, path):
        self.path = Path(path)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        self.history_id = data.get("history_id")
        self.read_ids = set(data.get("read_ids") or [])
        self.read_threads = dict(data.get("read_threads") or {})
        self.pending_ids = set(data.get("pending_ids") or [])

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"history_id": self.history_id, "read_ids": sorted(self.read_ids),
                                   "read_threads": self.read_threads, "pending_ids": sorted(self.pending_ids)}),
                       encoding="utf-8")
        os.replace(tmp, self.path)


class Watcher:
    def __init__(self, api, core, state, model=None, now=lambda: datetime.now(timezone.utc)):
        self.api, self.core, self.state, self.model, self.now = api, core, state, model, now
        self._classes, self._classes_at = None, 0.0
        self._context, self._context_at = None, 0.0

    # ---- Gmail -----------------------------------------------------------
    def _changed_ids(self):
        """-> (message ids that changed, ids newly added) since the saved history id."""
        changed, added, token = set(), set(), None
        while True:
            query = [("startHistoryId", self.state.history_id)] + [
                ("historyTypes", t) for t in ("messageAdded", "labelAdded", "labelRemoved")]
            if token:
                query.append(("pageToken", token))
            page = self.api.fetch(gmail.API + "/history", query)
            for record in page.get("history") or []:
                for entry in record.get("messagesAdded") or []:
                    added.add(entry["message"]["id"])
                for key in ("messagesAdded", "labelsAdded", "labelsRemoved"):
                    for entry in record.get(key) or []:
                        changed.add(entry["message"]["id"])
            token = page.get("nextPageToken")
            if not token:
                return changed, added, page.get("historyId")

    def _store(self, envelopes):
        for envelope in envelopes:
            self.core.ingest(envelope)

    def full_sync(self):
        profile = self.api.fetch(gmail.API + "/profile")
        observed = self.now().isoformat()
        self._store(gmail.read(self.api, observed))
        self.state.history_id = profile["historyId"]
        return {"full_sync": True}

    def incremental(self):
        try:
            changed, added, latest = self._changed_ids()
        except GoogleNotFound:  # the history id expired: start over from a full read
            self.state.history_id = None
            return self.full_sync()
        observed = self.now().isoformat()
        threads, fresh_uni = set(), []
        for message_id in changed:
            try:
                message = self.api.fetch(gmail.API + "/messages/" + message_id,
                                         gmail._metadata(("From", "Subject", "Date")))
            except GoogleNotFound:
                continue  # deleted in the meantime
            labels = set(message.get("labelIds") or [])
            if "INBOX" in labels or "SENT" not in labels:  # an archived mail is stored too, so it drops out
                self._store([gmail.email_envelope(message, observed)])
            if "SENT" in labels or "INBOX" in labels:
                threads.add(message.get("threadId"))
            if message_id in added and "SENT" not in labels:
                fresh_uni.append(message)
        for thread_id in filter(None, threads):
            thread = self.api.fetch(gmail.API + "/threads/" + thread_id, gmail._metadata(("From", "To", "Subject")))
            envelope = gmail.sent_thread_envelope(thread, observed)
            if envelope is not None:
                self._store([envelope])
        if latest:
            self.state.history_id = latest
        self.state.pending_ids.update(m["id"] for m in fresh_uni if uni_mail.is_university(
            parseaddr(gmail._headers(m).get("from", ""))[1]))
        read = self.read_university(self.state.pending_ids)
        return {"changed": len(changed), "added": len(added), **read}

    # ---- reading university mail -----------------------------------------
    def _current_context(self):
        if self._context is None or time.monotonic() - self._context_at > 3600:
            try:
                response = self.core.tool("get_context")
                self._context = [row.get("summary") for row in
                                 (response.get("data") or {}).get("items") or [] if isinstance(row, dict)]
            except (CoreError, CoreUnavailable):
                self._context = []
            self._context_at = time.monotonic()
        return self._context

    def _my_classes(self):
        if self._classes is None or time.monotonic() - self._classes_at > 3600:
            try:
                response = self.core.tool("get_attendance")
                courses = [c for c in ((response.get("data") or {}).get("courses") or []) if c.get("my_class")]
                self._classes = ["%s %s %s" % (c.get("course_code"), c["my_class"].get("activity_type"),
                                               c["my_class"].get("tutorial_group")) for c in courses]
            except (CoreError, CoreUnavailable):
                self._classes = []
            self._classes_at = time.monotonic()
        return self._classes

    def read_university(self, message_ids, since=None):
        ids = sorted(set(message_ids))
        if not ids:
            return {"read": 0}
        if self.model is None:
            return {"read": 0, "reading_skipped": len(ids), "reason": "no model key"}
        # Save retries before advancing history or doing model/ingest work. A failed
        # second pass must remain pending even if the history no longer mentions it.
        self.state.pending_ids.update(ids)
        self.state.save()
        items, failed, read = 0, 0, 0
        seen_threads, retry_ids = set(), set()
        for message_id in ids:
            try:
                ref = self.api.fetch(gmail.API + "/messages/" + message_id,
                                     gmail._metadata(("From", "Subject", "Date")))
                thread_id = ref.get("threadId")
                if thread_id in seen_threads:
                    if message_id not in retry_ids:
                        self.state.pending_ids.discard(message_id)
                    continue
                if thread_id:
                    seen_threads.add(thread_id)
                    thread = self.api.fetch(gmail.API + "/threads/" + thread_id,
                                            gmail._metadata(("From", "Subject", "Date")))
                    ref = gmail.newest_message(thread) or ref
                latest_id = ref["id"]
                if (latest_id in self.state.read_ids or
                        (thread_id and self.state.read_threads.get(thread_id) == latest_id)):
                    self.state.pending_ids.discard(message_id)
                    continue
                if ("SENT" in (ref.get("labelIds") or []) or not uni_mail.is_university(
                        parseaddr(gmail._headers(ref).get("from", ""))[1])):
                    self.state.pending_ids.discard(message_id)
                    continue
                if since:
                    received = datetime.fromisoformat(gmail._when(ref)).astimezone(timezone(timedelta(hours=8)))
                    if received.date() < uni_mail.since_date(since):
                        self.state.pending_ids.discard(message_id)
                        continue
                message = self.api.fetch(gmail.API + "/messages/" + latest_id, {"format": "full"})
            except GoogleNotFound:
                self.state.pending_ids.discard(message_id)
                continue
            headers = gmail._headers(message)
            meta = {"subject": headers.get("subject") or "", "from": headers.get("from") or "",
                    "received_at": gmail._when(message)}
            try:
                text = uni_mail.message_text(message)
                classes, context = self._my_classes(), self._current_context()
                raw, usage = self.model.json_chat(uni_mail.SYSTEM, uni_mail.prompt(
                    meta, text, classes, context), SUBSYSTEM)
                self.core.record_usage(usage)
                found = uni_mail.clean_items(raw, text=text, received_at=meta["received_at"])
                if found:
                    checked, usage = self.model.json_chat(uni_mail.CHECK_SYSTEM, uni_mail.check_prompt(
                        meta, text, classes, context, found), SUBSYSTEM + ":check")
                    self.core.record_usage(usage)
                    found = uni_mail.crosscheck_items(found, checked, text=text, received_at=meta["received_at"])
            except ModelError:
                failed += 1
                # Replace older refs by the latest id so a later pass cannot lose
                # this retry while skipping another message in the same thread.
                self.state.pending_ids.discard(message_id)
                self.state.pending_ids.add(latest_id)
                retry_ids.add(latest_id)
                continue  # not marked as read: the next pass tries again
            self.core.ingest(uni_mail.extract_envelope(message, meta, found, self.model.model,
                                                       self.now().isoformat()))
            self.state.read_ids.add(latest_id)
            if thread_id:
                self.state.read_threads[thread_id] = latest_id
            self.state.pending_ids.discard(message_id)
            self.state.pending_ids.discard(latest_id)
            self.state.save()
            read += 1
            items += len(found)
        self.state.save()
        applied = None
        if items:
            applied = self.core.tool("sync_email_items").get("data")
            self.core.tool("plan_schedule")
        return {"read": read, "read_failed": failed, "items": items,
                "applied": {k: v for k, v in (applied or {}).items() if isinstance(v, int)}}

    def backfill(self, days=None, since=None):
        ids, token = [], None
        while True:
            query = {"q": uni_mail.sender_query(days, since), "maxResults": 500}
            if token:
                query["pageToken"] = token
            page = self.api.fetch(gmail.API + "/messages", query)
            ids += [m["id"] for m in page.get("messages") or []]
            token = page.get("nextPageToken")
            if not token:
                break
        return dict(self.read_university(ids, since=since), found=len(ids))

    def tick(self):
        result = self.full_sync() if not self.state.history_id else self.incremental()
        if result.get("full_sync") and self.state.pending_ids:
            result.update(self.read_university(self.state.pending_ids))
        self.state.save()
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.google_sources.watch")
    parser.add_argument("--once", action="store_true")
    bounds = parser.add_mutually_exclusive_group()
    bounds.add_argument("--backfill-days", type=int)
    bounds.add_argument("--backfill-since", type=lambda value: uni_mail.since_date(value).isoformat())
    args = parser.parse_args(argv)
    try:
        api = GoogleApi(_credentials())
        core = CoreClient(os.environ.get("ASSISTHUB_CORE_SOCKET", "/run/assisthub-core/core.sock"))
        state = State(os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json"))
    except (OSError, ValueError) as exc:
        _log(ok=False, error=str(exc)[:200])
        return 2
    try:
        model = DeepSeek()
    except ValueError:
        model = None
    watcher = Watcher(api, core, state, model)
    if args.backfill_days is not None or args.backfill_since is not None:
        _log(backfill=watcher.backfill(args.backfill_days, since=args.backfill_since))
    while True:
        try:
            result = watcher.tick()
            if args.once or result.get("changed") or result.get("full_sync"):
                _log(ok=True, **result)
        except (GoogleError, GoogleUnknown, CoreError, CoreUnavailable, OSError) as exc:
            _log(ok=False, error=str(exc)[:200])
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main())
