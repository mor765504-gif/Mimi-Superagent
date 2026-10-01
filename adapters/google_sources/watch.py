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
the last history id and which message ids were already read by the model. Next to it,
mail-stages/ (see mail_processing) keeps each model result until Core's receipt, so a
failed check or an unreachable Core resumes without calling the model again, and lists
messages that could not be processed. A message is marked read only after the receipt.
Reading again under a new rule version is the separate, explicit reanalyze CLI;
--backfill-since only finds mail that was missed and still skips what was read.
Needs DEEPSEEK_API_KEY for the reading step; without it mail is still stored, and the
reading is reported as skipped rather than pretended.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleNotFound, GoogleUnknown
from . import gmail, mail_processing, uni_mail
from .cli import _credentials
from .llm import DeepSeek, ModelError

POLL_S = 30
SUBSYSTEM = "mail-reader"
MAX_ATTEMPTS = 5  # model failures per message before it is parked in the failure list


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
    def __init__(self, api, core, state, model=None, now=lambda: datetime.now(timezone.utc),
                 account="default", checkpoints=None):
        self.api, self.core, self.state, self.model, self.now = api, core, state, model, now
        # account scope of the checkpoints: a string, or a callable resolved on first use
        self.account = account
        self.checkpoints = checkpoints or mail_processing.Checkpoints(
            Path(state.path).parent / mail_processing.DIR_NAME)
        self.cancelled = threading.Event()  # set -> no further model call or Core write
        self._classes, self._classes_at, self._classes_ok = None, 0.0, False
        self._context, self._context_at, self._context_ok = None, 0.0, False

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
        if not self._context_ok or time.monotonic() - self._context_at > 3600:
            try:
                response = self.core.tool("get_context")
                self._context = [row.get("summary") for row in
                                 (response.get("data") or {}).get("items") or [] if isinstance(row, dict)]
                self._context_ok, self._context_at = True, time.monotonic()
            except (CoreError, CoreUnavailable):
                self._context, self._context_ok = [], False  # not cached: asked again next time
        return self._context

    def _my_classes(self):
        if not self._classes_ok or time.monotonic() - self._classes_at > 3600:
            try:
                response = self.core.tool("get_attendance")
                courses = [c for c in ((response.get("data") or {}).get("courses") or []) if c.get("my_class")]
                self._classes = ["%s %s %s" % (c.get("course_code"), c["my_class"].get("activity_type"),
                                               c["my_class"].get("tutorial_group")) for c in courses]
                self._classes_ok, self._classes_at = True, time.monotonic()
            except (CoreError, CoreUnavailable):
                self._classes, self._classes_ok = [], False
        return self._classes

    def _inputs(self):
        classes, context = self._my_classes(), self._current_context()
        return classes, context, self._classes_ok and self._context_ok

    def _account_scope(self):
        if callable(self.account):
            self.account = self.account()
        return str(self.account)

    def _latest(self, message_id, seen_threads):
        """-> (newest message of its thread as metadata, thread id), or (None, thread id) when
        the thread was already handled in this pass. GoogleNotFound propagates."""
        ref = self.api.fetch(gmail.API + "/messages/" + message_id, gmail._metadata(("From", "Subject", "Date")))
        thread_id = ref.get("threadId")
        if thread_id in seen_threads:
            return None, thread_id
        if thread_id:
            seen_threads.add(thread_id)
            thread = self.api.fetch(gmail.API + "/threads/" + thread_id, gmail._metadata(("From", "Subject", "Date")))
            ref = gmail.newest_message(thread) or ref
        return ref, thread_id

    @staticmethod
    def _eligible(ref, since):
        """The existing content authorization: university sender, not the user's own mail,
        inside the requested Malaysia-date window. Spam/trash labels do not exclude mail."""
        if "SENT" in (ref.get("labelIds") or []) or not uni_mail.is_university(
                parseaddr(gmail._headers(ref).get("from", ""))[1]):
            return False
        if since:
            received = datetime.fromisoformat(gmail._when(ref)).astimezone(timezone(timedelta(hours=8)))
            if received.date() < uni_mail.since_date(since):
                return False
        return True

    def _receipt_key(self, slot):
        return mail_processing.stage_key(slot, "core_written", rule_version=uni_mail.RULE_VERSION)

    def _failure_key(self, slot):
        return mail_processing.stage_key(slot, "failed", rule_version=uni_mail.RULE_VERSION)

    def _parked(self, slot):
        failure = self.checkpoints.load_stage(self._failure_key(slot))
        return bool(failure and failure["payload"].get("parked"))

    def _note_failure(self, slot, message_id, stage, reason, park=None):
        """Explicit failure list: attempts are counted, a message is parked after
        MAX_ATTEMPTS so it is neither silently dropped nor retried forever."""
        key = self._failure_key(slot)
        previous = self.checkpoints.load_stage(key)
        attempts = (previous["payload"].get("attempts", 0) if previous else 0) + 1
        parked = attempts >= MAX_ATTEMPTS if park is None else park
        self.checkpoints.save_stage(key, "failed", {
            "message_id": message_id, "stage": stage, "reason": reason, "attempts": attempts,
            "parked": parked, "rule_version": uni_mail.RULE_VERSION, "at": self.now().isoformat()})
        return parked

    def _flush_usage(self, key, record):
        """Send the usage records saved but not yet in Core's ledger (idempotent by attempt_id)."""
        payload = record["payload"]
        if not payload.get("pending_usage"):
            return
        for usage in payload["pending_usage"]:
            self.core.record_usage(usage)
        payload["pending_usage"] = []
        self.checkpoints.save_stage(key, record.get("stage") or key.split(".")[1], payload)

    def _discard(self, slot, stages=mail_processing.TEMPORARY):
        """Remove a slot's temporary stages, first sending any usage they still hold."""
        for key in self.checkpoints.keys(slot, mail_processing.TEMPORARY):
            if key.split(".")[1] in stages:
                record = self.checkpoints.load_stage(key)
                if record is not None:
                    self._flush_usage(key, record)
        return self.checkpoints.discard(slot, stages)

    def _withdrawn(self, message_id):
        """Withdrawn = no longer retrievable from Gmail (deleted); labels do not count."""
        try:
            self.api.fetch(gmail.API + "/messages/" + message_id, gmail._metadata(("From",)))
        except GoogleNotFound:
            return True
        return False

    def _process(self, message, thread_id, latest_id, meta, reason=None):
        """One message through the staged path -> (outcome, items written, stale stages redone).

        extracted -> verified -> Core write -> core_written receipt. Each model result is
        saved before the next step, so a failed check or an unreachable Core never makes
        an earlier model call again. ModelError, CoreError and CoreUnavailable propagate."""
        cp = self.checkpoints
        slot = mail_processing.slot_of(self._account_scope(), thread_id, latest_id)
        receipt = cp.load_stage(self._receipt_key(slot))
        if receipt is not None:  # written before a restart; only the read mark was missing
            return "written", int(receipt["payload"].get("items") or 0), 0
        text = uni_mail.message_text(message)
        classes, context, inputs_ok = self._inputs()
        fixed = {"rule_version": uni_mail.RULE_VERSION, "prompts": uni_mail.prompt_digest(),
                 "inputs": mail_processing.digest({"classes": classes, "context": context})}
        ext_key = mail_processing.stage_key(slot, "extracted", **fixed)
        ver_key = mail_processing.stage_key(slot, "verified", **fixed)
        stale = 0
        verified = cp.load_stage(ver_key)
        extracted = None if verified else cp.load_stage(ext_key)
        if verified is None and extracted is None:
            if cp.keys(slot, mail_processing.TEMPORARY):
                if not inputs_ok:
                    # Core could not say what the student context is now: neither apply the
                    # saved result under unknown conditions nor pay to redo it blind.
                    return "deferred", 0, 0
                stale = self._discard(slot)  # saved under other inputs: never applied, redone
            if self.cancelled.is_set():
                return "cancelled", 0, stale
            raw, usage = self.model.json_chat(uni_mail.SYSTEM, uni_mail.prompt(meta, text, classes, context),
                                              SUBSYSTEM)
            extracted = {"stage": "extracted", "payload": {
                "input_digest": fixed["inputs"], "model": self.model.model, "usage": [usage],
                "pending_usage": [usage],
                "items": uni_mail.clean_items(raw, text=text, received_at=meta["received_at"])}}
            cp.save_stage(ext_key, "extracted", extracted["payload"])
        if verified is None:
            self._flush_usage(ext_key, extracted)
            found = extracted["payload"]["items"]
            usage = []
            if found:
                if self.cancelled.is_set():
                    return "cancelled", 0, stale
                checked, check_usage = self.model.json_chat(uni_mail.CHECK_SYSTEM, uni_mail.check_prompt(
                    meta, text, classes, context, found), SUBSYSTEM + ":check")
                usage = [check_usage]
                try:
                    found = uni_mail.crosscheck_items(found, checked, text=text, received_at=meta["received_at"])
                except ModelError:
                    # keep this attempt's usage with the extraction until Core has it
                    extracted["payload"]["usage"].append(check_usage)
                    extracted["payload"].setdefault("pending_usage", []).append(check_usage)
                    cp.save_stage(ext_key, "extracted", extracted["payload"])
                    self._flush_usage(ext_key, extracted)
                    raise
            verified = {"stage": "verified", "payload": {
                "input_digest": fixed["inputs"], "model": extracted["payload"]["model"], "items": found,
                "usage": usage, "pending_usage": list(usage)}}
            cp.save_stage(ver_key, "verified", verified["payload"])
        self._flush_usage(ver_key, verified)
        if self.cancelled.is_set():
            return "cancelled", 0, stale
        if self._withdrawn(latest_id):
            self._discard(slot)
            self._note_failure(slot, latest_id, "core_write", "withdrawn", park=False)
            return "withdrawn", 0, stale
        items = verified["payload"]["items"]
        receipt = self.core.ingest(uni_mail.extract_envelope(message, meta, items, verified["payload"]["model"],
                                                             self.now().isoformat()))
        status = receipt.get("status") if isinstance(receipt, dict) else None
        if status not in contracts.SPOOL_RELEASABLE:
            self._note_failure(slot, latest_id, "core_write", "core_%s" % (status or "no_receipt"), park=True)
            return "rejected", 0, stale
        cp.save_stage(self._receipt_key(slot), "core_written", {
            "message_id": latest_id, "status": status, "receipt_id": receipt.get("receipt_id"),
            "idempotency_key": receipt.get("idempotency_key"), "content_hash": receipt.get("content_hash"),
            "rule_version": uni_mail.RULE_VERSION, "items": len(items), "reason": reason,
            "at": self.now().isoformat()})
        self._discard(slot, mail_processing.TEMPORARY + ("failed",))
        return "written", len(items), stale

    def read_university(self, message_ids, since=None, reanalysis=None):
        """Read university mail through the staged path. ``reanalysis`` (a reason) is the
        explicit reanalysis CLI: read marks are ignored for selection and state.json is
        neither consulted for skipping nor written."""
        ids = sorted(set(message_ids))
        if not ids:
            return {"read": 0}
        if self.model is None:
            return {"read": 0, "reading_skipped": len(ids), "reason": "no model key"}
        with self.checkpoints.exclusive() as owned:
            if not owned:
                return {"read": 0, "busy": len(ids)}
            return self._read_locked(ids, since, reanalysis)

    def _read_locked(self, ids, since, reanalysis):
        persist = reanalysis is None
        if persist:
            # Save retries before advancing history or doing model/ingest work. A failed
            # second pass must remain pending even if the history no longer mentions it.
            self.state.pending_ids.update(ids)
            self.state.save()
        counts = dict.fromkeys(("read", "read_failed", "items", "stale", "deferred", "withdrawn", "cancelled",
                                "parked", "rejected", "core_failed"), 0)
        seen_threads, retry_ids = set(), set()
        for message_id in ids:
            if self.cancelled.is_set():
                break
            try:
                ref, thread_id = self._latest(message_id, seen_threads)
                if ref is None:
                    if message_id not in retry_ids:
                        self.state.pending_ids.discard(message_id)
                    continue
                latest_id = ref["id"]
                if persist and (latest_id in self.state.read_ids or
                                (thread_id and self.state.read_threads.get(thread_id) == latest_id)):
                    self.state.pending_ids.discard(message_id)
                    continue
                if not self._eligible(ref, since):
                    self.state.pending_ids.discard(message_id)
                    continue
                slot = mail_processing.slot_of(self._account_scope(), thread_id, latest_id)
                if persist and self._parked(slot):  # listed in the failure queue; reanalysis may retry it
                    self.state.pending_ids.discard(message_id)
                    self.state.pending_ids.discard(latest_id)
                    continue
                message = self.api.fetch(gmail.API + "/messages/" + latest_id, {"format": "full"})
            except GoogleNotFound:
                self.state.pending_ids.discard(message_id)
                continue
            headers = gmail._headers(message)
            meta = {"subject": headers.get("subject") or "", "from": headers.get("from") or "",
                    "received_at": gmail._when(message)}
            try:
                outcome, written, stale = self._process(message, thread_id, latest_id, meta, reanalysis)
            except ModelError as exc:
                counts["read_failed"] += 1
                parked = self._note_failure(slot, latest_id, "model", str(exc)[:120])
                # Replace older refs by the latest id so a later pass cannot lose
                # this retry while skipping another message in the same thread.
                self.state.pending_ids.discard(message_id)
                if parked:
                    counts["parked"] += 1
                    self.state.pending_ids.discard(latest_id)
                else:
                    self.state.pending_ids.add(latest_id)
                    retry_ids.add(latest_id)
                continue  # not marked as read: the next pass resumes from the saved stage
            except (CoreError, CoreUnavailable):
                counts["core_failed"] += 1
                break  # Core is needed for every further step; saved stages are resumed later
            counts["stale"] += stale
            if outcome == "written":
                counts["read"] += 1
                counts["items"] += written
                if persist:
                    self.state.read_ids.add(latest_id)
                    if thread_id:
                        self.state.read_threads[thread_id] = latest_id
                    self.state.pending_ids.discard(message_id)
                    self.state.pending_ids.discard(latest_id)
                    self.state.save()
                continue
            counts[outcome] += 1
            if outcome in ("withdrawn", "rejected"):
                self.state.pending_ids.discard(message_id)
                self.state.pending_ids.discard(latest_id)
        if persist:
            self.state.save()
        applied = None
        if counts["items"]:
            applied = self.core.tool("sync_email_items").get("data")
            self.core.tool("plan_schedule")
        return dict(counts, applied={k: v for k, v in (applied or {}).items() if isinstance(v, int)})

    def _list_university(self, days=None, since=None):
        ids, token = [], None
        while True:
            query = {"q": uni_mail.sender_query(days, since), "maxResults": 500}
            if token:
                query["pageToken"] = token
            page = self.api.fetch(gmail.API + "/messages", query)
            ids += [m["id"] for m in page.get("messages") or []]
            token = page.get("nextPageToken")
            if not token:
                return ids

    def reanalysis_candidates(self, since=None, message_ids=()):
        """Read-only selection for the reanalysis CLI: no model, Core or state writes.
        -> {"candidates": [{message_id, received_at}], "already_current", "excluded", "not_found"}"""
        ids = self._list_university(since=since) if since else sorted(set(message_ids))
        found, seen, current, excluded, missing = [], set(), 0, 0, []
        for message_id in ids:
            try:
                ref, thread_id = self._latest(message_id, seen)
            except GoogleNotFound:
                missing.append(message_id)
                continue
            if ref is None:
                continue
            if not self._eligible(ref, since):
                excluded += 1
                continue
            slot = mail_processing.slot_of(self._account_scope(), thread_id, ref["id"])
            if self.checkpoints.load_stage(self._receipt_key(slot)) is not None:
                current += 1
                continue
            found.append({"message_id": ref["id"], "received_at": gmail._when(ref)})
        found.sort(key=lambda c: (c["received_at"] or "", c["message_id"]))
        return {"candidates": found, "already_current": current, "excluded": excluded, "not_found": missing}

    def backfill(self, days=None, since=None):
        ids = self._list_university(days, since)
        return dict(self.read_university(ids, since=since), found=len(ids))

    def tick(self):
        result = self.full_sync() if not self.state.history_id else self.incremental()
        if result.get("full_sync") and self.state.pending_ids:
            result.update(self.read_university(self.state.pending_ids))
        self.state.save()
        return result


def account_scope(api):
    """The mailbox the credentials belong to; keeps checkpoints of two accounts apart."""
    address = api.fetch(gmail.API + "/profile").get("emailAddress")
    if not address:
        raise GoogleUnknown("gmail profile has no address")
    return str(address).strip().lower()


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
    watcher = Watcher(api, core, state, model, account=lambda: account_scope(api))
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
