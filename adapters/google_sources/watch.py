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
import re
import stat
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from ..gcal_projection.google import GoogleApi, GoogleError, GoogleNotFound, GoogleUnknown
from . import gmail, mail_processing, uni_mail, semantic_mail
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
        self.account_ref = data.get("account_ref")
        self.accounts = dict(data.get("accounts") or {})
        self.legacy_unbound = data.get("legacy_unbound")
        self.history_id = data.get("history_id")
        self.read_ids = set(data.get("read_ids") or [])
        self.read_threads = dict(data.get("read_threads") or {})
        self.pending_ids = set(data.get("pending_ids") or [])

    def _snapshot(self):
        return {"history_id": self.history_id, "read_ids": sorted(self.read_ids),
                "read_threads": self.read_threads, "pending_ids": sorted(self.pending_ids)}

    def bind_account(self, account_ref):
        account_ref = gmail.normalize_account(account_ref)
        if self.account_ref == account_ref:
            return
        previous = self._snapshot()
        if self.account_ref is not None:
            self.accounts[self.account_ref] = previous
        elif account_ref != "default":
            # Historical unbound read marks are preserved, never assigned to an
            # arbitrary mailbox or treated as a cross-account read permission.
            self.legacy_unbound = previous
        selected = previous if self.account_ref is None and account_ref == "default" else self.accounts.get(account_ref, {})
        self.history_id = selected.get("history_id")
        self.read_ids = set(selected.get("read_ids") or [])
        self.read_threads = dict(selected.get("read_threads") or {})
        self.pending_ids = set(selected.get("pending_ids") or [])
        self.account_ref = account_ref

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = self._snapshot()
        if self.account_ref is not None:
            self.accounts[self.account_ref] = snapshot
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(dict(snapshot, account_ref=self.account_ref, accounts=self.accounts,
                                       legacy_unbound=self.legacy_unbound)), encoding="utf-8")
        os.replace(tmp, self.path)


