"""Google Workspace MCP over a fake Hermes google-workspace skill: tool calls reach the
skill's own functions, errors come back as isError, bulk changes preview before acting,
and nothing that touches the server's files is exposed."""
import json
import sys
import types
import unittest

from adapters.google_workspace_mcp import mcp_server as m


def fake_skill():
    calls = []
    skill = types.SimpleNamespace(calls=calls)

    def recorder(name, output):
        def fn(args):
            calls.append((name, vars(args)))
            print(json.dumps(output))
        return fn

    skill.gmail_search = recorder("gmail_search", [{"id": "m1", "subject": "Hi"}])
    skill.gmail_get = recorder("gmail_get", {"id": "m1", "body": "hello"})
    skill.gmail_modify = recorder("gmail_modify", {"id": "m1", "labels": ["INBOX"]})
    skill.gmail_send = recorder("gmail_send", {"status": "sent", "id": "s1"})
    skill.calendar_list = recorder("calendar_list", [])

    def broken(args):
        print("Not authenticated. Run the setup script first:", file=sys.stderr)
        sys.exit(1)
    skill.gmail_labels = broken

    skill.gmail = FakeGmail()
    skill.build_service = lambda api, version: skill.gmail
    return skill


class FakeGmail:
    """users().messages().list/batchModify and the trash batch, as googleapiclient shapes them."""

    def __init__(self, ids=None):
        self.ids = ids if ids is not None else ["m%d" % i for i in range(5)]
        self.batch_modified, self.trashed = [], []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, userId, q, maxResults, pageToken=None, includeSpamTrash=False):
        start = int(pageToken or 0)
        chunk = self.ids[start:start + maxResults]
        nxt = start + maxResults
        page = {"messages": [{"id": i} for i in chunk], "resultSizeEstimate": len(self.ids)}
        if nxt < len(self.ids):
            page["nextPageToken"] = str(nxt)
        return Exec(page)

    def batchModify(self, userId, body):
        self.batch_modified.append(body)
        return Exec({})

    def trash(self, userId, id):
        self.trashed.append(id)
        return Exec({"id": id})


class Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


def call(skill, name, arguments):
    response = m.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments}}, skill)
    result = response["result"]
    return json.loads(result["content"][0]["text"]), result["isError"]


class ToolListTest(unittest.TestCase):
    def test_lists_tools_without_server_file_access(self):
        response = m.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, fake_skill())
        names = {t["name"] for t in response["result"]["tools"]}
        self.assertIn("gmail_bulk_modify", names)
        self.assertIn("gmail_send", names)
        for forbidden in ("drive_upload", "drive_download", "drive_share", "drive_delete"):
            self.assertNotIn(forbidden, names)

    def test_account_label_names_the_mailbox_in_every_tool(self):
        response = m.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, fake_skill(),
                                    account="Monash uni mail a@monash.edu")
        tools = response["result"]["tools"]
        self.assertTrue(all(t["description"].startswith("[Monash uni mail a@monash.edu] ") for t in tools))
        self.assertFalse(m.TOOL_SPECS[0]["description"].startswith("["))  # shared specs untouched

    def test_initialize(self):
        response = m.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, fake_skill())
        self.assertEqual(response["result"]["serverInfo"]["name"], "google-workspace")


class SkillCallTest(unittest.TestCase):
    def test_search_passes_skill_arguments(self):
        skill = fake_skill()
        out, is_error = call(skill, "gmail_search", {"query": "is:unread"})
        self.assertFalse(is_error)
        self.assertEqual(out, [{"id": "m1", "subject": "Hi"}])
        self.assertEqual(skill.calls, [("gmail_search", {"query": "is:unread", "max": 10})])

    def test_search_max_is_capped(self):
        skill = fake_skill()
        call(skill, "gmail_search", {"query": "x", "max": 5000})
        self.assertEqual(skill.calls[0][1]["max"], m.SEARCH_MAX)

    def test_modify_joins_label_lists(self):
        skill = fake_skill()
        call(skill, "gmail_modify", {"message_id": "m1", "remove_labels": ["UNREAD", "INBOX"]})
        self.assertEqual(skill.calls[0][1], {"message_id": "m1", "add_labels": "", "remove_labels": "UNREAD,INBOX"})

    def test_send_fills_skill_defaults(self):
        skill = fake_skill()
        out, _ = call(skill, "gmail_send", {"to": "a@b.c", "subject": "S", "body": "B"})
        self.assertEqual(out["status"], "sent")
        self.assertEqual(skill.calls[0][1], {"to": "a@b.c", "subject": "S", "body": "B", "cc": "",
                                             "from_header": "", "html": False, "thread_id": ""})

    def test_skill_exit_becomes_error(self):
        out, is_error = call(fake_skill(), "gmail_labels", {})
        self.assertTrue(is_error)
        self.assertIn("Not authenticated", out["error"])

    def test_missing_required_argument_is_error(self):
        out, is_error = call(fake_skill(), "gmail_get", {})
        self.assertTrue(is_error)
        self.assertIn("message_id", out["error"])

    def test_unknown_tool(self):
        response = m.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                     "params": {"name": "drive_upload", "arguments": {}}}, fake_skill())
        self.assertEqual(response["error"]["code"], -32602)


