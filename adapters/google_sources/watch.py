"""`python -m adapters.google_sources.watch`: near-real-time Gmail.

Every POLL_S seconds it asks Gmail what changed since the last history id (cheap: one
call when nothing happened). Changed inbox mail and the user's own sent threads are
stored in Core right away; new university mail is read in full, the model lists its
dated items, Core turns them into tasks and commitments, and the day is re-planned. The
calendar projection then picks the new commitments up.

  --once                 one pass, then exit (for tests and a manual run)
  --backfill-days N      first read every university mail of the last N days (skips mail
                         already read), then carry on watching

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
from datetime import datetime, timezone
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

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"history_id": self.history_id, "read_ids": sorted(self.read_ids)}),
                       encoding="utf-8")
        os.replace(tmp, self.path)


class Watcher:
    def __init__(self, api, core, state, model=None, now=lambda: datetime.now(timezone.utc)):
        self.api, self.core, self.state, self.model, self.now = api, core, state, model, now
        self._classes, self._classes_at = None, 0.0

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
        read = self.read_university(m["id"] for m in fresh_uni if uni_mail.is_university(
            parseaddr(gmail._headers(m).get("from", ""))[1]))
        return {"changed": len(changed), "added": len(added), **read}

    # ---- reading university mail -----------------------------------------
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

    def read_university(self, message_ids):
        ids = [i for i in message_ids if i not in self.state.read_ids]
        if not ids:
            return {"read": 0}
        if self.model is None:
            return {"read": 0, "reading_skipped": len(ids), "reason": "no model key"}
        items, failed = 0, 0
        for message_id in ids:
            try:
                message = self.api.fetch(gmail.API + "/messages/" + message_id, {"format": "full"})
            except GoogleNotFound:
                self.state.read_ids.add(message_id)
                continue
            headers = gmail._headers(message)
            meta = {"subject": headers.get("subject") or "", "from": headers.get("from") or "",
                    "received_at": gmail._when(message)}
            try:
                raw, usage = self.model.json_chat(uni_mail.SYSTEM, uni_mail.prompt(
                    meta, uni_mail.message_text(message), self._my_classes()), SUBSYSTEM)
            except ModelError:
                failed += 1
                continue  # not marked as read: the next pass tries again
            self.core.record_usage(usage)
            found = uni_mail.clean_items(raw)
            self.core.ingest(uni_mail.extract_envelope(message, meta, found, self.model.model,
                                                       self.now().isoformat()))
            self.state.read_ids.add(message_id)
            self.state.save()
            items += len(found)
        applied = None
        if items:
            applied = self.core.tool("sync_email_items").get("data")
            self.core.tool("plan_schedule")
        return {"read": len(ids) - failed, "read_failed": failed, "items": items,
                "applied": {k: v for k, v in (applied or {}).items() if isinstance(v, int)}}

    def backfill(self, days):
        ids, token = [], None
        while True:
            query = {"q": uni_mail.sender_query(days), "maxResults": 500}
            if token:
                query["pageToken"] = token
            page = self.api.fetch(gmail.API + "/messages", query)
            ids += [m["id"] for m in page.get("messages") or []]
            token = page.get("nextPageToken")
            if not token:
                break
        return dict(self.read_university(ids), found=len(ids))

    def tick(self):
        result = self.full_sync() if not self.state.history_id else self.incremental()
        self.state.save()
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.google_sources.watch")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--backfill-days", type=int)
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
    if args.backfill_days:
        _log(backfill=watcher.backfill(args.backfill_days))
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