class Watcher:
    def __init__(self, api, core, state, model=None, now=lambda: datetime.now(timezone.utc),
                 account="default", checkpoints=None, *, semantic_core=None, semantic_selector="mail-reader",
                 student_pack=None, admin_selector=None):
        self.api, self.core, self.state, self.model, self.now = api, core, state, model, now
        # account scope of the checkpoints: a string, or a callable resolved on first use
        self.account = account
        self.semantic_core, self.semantic_selector = semantic_core, semantic_selector
        from assisthub_core.interpretation import validate_student_pack
        self.student_pack = validate_student_pack(student_pack)
        self.admin_selector = admin_selector
        if admin_selector is not None:
            contracts._require(semantic_core is not None and isinstance(admin_selector, str)
                               and admin_selector in self.student_pack["admin_grants"], "admin_producer_unconfigured")
        self.admin_checkpoints = (mail_processing.Checkpoints(self.student_pack["checkpoint_dir"])
                                  if admin_selector is not None else None)
        if semantic_core is not None:
            contracts._nonblank(semantic_selector, "trusted mail producer selector")
        self._semantic_reviews = []
        self.checkpoints = checkpoints or mail_processing.Checkpoints(
            Path(state.path).parent / mail_processing.DIR_NAME)
        if self.admin_checkpoints is not None:
            contracts._require(self.admin_checkpoints.root.resolve() != self.checkpoints.root.resolve(),
                               "student_checkpoints_must_be_separate_from_mail")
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
        self._store(gmail.read(self.api, observed, account_ref=self._account_scope()))
        self.state.history_id = profile["historyId"]
        return {"full_sync": True}

    def incremental(self):
        self._account_scope()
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
                self._store([gmail.email_envelope(message, observed, account_ref=self._account_scope())])
            if "SENT" in labels or "INBOX" in labels:
                threads.add(message.get("threadId"))
            if message_id in added and "SENT" not in labels:
                fresh_uni.append(message)
        for thread_id in filter(None, threads):
            thread = self.api.fetch(gmail.API + "/threads/" + thread_id, gmail._metadata(("From", "To", "Subject")))
            envelope = gmail.sent_thread_envelope(thread, observed, account_ref=self._account_scope())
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
        self.account = gmail.normalize_account(self.account)
        self.state.bind_account(self.account)
        return self.account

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
        return mail_processing.stage_key(slot, "core_written", rule_version=semantic_mail.RULE_VERSION if self.semantic_core is not None else uni_mail.RULE_VERSION)

    def _failure_key(self, slot):
        return mail_processing.stage_key(slot, "failed", rule_version=semantic_mail.RULE_VERSION if self.semantic_core is not None else uni_mail.RULE_VERSION)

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

    def _flush_usage(self, key, record, *, checkpoints=None):
        """Send the usage records saved but not yet in Core's ledger (idempotent by attempt_id)."""
        payload = record["payload"]
        if not payload.get("pending_usage"):
            return
        for usage in payload["pending_usage"]:
            self.core.record_usage(usage)
        payload["pending_usage"] = []
        (checkpoints or self.checkpoints).save_stage(key, record.get("stage") or key.split(".")[1], payload)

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
        if self.semantic_core is not None:
            return self._process_semantic(message, thread_id, latest_id, meta, reason)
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
        envelope = uni_mail.extract_envelope(message, meta, items, verified["payload"]["model"], self.now().isoformat())
        receipt = self.core.ingest(gmail.bind_envelope(envelope, account_ref=self._account_scope()))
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

    def _process_semantic(self, message, thread_id, latest_id, meta, reason=None):
        """Real producer/consumer route, using the existing host CoreClient.service.

        I0 must register its finite privileged state_interpretation basis/apply
        operations. No tool(name=apply_interpretation), caller binding or key.
        Saved candidate+usage precedes apply, so Core outage retries no model.
        """
        from assisthub_core.tools.email_thread import shape_message, TOTAL_CHARS
        cp = self.checkpoints
        slot = mail_processing.slot_of(self._account_scope(), thread_id, latest_id)
        written = cp.load_stage(self._receipt_key(slot))
        if written is not None:
            return "written", int(written["payload"].get("items") or 0), 0
        if self.cancelled.is_set():
            return "cancelled", 0, 0
        # Same authenticated Gmail API/account, GET-only full thread. Attachment
        # names are metadata, never a claim their contents were read/resolved.
        thread = self.api.fetch(gmail.API + "/threads/" + thread_id, {"format": "full"}) if thread_id else {"messages": [message]}
        newest = gmail.newest_message(thread)
        if newest is None or newest.get("id") != latest_id:
            return "deferred", 0, 0
        message = newest
        shaped, budget = [], TOTAL_CHARS
        for raw_message in thread.get("messages") or []:
            row = shape_message(raw_message, budget)
            budget -= len(row["body_text"])
            shaped.append(row)
        current = next(row for row in shaped if row["message_id"] == latest_id)
        thread_complete = (bool(thread_id) and not thread.get("nextPageToken") and
                           not any(row["body_truncated"] for row in shaped))
        if self.admin_selector is not None:
            with self.admin_checkpoints.exclusive() as owned:
                if not owned:
                    return "deferred", 0, 0
                admin_result = self._process_admin_semantic(message, thread, current, shaped, thread_complete, slot)
            if admin_result is not None:
                return admin_result
        source = gmail.semantic_observation_envelope(message, thread, self.now().isoformat(), account_ref=self._account_scope())
        ingest = self.core.ingest(source)
        if ingest.get("status") not in contracts.SPOOL_RELEASABLE or not ingest.get("receipt_id"):
            self._note_failure(slot, latest_id, "semantic_observation", "source_not_accepted", park=True)
            return "rejected", 0, 0
        ver_key = mail_processing.stage_key(slot, "verified", rule_version=semantic_mail.RULE_VERSION)
        verified = cp.load_stage(ver_key)
        if verified is None:
            basis = self.semantic_core.service("state_interpretation", "basis", {"receipt_id": ingest["receipt_id"]},
                                               scope=self.semantic_selector)
            classes, context, inputs_ok = self._inputs()
            primary = semantic_mail.primary_text(current["body_text"])
            codes = set(re.findall(r"\b[A-Z]{3}[0-9]{4}\b", (meta.get("subject") or "") + " " + primary))
            groups = re.findall(r"\b(?:group|cohort)\s+([A-Z]|[0-9]+)\b", primary, re.I)
            scope_ok = not codes and not groups
            if codes or groups:
                scope_ok = inputs_ok and all(any(code in entry for entry in classes) for code in codes)
                if groups:
                    # A group from another course is not a scope match. Without
                    # an exact course+group pair, retain an unresolved candidate.
                    scope_ok = scope_ok and len(codes) == 1 and len(set(groups)) == 1
                    scope_ok = scope_ok and any(next(iter(codes), "") in entry and entry.split()[-1].lower() == groups[0].lower()
                                               for entry in classes)
            scope_ok = scope_ok and basis.get("coverage", {}).get("complete") is True
            def has_unparsed_html_quote(part):
                data = (part.get("body") or {}).get("data")
                if data and part.get("mimeType") == "text/html":
                    html = uni_mail._decode(data)
                    if re.search(r"gmail_quote|yahoo_quoted|moz-cite-prefix|<blockquote", html, re.I):
                        return True
                return any(has_unparsed_html_quote(child) for child in part.get("parts") or [])
            quote_unsupported = has_unparsed_html_quote(message.get("payload") or {})
            observation = {"observation_ref": basis["observation_ref"], "message_id": latest_id,
                           "subject": current["subject"], "text": current["body_text"],
                           "body_complete": not current["body_truncated"] and not quote_unsupported, "attachments": current["attachments"]}
            thread_context = {"complete": thread_complete, "scope_resolved": scope_ok,
                              "messages": shaped, "classes": classes, "context": context}
            if self.cancelled.is_set():
                return "cancelled", 0, 0
            candidate = semantic_mail.build_proposal(observation, thread_context, basis["subject_candidates"], self.model,
                                                     request_key=basis["request_key"])
            verified = {"stage": "verified", "payload": {"candidate": candidate, "receipt_id": ingest["receipt_id"],
                "pending_usage": list(candidate["usage"]), "source_hash": source["content_hash"]}}
            cp.save_stage(ver_key, "verified", verified["payload"])
        self._flush_usage(ver_key, verified)
        candidate = verified["payload"]["candidate"]
        proposal = candidate["proposal"]
        if self.cancelled.is_set():
            return "cancelled", 0, 0
        if self._withdrawn(latest_id):
            self._note_failure(slot, latest_id, "semantic_apply", "withdrawn", park=False)
            return "withdrawn", 0, 0
        if proposal is None:
            why = ",".join(candidate["unresolved"]) or "no_material_change"
            if not candidate["unresolved"] and not candidate["effects"]:
                cp.save_stage(self._receipt_key(slot), "core_written", {"message_id": latest_id, "items": 0,
                    "reason": "no_material_change", "at": self.now().isoformat()})
                self._discard(slot, mail_processing.TEMPORARY + ("failed",))
                return "written", 0, 0
            self._note_failure(slot, latest_id, "semantic_review", why, park=True)
            self._semantic_reviews.append({"message_id": latest_id, "reason": why, "candidate": candidate})
            return "review_pending", 0, 0
        # The Core host reconstructs source/key/hash from this REAL receipt.
        # Full five-field proposal remains local diagnostics, never wire authority.
        receipt = self.semantic_core.service("state_interpretation", "apply", {
            "receipt_id": verified["payload"]["receipt_id"], "expected_versions": proposal["expected_versions"],
            "effects": proposal["effects"]}, scope=self.semantic_selector)
        if receipt.get("applied") is not True:
            why = receipt.get("reason") or "interpretation_refused"
            self._note_failure(slot, latest_id, "semantic_review", why, park=True)
            self._semantic_reviews.append({"message_id": latest_id, "reason": why, "candidate": candidate})
            return "review_pending", 0, 0
        cp.save_stage(self._receipt_key(slot), "core_written", {"message_id": latest_id, "items": len(proposal["effects"]),
            "request_key": receipt["request_key"], "proposal_hash": receipt["proposal_hash"], "receipt": receipt,
            "rule_version": semantic_mail.RULE_VERSION, "at": self.now().isoformat()})
        self._discard(slot, mail_processing.TEMPORARY + ("failed",))
        if self.admin_checkpoints is not None:
            with self.admin_checkpoints.exclusive() as owned:
                if owned:
                    self.admin_checkpoints.discard(slot, mail_processing.TEMPORARY)
        return "written", len(proposal["effects"]), 0

    def _admin_review(self, slot, message_id, why, candidate):
        self._note_failure(slot, message_id, 'admin_review', why, park=True)
        self._semantic_reviews.append({'message_id':message_id,'reason':why,'candidate':candidate})
        return 'review_pending',0,0

    def _process_admin_semantic(self, message, thread, current, shaped, thread_complete, slot):
        """D18 actual authorized Case read -> producer -> ONE final source envelope.

        Original fact/envelope/operation/CAS/key survive network or ambiguous
        effect failures in existing private checkpoints. The future student_admin
        socket route is explicit; unavailable shared routing remains a blocker.
        Non-admin output falls through to the unchanged S2 mail basis/apply route.
        """
        from assisthub_core.interpretation import validate_student_pack
        config=validate_student_pack(self.student_pack)
        grant=config['admin_grants'].get(self.admin_selector)
        if grant is None or 'read_admin_case' not in grant['operations']:
            return self._admin_review(slot,message['id'],'admin_read_grant_unavailable',None)
        if grant['mail_account_ref']!=self._account_scope():
            return self._admin_review(slot,message['id'],'admin_mailbox_authority_unavailable',None)
        binding={k:grant[k] for k in ('owner_ref','scope')}
        cp=self.admin_checkpoints
        key=mail_processing.stage_key(slot,'verified',rule_version=semantic_mail.ADMIN_RULE_VERSION)
        record=cp.load_stage(key)
        if record is None:
            # This is the D15 approved finite Core surface, not an admin fixture
            # or a read synthesized from the model. Missing routing propagates.
            response=self.core.tool('get_cases',{'include_closed':False})
            data=response.get('data') or {}
            rows=data.get('items')
            if response.get('status') not in ('ok','empty') or not isinstance(rows,list):
                raise CoreError('SERVICE_UNAVAILABLE','current_case_read_unavailable')
            if any(not isinstance(row,dict) or row.get('owner_ref')!=binding['owner_ref'] or
                   row.get('scope')!=binding['scope'] for row in rows):
                raise CoreError('SERVICE_REJECTED','admin_case_read_binding_mismatch')
            classes,context,inputs_ok=self._inputs()
            primary=semantic_mail.primary_text(current['body_text'])
            codes=set(re.findall(r'\b[A-Z]{3}[0-9]{4}\b',(current['subject'] or '')+' '+primary))
            groups=re.findall(r'\b(?:group|cohort)\s+([A-Z]|[0-9]+)\b',primary,re.I)
            scope_ok=not codes and not groups
            if codes or groups:
                scope_ok=inputs_ok and all(any(code in entry for entry in classes) for code in codes)
                if groups:
                    scope_ok=scope_ok and len(codes)==1 and len(set(groups))==1 and any(
                        next(iter(codes),'') in entry and entry.split()[-1].lower()==groups[0].lower() for entry in classes)
            def unsupported_quote(part):
                encoded=(part.get('body') or {}).get('data')
                return bool(encoded and part.get('mimeType')=='text/html' and re.search(
                    r'gmail_quote|yahoo_quoted|moz-cite-prefix|<blockquote',uni_mail._decode(encoded),re.I)) or any(
                    unsupported_quote(child) for child in part.get('parts') or [])
            observation={'message_id':message['id'],'subject':current['subject'],'text':current['body_text'],
                         'body_complete':not current['body_truncated'] and not unsupported_quote(message.get('payload') or {}),
                         'attachments':current['attachments']}
            thread_context={'complete':thread_complete,'scope_resolved':scope_ok,'case_candidates_complete':len(rows)<=128,
                            'messages':shaped,'classes':classes}
            if self.cancelled.is_set():return 'cancelled',0,0
            candidate=semantic_mail.build_admin_observation(observation,thread_context,rows[:128],self.model)
            source=gmail.semantic_observation_envelope(message,thread,self.now().isoformat(),
                       account_ref=self._account_scope(),admin_candidate=candidate)
            fact=candidate['admin_observation']
            original={'candidate':candidate,'source':source,'binding':binding,
                      'pending_usage':list(candidate['usage'])}
            if fact is not None:
                target=next(row for row in rows if row['case_id']==fact['case_id'])
                operation={'needs_more':'request_admin_supplement','decided':'decide_admin_case','closed':'close_admin_case'}.get(
                    fact['phase'],'set_admin_phase')
                original.update(operation=operation,expected_case_version=target['version'],
                    request_key=semantic_mail.admin_observation_request_key(source,fact['case_id'],operation,**binding))
            cp.save_stage(key,'verified',original);record={'stage':'verified','payload':original}
        original=record['payload'];candidate=original['candidate'];source=original['source']
        if original['binding']!=binding:
            return self._admin_review(slot,message['id'],'admin_original_binding_changed',candidate)
        # Never reingest a saved old envelope to manufacture a current revision.
        if (source['payload']['body_hash']!=contracts.content_hash(message.get('payload') or {}) or
            source['payload']['thread_hash']!=contracts.content_hash(thread)):
            return self._admin_review(slot,message['id'],'admin_source_changed',candidate)
        self._flush_usage(key,record,checkpoints=cp)
        fact=candidate['admin_observation']
        if fact is None and not candidate['unresolved']:
            return None  # explicit non-admin; original S2 consumer remains intact
        if self.cancelled.is_set():return 'cancelled',0,0
        if self._withdrawn(message['id']):return 'withdrawn',0,0
        if 'ingest' not in original:
            ingest=self.core.ingest(source)
            if ingest.get('status') not in contracts.SPOOL_RELEASABLE or not ingest.get('receipt_id'):
                return self._admin_review(slot,message['id'],'admin_source_not_accepted',candidate)
            original['ingest']=ingest;cp.save_stage(key,'verified',original)
        if fact is None:
            return self._admin_review(slot,message['id'],','.join(candidate['unresolved']) or 'admin_unresolved',candidate)
        operation=original['operation']
        if operation not in grant['operations']:
            return self._admin_review(slot,message['id'],'admin_operation_grant_unavailable',candidate)
        if 'proposal' not in original:
            snapshot=self.semantic_core.service('student_admin','read_admin_case',{'case_id':fact['case_id']},scope=self.admin_selector)
            case=snapshot.get('case') or {}
            if (case.get('case_id')!=fact['case_id'] or case.get('version')!=original['expected_case_version'] or
                case.get('lifecycle')!='open' or any(case.get(k)!=v for k,v in binding.items())):
                return self._admin_review(slot,message['id'],'admin_target_changed',candidate)
            phase=snapshot.get('phase_context')
            phase_version=0 if phase is None else phase.get('version')
            if type(phase_version) is not int or phase_version<0 or (phase is not None and phase_version==0):
                return self._admin_review(slot,message['id'],'admin_phase_CAS_unavailable',candidate)
            args={'case_id':fact['case_id'],'expected_case_version':original['expected_case_version'],
                  'expected_phase_version':phase_version,'receipt_id':original['ingest']['receipt_id']}
            if operation=='set_admin_phase':args['phase']=fact['phase']
            if operation=='decide_admin_case':args['outcome']=fact['outcome']
            if operation=='request_admin_supplement' and snapshot.get('steps'):
                # Existing-step reuse requires exact typed linked mapping; do
                # not invent IDs or silently create parallel supplement work.
                matches={}
                for kind,field,wanted in (('task','title',fact['supplement_title']),('waiting','counterparty',fact['counterparty'])):
                    items=[step['item'] for step in snapshot['steps'] if step.get('object_kind')==kind and
                           step.get('item',{}).get(field)==wanted]
                    if len(items)!=1:return self._admin_review(slot,message['id'],'admin_supplement_mapping_unresolved',candidate)
                    item=items[0];matches[kind+'_id']=item[kind+'_id'];matches['expected_'+kind+'_version']=item['version']
                args.update(matches)
            original['proposal']={'domain':'student_admin','operation':operation,'args':args,'selector':self.admin_selector}
            cp.save_stage(key,'verified',original)  # ORIGINAL CAS/operation before any effect
        proposal=original['proposal']
        receipt=self.semantic_core.service(proposal['domain'],proposal['operation'],proposal['args'],scope=proposal['selector'])
        if receipt.get('applied') is not True:
            return self._admin_review(slot,message['id'],receipt.get('reason') or 'admin_effect_refused',candidate)
        self.checkpoints.save_stage(self._receipt_key(slot),'core_written',{'message_id':message['id'],'items':1,
            'request_key':original['request_key'],'receipt':receipt,'rule_version':semantic_mail.ADMIN_RULE_VERSION,'at':self.now().isoformat()})
        self._discard(slot,mail_processing.TEMPORARY+('failed',))
        cp.discard(slot,mail_processing.TEMPORARY)
        return 'written',1,0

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
        self._account_scope()
        self._semantic_reviews = []
        persist = reanalysis is None
        if persist:
            # Save retries before advancing history or doing model/ingest work. A failed
            # second pass must remain pending even if the history no longer mentions it.
            self.state.pending_ids.update(ids)
            self.state.save()
        counts = dict.fromkeys(("read", "read_failed", "items", "stale", "deferred", "withdrawn", "cancelled",
                                "parked", "rejected", "core_failed", "review_pending"), 0)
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
            if outcome in ("withdrawn", "rejected", "review_pending"):
                self.state.pending_ids.discard(message_id)
                self.state.pending_ids.discard(latest_id)
        if persist:
            self.state.save()
        applied = None
        if counts["items"] and self.semantic_core is None:
            applied = self.core.tool("sync_email_items").get("data")
            self.core.tool("plan_schedule")
        summary = {k: v for k, v in (applied or {}).items() if type(v) is int}
        if (applied or {}).get("review"):
            summary["review"] = applied["review"]
        result = dict(counts, applied=summary)
        if self._semantic_reviews:
            result["review"] = self._semantic_reviews
        return result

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
        self._account_scope()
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