class BulkTest(unittest.TestCase):
    def test_preview_changes_nothing(self):
        skill = fake_skill()
        out, is_error = call(skill, "gmail_bulk_modify", {"query": "is:unread", "remove_labels": ["UNREAD"]})
        self.assertFalse(is_error)
        self.assertEqual(out["matched"], 5)
        self.assertFalse(out["applied"])
        self.assertEqual(skill.gmail.batch_modified, [])

    def test_apply_mark_read_in_chunks(self):
        skill = fake_skill()
        skill.gmail.ids = ["m%d" % i for i in range(1200)]
        out, _ = call(skill, "gmail_bulk_modify", {"query": "is:unread", "remove_labels": ["UNREAD"],
                                                   "apply": True})
        self.assertTrue(out["applied"])
        self.assertEqual(out["changed"], 1200)
        self.assertEqual([len(b["ids"]) for b in skill.gmail.batch_modified], [1000, 200])
        self.assertEqual(skill.gmail.batch_modified[0]["removeLabelIds"], ["UNREAD"])

    def test_limit_caps_matches(self):
        skill = fake_skill()
        skill.gmail.ids = ["m%d" % i for i in range(9000)]
        out, _ = call(skill, "gmail_bulk_modify", {"query": "in:inbox", "add_labels": ["TRASH"],
                                                   "apply": True})
        self.assertEqual(out["changed"], m.TRASH_LIMIT)
        self.assertTrue(out["more_remaining"])
        self.assertEqual(skill.gmail.batch_modified, [])  # TRASH goes through messages.trash
        self.assertEqual(len(skill.gmail.trashed), m.TRASH_LIMIT)

    def test_label_limit_caps_matches(self):
        skill = fake_skill()
        skill.gmail.ids = ["m%d" % i for i in range(m.BULK_LIMIT + 10)]
        out, _ = call(skill, "gmail_bulk_modify", {"query": "is:unread", "remove_labels": ["UNREAD"],
                                                   "apply": True})
        self.assertEqual(out["changed"], m.BULK_LIMIT)
        self.assertTrue(out["more_remaining"])

    def test_needs_a_label_change(self):
        _, is_error = call(fake_skill(), "gmail_bulk_modify", {"query": "x"})
        self.assertTrue(is_error)


class ServeTest(unittest.TestCase):
    def test_skill_prints_do_not_corrupt_protocol_stream(self):
        import io
        out = io.StringIO()
        request = {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                   "params": {"name": "gmail_get", "arguments": {"message_id": "m1"}}}
        m.serve(fake_skill(), io.StringIO(json.dumps(request) + "\n"), out)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["id"], 9)


class ReadOnlyHintTests(unittest.TestCase):
    def test_only_reading_tools_are_marked_read_only(self):
        tools = {t["name"]: t for t in m.handle_message({"id": 1, "method": "tools/list"}, None)["result"]["tools"]}
        writes = {"gmail_send", "gmail_reply", "gmail_modify", "gmail_bulk_modify", "calendar_create", "calendar_delete"}
        self.assertEqual({n for n, t in tools.items() if not t["annotations"]["readOnlyHint"]}, writes)
        self.assertTrue(tools["gmail_search"]["annotations"]["readOnlyHint"])


class ReadOnlyModeTests(unittest.TestCase):
    """GWS_READ_ONLY=1 (the unattended cron brief): only reading tools exist."""

    def test_lists_only_reading_tools(self):
        tools = m.handle_message({"id": 1, "method": "tools/list"}, None, read_only=True)["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, m.READ_ONLY)

    def test_refuses_writes_without_reaching_the_skill(self):
        skill = fake_skill()
        for name, args in (("gmail_send", {"to": "a@b.c", "subject": "S", "body": "B"}),
                           ("gmail_bulk_modify", {"query": "x", "remove_labels": ["UNREAD"]})):
            response = m.handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                         "params": {"name": name, "arguments": args}}, skill, read_only=True)
            self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(skill.calls, [])

    def test_reads_still_work(self):
        skill = fake_skill()
        response = m.handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                     "params": {"name": "gmail_search", "arguments": {"query": "in:sent"}}},
                                    skill, read_only=True)
        self.assertFalse(response["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
