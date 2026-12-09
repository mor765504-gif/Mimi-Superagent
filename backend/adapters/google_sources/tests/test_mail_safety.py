"""Synthetic mail replay: no private fixtures, Google traffic or model traffic."""
import base64
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from adapters.google_sources import gmail, uni_mail, watch
from adapters.google_sources.llm import DeepSeek, ModelError
from assisthub_core.store import Store
from assisthub_core import contracts

NOW = datetime(2026, 9, 30, 5, tzinfo=timezone.utc)


def message(mid, body, subject="Exchange briefing", sender="University Exchange Office <exchange@example.edu>",
            received="2026-09-25T16:11:37+08:00", thread=None):
    return {"id": mid, "threadId": thread or "t-" + mid,
            "internalDate": str(int(datetime.fromisoformat(received).timestamp() * 1000)),
            "labelIds": ["INBOX"], "payload": {"mimeType": "text/plain",
            "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
            "body": {"data": base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")}}}


def item(title="Briefing", kind="event", for_user="yes", evidence="Time: 3.15 pm - 5 pm", **fields):
    return dict({"kind": kind, "title": title, "course": None,
                 "starts_at": "2026-10-08T15:15:00+08:00", "ends_at": "2026-10-08T17:00:00+08:00",
                 "due_at": None, "location": "Room 6315", "for_user": for_user,
                 "confidence": .95, "evidence": evidence}, **fields)


def keep(items):
    return {"checks": [{"index": i, "action": "keep", "for_user": it["for_user"],
                        "reason": "Time and audience agree with the mail."} for i, it in enumerate(items)]}


class Api:
    def __init__(self, *messages):
        self.messages = {m["id"]: m for m in messages}
        self.calls = []

    def fetch(self, url, query=None):
        self.calls.append((url, query))
        if "/messages/" in url:
            return self.messages[url.rsplit("/", 1)[1]]
        if "/threads/" in url:
            tid = url.rsplit("/", 1)[1]
            return {"id": tid, "messages": [m for m in self.messages.values() if m["threadId"] == tid]}
        if url.endswith("/messages"):
            return {"messages": [{"id": m["id"], "threadId": m["threadId"]} for m in self.messages.values()]}
        if url.endswith("/history"):
            return {"historyId": "2", "history": [{"messagesAdded": [
                {"message": {"id": m["id"]}} for m in self.messages.values()]}]}
        raise AssertionError(url)


class Model:
    model = "offline-fake"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def json_chat(self, system, user, subsystem):
        self.calls.append((system, user, subsystem))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer, {"attempt_id": "fake-%d" % len(self.calls), "subsystem": subsystem}


class Core:
    def __init__(self, store=None):
        self.store = store
        self.envelopes, self.usage, self.tools = [], [], []

    def ingest(self, envelope):
        self.envelopes.append(envelope)
        if self.store:
            return self.store.ingest(envelope)
        return contracts.validate_receipt({
            "status": "accepted", "receipt_id": "fixture-%d" % len(self.envelopes),
            "idempotency_key": envelope["idempotency_key"],
            "content_hash": envelope["content_hash"], "recorded_at": NOW.isoformat(), "detail": None,
        })

    def record_usage(self, usage):
        self.usage.append(usage)

    def tool(self, name, args=None):
        self.tools.append(name)
        if name == "get_attendance":
            return {"data": {"courses": [{"course_code": "BTW3201", "my_class": {
                "activity_type": "Tutorial", "tutorial_group": "01"}}]}}
        if name == "get_context":
            return {"data": {"items": [{"summary": "Exchange arrangements in progress\nFor semester 1", "details": "PRIVATE-DETAIL"},
                                       {"summary": "x" * 1000}]}}
        if name == "sync_email_items" and self.store:
            return {"data": self.store.command(name, {}, NOW)}
        return {"data": {}}


class MailSafetyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / "core.db", self.path / "blobs")
        self.addCleanup(self.store.close)

    def watcher(self, api, model, core=None):
        return watch.Watcher(api, core or Core(), watch.State(self.path / "state.json"), model, now=lambda: NOW)

    def test_synthetic_malaysia_briefing_end_to_end_and_prompt(self):
        text = ("Dear Students, you have been nominated for Semester (Partner) Exchange Sem 1 2027.\n"
                "University Abroad Malaysia pre-departure briefing.\nDate: 8 October 2026, Thursday\n"
                "Time: 3.15 pm - 5 pm\nVenue: Room 6315\nRegards, Student Services")
        expected = item()
        model, core = Model({"items": [expected]}, keep([expected])), Core(self.store)
        result = self.watcher(Api(message("my", text)), model, core).read_university(["my"])
        self.assertEqual((result["read"], result["items"]), (1, 1))
        got = core.envelopes[-1]["payload"]["items"][0]
        self.assertEqual((got["starts_at"], got["ends_at"], got["location"], got["for_user"]),
                         ("2026-10-08T15:15:00+08:00", "2026-10-08T17:00:00+08:00", "Room 6315", "yes"))
        row = self.store.conn.execute("SELECT starts_at,ends_at,notes FROM events WHERE source='email'").fetchone()
        self.assertEqual(row[:2], ("2026-10-08T07:15:00+00:00", "2026-10-08T09:00:00+00:00"))
        self.assertIn("Room 6315", row[2])
        system, prompt, _ = model.calls[0]
        for word in ("Clayton", "Caulfield", "Parkville", "Peninsula", "Melbourne", "MYT", '"unsure"'):
            self.assertIn(word, system)
        self.assertIn("mandatory online exchange session", system)
        self.assertIn("addressed to all exchange students", system)
        for word in ("University University Malaysia", "Sunway", "+08:00", "BTW3201 Tutorial 01",
                     "exchange: Semester (Partner) Exchange Sem 1 2027 via University Abroad Malaysia"):
            self.assertIn(word, prompt)
        context = next(line for line in prompt.splitlines() if line.startswith("Current context:"))
        self.assertLessEqual(len(context.removeprefix("Current context: ")), 600)
        self.assertIn("Exchange arrangements in progress For semester 1", context)
        self.assertNotIn("PRIVATE-DETAIL", prompt)
        self.assertEqual([u["subsystem"] for u in core.usage], ["mail-reader", "mail-reader:check"])
        self.assertIn(text, model.calls[1][1])
        self.assertIn('"index": 0', model.calls[1][1])

    def test_synthetic_reminder_opens_and_closes(self):
        opening = "ASSESSMENT WILL BE AVAILABLE AT 9.00 PM ON MONDAY, 12 OCTOBER 2026."
        closing = "SUBMISSION DEADLINE IS 11.55PM ON TUESDAY, 13 OCTOBER 2026."
        text = "BTW3201 - MUM S2 2026 -> Announcements\nDear Students, this is a SECOND REMINDER.\n" + opening + "\n" + closing
        items = [item("Take-home final submission", "deadline", evidence=closing, course="BTW3201",
                      due_at="2026-10-13T23:55:00+08:00", starts_at=None, ends_at=None, location=None),
                 item("Take-home final opening", evidence=opening, course="BTW3201",
                      starts_at="2026-10-12T21:00:00+08:00", ends_at=None, location=None)]
        core = Core(self.store)
        self.watcher(Api(message("reminder", text, subject="BTW3201 - MUM S2 2026 - SECOND REMINDER",
                                 sender="Lecturer Example <teacher@example.edu>", received="2026-09-27T11:04:03+10:00")),
                     Model({"items": items}, keep(items)), core).read_university(["reminder"])
        self.assertEqual(self.store.conn.execute("SELECT due_at FROM tasks WHERE origin='email'").fetchone()[0],
                         "2026-10-13T15:55:00+00:00")
        self.assertEqual(self.store.conn.execute("SELECT starts_at FROM events WHERE source='email'").fetchone()[0],
                         "2026-10-12T13:00:00+00:00")

    def test_synthetic_no_trade_payments_has_no_items_or_check_call(self):
        text = ("BTW3201 - MUM S2 2026 -> Announcements\nDear Students,\n"
                "In view of the 24 hours Take Home Exam being scheduled ON 12-13TH OCTOBER 2026, "
                "I will not be setting any questions on INTERNATIONAL TRADE PAYMENTS.\nRegards, Lecturer Example")
        model, core = Model({"items": []}), Core(self.store)
        r = self.watcher(Api(message("scope", text, received="2026-09-30T13:29:02+10:00")), model, core).read_university(["scope"])
        self.assertEqual(r["items"], 0)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        self.assertNotIn("sync_email_items", core.tools)

    def test_synthetic_australia_mail_and_past_form(self):
        # The explicitly applicable online exchange session is the acceptance exception;
        # generic Australian-sender MYT notices remain unsure in the prompt.
        text = ("Dear Students, before exchange there are two sessions all students must attend.\n"
                "Travel Insurance Information Session\nDate: Wednesday, 21 October\n"
                "Time: 5:00 PM - 6:00 PM AEST/3:00 PM - 4:00 PM MYT\nLocation: Online\n"
                "Pre-Departure Session - Asia and Oceania\nDate: Thursday, 29 October\n"
                "Time: 10:00 AM - Midday\nLocation: Clayton Campus\n"
                "Complete your registration by midday (AEST)/10 am (MYT) on Monday, 14 September.\n"
                "Regards, Exchange Adviser Example\nUniversity Abroad, Clayton, Australia")
        items = [item("Clayton in-person pre-departure", for_user="no", starts_at="2026-10-29T10:00:00+11:00",
                      ends_at="2026-10-29T12:00:00+11:00", location="Clayton Campus", evidence="Time: 10:00 AM - Midday"),
                 item("Online insurance session", starts_at="2026-10-21T15:00:00+08:00", ends_at="2026-10-21T16:00:00+08:00",
                      location="Online", evidence="Time: 5:00 PM - 6:00 PM AEST/3:00 PM - 4:00 PM MYT"),
                 item("RSVP form", "deadline", due_at="2026-09-14T10:00:00+08:00", starts_at=None, ends_at=None,
                      evidence="Complete your registration by midday (AEST)/10 am (MYT) on Monday, 14 September.")]
        core = Core(self.store)
        # Original dated 8/31, replay received after the form cutoff as requested.
        w = self.watcher(Api(message("au", text, sender="University Abroad Australia <abroad@example.edu>",
                                   received="2026-09-25T08:00:00+08:00")), Model({"items": items}, keep(items[:2])), core)
        self.assertEqual(w.read_university(["au"])["items"], 2)
        rows = self.store.conn.execute("SELECT title, starts_at FROM events WHERE source='email'").fetchall()
        self.assertEqual([tuple(row) for row in rows], [("Online insurance session", "2026-10-21T07:00:00+00:00")])
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)

    def test_australian_sender_without_zone_or_ambiguous_myt_is_confirm_only(self):
        text = ("University Australia exchange updates. Audience to be confirmed.\n"
                "Session: 29 October 10:00 AM - Midday.\nOnline update: 21 October 3:00 PM MYT.")
        items = [item("Melbourne ambiguous session", for_user="unsure", starts_at="2026-10-29T10:00:00+11:00",
                      ends_at="2026-10-29T12:00:00+11:00", location=None, evidence="Session: 29 October 10:00 AM - Midday."),
                 item("Ambiguous MYT update", for_user="unsure", starts_at="2026-10-21T15:00:00+08:00",
                      ends_at=None, location="Online", evidence="Online update: 21 October 3:00 PM MYT.")]
        core = Core(self.store)
        w = self.watcher(Api(message("unsure-au", text, sender="University Australia <au@example.edu>")),
                         Model({"items": items}, keep(items)), core)
        self.assertEqual(w.read_university(["unsure-au"])["items"], 2)
        result = self.store.command("sync_email_items", {}, NOW)
        self.assertEqual((result["created"], result["events_created"], result["notices"]), (0, 0, 2))
        self.assertEqual([n["mail_id"] for n in result["confirm"]], [gmail.source_identity("unsure-au", "email_extract", account_ref="default")] * 2)

    def test_backward_compatible_state_and_new_message_in_read_thread(self):
        (self.path / "state.json").write_text(json.dumps({"history_id": "1", "read_ids": ["old"]}))
        old = message("old", "Time: 3.15 pm - 5 pm", thread="thread")
        api, model = Api(old), Model({"items": [item()]}, keep([item()]))
        w = self.watcher(api, model)
        self.assertEqual(w.read_university(["old"])["read"], 0)
        api.messages["new"] = message("new", "Time: 3.15 pm - 5 pm", thread="thread", received="2026-09-26T08:00:00+08:00")
        self.assertEqual(w.read_university(["old", "new"])["read"], 1)
        self.assertEqual(w.state.read_threads["thread"], "new")

    def test_backfill_pages_deduplicate_thread(self):
        old = message("old", "Time: 3.15 pm - 5 pm", thread="thread")
        new = message("new", "Time: 3.15 pm - 5 pm", thread="thread", received="2026-09-26T08:00:00+08:00")
        api, model = Api(old, new), Model({"items": [item()]}, keep([item()]))
        fetch = api.fetch

        def paginated(url, query=None):
            if url.endswith("/messages"):
                if "pageToken" in query:
                    return {"messages": [{"id": "new", "threadId": "thread"}]}
                return {"messages": [{"id": "old", "threadId": "thread"}], "nextPageToken": "page-2"}
            return fetch(url, query)

        api.fetch = paginated
        result = self.watcher(api, model).backfill(since="2026-09-23")
        self.assertEqual((result["found"], result["read"]), (2, 1))
        self.assertEqual(len(model.calls), 2)

    def test_crosscheck_drop_fix_disagreement_and_invalid_fix(self):
        first = [item("Drop"), item("Fix time"), item("Audience conflict"), item("Invalid fix")]
        corrected = item("Fix time", starts_at="2026-10-08T15:30:00+08:00")
        invalid = item("Invalid fix", starts_at="2026-10-08T15:30:00", ends_at=None)
        checks = {"checks": [{"index": 0, "action": "drop", "reason": "Not required."},
                              {"index": 1, "action": "fix", "item": corrected, "reason": "Correct time."},
                              {"index": 2, "action": "keep", "for_user": "no", "reason": "Other campus."},
                              {"index": 3, "action": "fix", "item": invalid, "reason": "Invalid offset."}]}
        core = Core()
        w = self.watcher(Api(message("m", "Time: 3.15 pm - 5 pm")), Model({"items": first}, checks), core)
        self.assertEqual(w.read_university(["m"])["items"], 3)
        got = core.envelopes[-1]["payload"]["items"]
        self.assertEqual([it["title"] for it in got], ["Fix time", "Audience conflict", "Invalid fix"])
        self.assertEqual(got[0]["starts_at"], corrected["starts_at"])
        self.assertEqual([it["for_user"] for it in got], ["yes", "unsure", "unsure"])
        disagreement = uni_mail.crosscheck_items([item(for_user="no")], {"checks": [
            {"index": 0, "action": "fix", "item": item(for_user="yes"), "reason": "Global audience."}]})
        self.assertEqual(disagreement[0]["for_user"], "unsure")

    def test_checker_failure_never_ingests_unchecked_items_and_retries_after_restart(self):
        model, core = Model({"items": [item()]}, ModelError("offline failure")), Core()
        api = Api(message("m", "Time: 3.15 pm - 5 pm"))
        w = self.watcher(api, model, core)
        w.state.history_id = "1"
        self.assertEqual(w.tick()["read_failed"], 1)
        self.assertFalse(core.envelopes and any(e["kind"] == "email_extract" for e in core.envelopes))
        self.assertNotIn("m", w.state.read_ids)
        # the saved extraction is resumed: only the check is asked again
        restored = self.watcher(api, Model(keep([item()])), core)
        api.messages = {"m": api.messages["m"]}
        original = api.fetch
        api.fetch = lambda url, query=None: ({"historyId": "3"} if url.endswith("/history") else original(url, query))
        self.assertEqual(restored.tick()["read"], 1)
        self.assertIn("m", restored.state.read_ids)

    def test_missing_duplicate_or_bad_checker_decision_fails_closed(self):
        good = {"index": 0, "action": "keep", "for_user": "yes", "reason": "Matches mail."}
        for raw in ({}, {"checks": [good, good]}, {"checks": [dict(good, index=1)]},
                    {"checks": [dict(good, action="invent")]}, {"checks": [dict(good, reason="")]}, []):
            with self.subTest(raw=raw), self.assertRaises(ModelError):
                uni_mail.crosscheck_items([item()], raw)

    def test_failed_thread_with_multiple_refs_remains_pending(self):
        old = message("a-old", "Time: 3.15 pm - 5 pm", thread="thread")
        new = message("z-new", "Time: 3.15 pm - 5 pm", thread="thread", received="2026-09-26T08:00:00+08:00")
        w = self.watcher(Api(old, new), Model({"items": [item()]}, ModelError("offline failure")))
        self.assertEqual(w.read_university(["a-old", "z-new"])["read_failed"], 1)
        self.assertIn("z-new", watch.State(self.path / "state.json").pending_ids)

    def test_backfill_exact_local_date_filters_query_overlap(self):
        older = message("older", "Time: 3.15 pm - 5 pm", received="2026-09-22T23:59:00+08:00")
        boundary = message("boundary", "Time: 3.15 pm - 5 pm", received="2026-09-23T00:00:00+08:00")
        model, core = Model({"items": [item()]}, keep([item()])), Core()
        w = self.watcher(Api(older, boundary), model, core)
        self.assertEqual(w.backfill(since="2026-09-23")["read"], 1)
        self.assertEqual(core.envelopes[0]["source_event_id"], gmail.source_identity("boundary", "email_extract", account_ref="default"))

    def test_newest_thread_message_read_once_even_when_only_old_id_listed(self):
        old = message("old", "Time: 3.15 pm - 5 pm", thread="thread", received="2026-09-24T08:00:00+08:00")
        new = message("new", "Time: 3.15 pm - 5 pm", thread="thread")
        api, model = Api(old, new), Model({"items": [item()]}, keep([item()]))
        w = self.watcher(api, model)
        self.assertEqual(w.read_university(["old", "old", "new"])["read"], 1)
        self.assertEqual(w.state.read_threads, {"thread": "new"})
        restored = self.watcher(api, model)
        self.assertEqual(restored.read_university(["old"])["read"], 0)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(sum("/threads/" in url for url, _ in api.calls), 2)

    def test_whitelist_rechecked_on_latest_thread_message(self):
        old = message("old", "Time: 3.15 pm - 5 pm", thread="thread")
        new = message("new", "Private reply", sender="Student Example <x@example.org>", thread="thread",
                      received="2026-09-26T08:00:00+08:00")
        model = Model()
        self.assertEqual(self.watcher(Api(old, new), model).read_university(["old"])["read"], 0)
        self.assertEqual(model.calls, [])

    def test_backfill_since_inclusive_and_legacy_days(self):
        api = Api()
        w = self.watcher(api, Model())
        w.backfill(since="2026-09-23")
        self.assertIn("after:2026/09/22", api.calls[-1][1]["q"])
        w.backfill(90)
        self.assertIn("newer_than:90d", api.calls[-1][1]["q"])
        for date in ("2026-9-23", "2026-02-30", "oops"):
            with self.subTest(date=date), patch.object(watch, "_credentials") as credentials, patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    watch.main(["--backfill-since", date, "--once"])
                credentials.assert_not_called()

    def test_existing_deepseek_client_records_both_passes_with_fake_http(self):
        requests = []

        def post(url, headers, body, timeout_s):
            requests.append(json.loads(body))
            answer = {"items": [item()]} if len(requests) == 1 else keep([item()])
            return 200, json.dumps({"id": "offline-%d" % len(requests), "model": "deepseek-flash",
                "choices": [{"message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20}}).encode()

        core = Core()
        model = DeepSeek(api_key="fake-test-key", base="https://invalid.example", post=post)
        w = self.watcher(Api(message("m", "Time: 3.15 pm - 5 pm")), model, core)
        self.assertEqual(w.read_university(["m"])["items"], 1)
        self.assertEqual(len(requests), 2)
        self.assertEqual([u["subsystem"] for u in core.usage], ["mail-reader", "mail-reader:check"])
        self.assertEqual([u["attempt_id"] for u in core.usage], ["deepseek:offline-1", "deepseek:offline-2"])
        self.assertEqual([u["input_tokens"] for u in core.usage], [100, 100])

    def test_optional_context_unavailable_is_omitted(self):
        from assisthub_core.core_protocol import CoreUnavailable
        core = Core()
        tool = core.tool

        def optional(name, args=None):
            if name == "get_context":
                raise CoreUnavailable("offline fixture")
            return tool(name, args)

        core.tool = optional
        model = Model({"items": []})
        w = self.watcher(Api(message("m", "No actionable date")), model, core)
        self.assertEqual(w.read_university(["m"])["read"], 1)
        self.assertNotIn("Current context:", model.calls[0][1])

    def test_clean_validation_quoted_evidence_offset_and_past_cutoff(self):
        meta = {"received_at": "2026-09-30T12:00:00+08:00"}
        candidates = [item(), item("Invented", evidence="Not in mail"), item("Naive", starts_at="2026-10-08T15:15:00", ends_at=None),
                      item("Past", starts_at="2026-09-14T10:00:00+08:00", ends_at=None)]
        self.assertEqual([it["title"] for it in uni_mail.clean_items({"items": candidates},
                         text="Time: 3.15 pm - 5 pm", received_at=meta["received_at"])], ["Briefing"])
        self.assertEqual(uni_mail.clean_items([]), [])




class OptionalEventRuleTest(unittest.TestCase):
    def test_prompt_tells_both_passes_to_leave_out_optional_events(self):
        from adapters.google_sources import uni_mail
        for text in (uni_mail.SYSTEM, uni_mail.CHECK_SYSTEM):
            self.assertIn("guest talks", text)
            self.assertIn("required, assessed or recorded", text)


if __name__ == "__main__":
    unittest.main()

class AccountIdentityTest(unittest.TestCase):
    def test_host_accounts_namespace_message_thread_and_full_read(self):
        msg=message('same','Please submit the form')
        thread={'id':'same','messages':[dict(msg,labelIds=['SENT'])]}
        envelopes=[]
        for account in ('a@example.edu','b@example.edu'):
            envelopes += [gmail.email_envelope(msg,NOW.isoformat(),account_ref=account),
                          gmail.sent_thread_envelope(thread,NOW.isoformat(),account_ref=account)]
        self.assertEqual(len({e['idempotency_key'] for e in envelopes}),4)
        self.assertEqual(gmail.email_envelope(msg,NOW.isoformat(),account_ref='A@example.edu'),envelopes[0])
        self.assertEqual(gmail.email_envelope(msg,NOW.isoformat())['idempotency_key'],'gmail:same')
        class FullApi(Api):
            def fetch(self,url,query=None):
                if url.endswith('/threads'): return {'threads':[{'id':'same'}]}
                if url.endswith('/threads/same'): return thread
                return super().fetch(url,query)
        full=gmail.read(FullApi(msg),NOW.isoformat(),account_ref='a@example.edu')
        self.assertEqual({e['idempotency_key'] for e in full},{e['idempotency_key'] for e in envelopes[:2]})

    def test_extract_identity_is_distinct_and_legacy_rows_remain_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            with Store(root/'core.db',root/'blobs') as store:
                msg=message('same','Form due Friday')
                legacy=gmail.email_envelope(msg,NOW.isoformat())
                store.ingest(legacy)
                email=gmail.email_envelope(msg,NOW.isoformat(),account_ref='a@example.edu')
                extracted=uni_mail.extract_envelope(msg,{'subject':'Form','from':'office@example.edu','received_at':gmail._when(msg)},[], 'synthetic',NOW.isoformat())
                extracted=gmail.bind_envelope(extracted,account_ref='a@example.edu')
                store.ingest(email);store.ingest(extracted)
                self.assertNotEqual(email['idempotency_key'],extracted['idempotency_key'])
                self.assertEqual(store.conn.execute('SELECT count(*) FROM source_events WHERE idempotency_key=?',(legacy['idempotency_key'],)).fetchone()[0],1)
                store.ingest(email)
                self.assertEqual(store.conn.execute('SELECT max(version) FROM source_events WHERE idempotency_key=?',(email['idempotency_key'],)).fetchone()[0],1)

    def test_incremental_host_account_binds_all_envelopes(self):
        with tempfile.TemporaryDirectory() as directory:
            msg=message('m','Plain notice')
            core=Core()
            state=watch.State(Path(directory)/'state.json');state.history_id='1'
            w=watch.Watcher(Api(msg),core,state,now=lambda:NOW,account='a@example.edu')
            w.incremental()
            self.assertEqual(core.envelopes[0]['idempotency_key'],
                             gmail.email_envelope(msg,NOW.isoformat(),account_ref='a@example.edu')['idempotency_key'])

    def test_shared_state_switch_accounts_preserves_separate_read_lineages(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);msg=message('m','No dated item')
            a=watch.Watcher(Api(msg),Core(),watch.State(root/'state.json'),Model({'items':[]}),now=lambda:NOW,account='a@example.edu')
            a.read_university(['m'])
            bmodel=Model({'items':[]})
            b=watch.Watcher(Api(msg),Core(),watch.State(root/'state.json'),bmodel,now=lambda:NOW,account='b@example.edu')
            self.assertEqual(b.read_university(['m'])['read'],1)
            self.assertEqual(len(bmodel.calls),1)
            again=watch.Watcher(Api(msg),Core(),watch.State(root/'state.json'),Model(),now=lambda:NOW,account='a@example.edu')
            self.assertEqual(again.read_university(['m'])['read'],0)