def load_student_runtime(path, admin_selector):
    """Extract the explicit grant from the existing private runtime JSON only.

    Open each path component without following symlinks. Check the final descriptor
    before a bounded read, including nonblocking refusal of devices/FIFOs. No other
    runtime field is interpreted, and failures never disclose private file contents.
    """
    from assisthub_core.interpretation import validate_student_pack
    fd = None
    try:
        contracts._nonblank(admin_selector, "admin selector")
        runtime = Path(path)
        contracts._require(runtime.is_absolute() and '..' not in runtime.parts,
                           "student_runtime_unconfigured")
        directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open('/', directory_flags)
        for component in runtime.parts[1:-1]:
            child = os.open(component, directory_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        child = os.open(runtime.name or '.', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        os.close(fd)
        fd = child
        info = os.fstat(fd)
        contracts._require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.geteuid())
                           and not info.st_mode & 0o077 and info.st_size <= 65536,
                           "student_runtime_unconfigured")
        content = bytearray()
        while len(content) <= 65536:
            chunk = os.read(fd, 65537 - len(content))
            if not chunk:
                break
            content.extend(chunk)
        contracts._require(len(content) <= 65536, "student_runtime_unconfigured")
        document = json.loads(content.decode('utf-8'))
        contracts._require(isinstance(document, dict) and 'student_pack' in document
                           and isinstance(document['student_pack'], dict), "student_runtime_unconfigured")
        pack = validate_student_pack(document['student_pack'])
        grant = pack['admin_grants'].get(admin_selector)
        contracts._require(grant is not None and 'read_admin_case' in grant['operations'],
                           "student_runtime_unconfigured")
        return pack
    except (OSError, ValueError, TypeError, RecursionError):
        raise contracts.ContractError("student_runtime_unconfigured") from None
    finally:
        if fd is not None:
            os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m adapters.google_sources.watch")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--semantic-mail", action="store_true", help="Use the finite trusted host producer route (requires I0 wiring)")
    parser.add_argument("--semantic-selector", default="mail-reader", help="Host-configured producer selector; never model input")
    parser.add_argument("--student-runtime-config", help="Existing absolute private runtime JSON; requires --admin-selector and --semantic-mail")
    parser.add_argument("--admin-selector", help="Explicit configured admin grant; requires --student-runtime-config")
    bounds = parser.add_mutually_exclusive_group()
    bounds.add_argument("--backfill-days", type=int)
    bounds.add_argument("--backfill-since", type=lambda value: uni_mail.since_date(value).isoformat())
    args = parser.parse_args(argv)
    student_pack = None
    admin_enabled = args.student_runtime_config is not None or args.admin_selector is not None
    ordinary_socket = os.environ.get("ASSISTHUB_CORE_SOCKET", "/run/assisthub-core/core.sock")
    state_path = os.environ.get("ASSISTHUB_MAIL_STATE", "/var/lib/assisthub-mail/state.json")
    host_socket = os.environ.get("ASSISTHUB_CORE_HOST_SOCKET")
    if admin_enabled:
        try:
            contracts._require(args.student_runtime_config is not None and args.admin_selector is not None
                               and args.semantic_mail, "student_runtime_unconfigured")
            contracts._nonblank(host_socket, "host socket")
            contracts._nonblank(ordinary_socket, "ordinary socket")
            contracts._nonblank(args.semantic_selector, "trusted mail producer selector")
            contracts._require(Path(host_socket).resolve() != Path(ordinary_socket).resolve(),
                               "student_runtime_unconfigured")
            student_pack = load_student_runtime(args.student_runtime_config, args.admin_selector)
            contracts._require(Path(student_pack['checkpoint_dir']).resolve() !=
                               (Path(state_path).parent / mail_processing.DIR_NAME).resolve(),
                               "student_runtime_unconfigured")
        except (OSError, ValueError, TypeError, RuntimeError):
            _log(ok=False, error="student_runtime_unconfigured")
            return 2
    try:
        api = GoogleApi(_credentials())
        if admin_enabled:
            try:
                account = gmail.normalize_account(account_scope(api))
                contracts._require(account == student_pack['admin_grants'][args.admin_selector]['mail_account_ref'],
                                   "student_runtime_mailbox_unverified")
            except (GoogleError, GoogleUnknown, OSError, ValueError, TypeError, AttributeError):
                _log(ok=False, error="student_runtime_mailbox_unverified")
                return 2
        else:
            account = lambda: account_scope(api)
        core = CoreClient(ordinary_socket)
        state = State(state_path)
    except (OSError, ValueError) as exc:
        _log(ok=False, error=str(exc)[:200])
        return 2
    try:
        model = DeepSeek()
    except ValueError:
        model = None
    semantic_core = None
    if args.semantic_mail:
        if not host_socket:
            _log(ok=False, error="semantic_mail_host_socket_unconfigured")
            return 2
        semantic_core = CoreClient(host_socket)
    watcher = Watcher(api, core, state, model, account=account,
                      semantic_core=semantic_core, semantic_selector=args.semantic_selector,
                      student_pack=student_pack, admin_selector=args.admin_selector)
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
