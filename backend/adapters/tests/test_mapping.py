import unittest

from assisthub_core import contracts as c
from adapters.mapping import map_whatsapp_message, map_moodle_assignment, map_attendance_code

NOW = "2026-09-22T08:00:00+00:00"


class WhatsAppMappingTest(unittest.TestCase):
    # Row shape mirrors the params bound in vps/opt-assisthub/collector/collector.mjs
    # storeMessage()'s wa_messages INSERT.
    def row(self, **overrides):
        row = {
            "chat_jid": "1203630@g.us",
            "external_message_id": "3EB0ABCDEF",
            "sender_external_id": "60123456789@s.whatsapp.net",
            "sender_name": "Alice",
            "text_body": "hello group",
            "sent_at": "2026-09-22T07:55:00+00:00",
            "message_type": "conversation",
            "has_media": False,
        }
        row.update(overrides)
        return row

    def test_source_event_id_is_chat_jid_colon_message_id(self):
        env = map_whatsapp_message(self.row(), observed_at=NOW)
        self.assertEqual(env["source_event_id"], "1203630@g.us:3EB0ABCDEF")
        self.assertEqual(env["idempotency_key"], "whatsapp:1203630@g.us:3EB0ABCDEF")
        self.assertEqual(env["source"], "whatsapp")
        self.assertEqual(env["kind"], "message")

    def test_occurred_at_defaults_to_row_sent_at(self):
        env = map_whatsapp_message(self.row(), observed_at=NOW)
        self.assertEqual(env["occurred_at"], "2026-09-22T07:55:00+00:00")

    def test_payload_carries_text_and_sender(self):
        env = map_whatsapp_message(self.row(), observed_at=NOW)
        self.assertEqual(env["payload"]["text_body"], "hello group")
        self.assertEqual(env["payload"]["sender_name"], "Alice")
        c.validate_envelope(env)  # contract-valid end to end

    def test_missing_sender_name_maps_to_none(self):
        env = map_whatsapp_message(self.row(sender_name=None), observed_at=NOW)
        self.assertIsNone(env["payload"]["sender_name"])


class MoodleMappingTest(unittest.TestCase):
    # Item shape mirrors the `item` objects built in the Moodle collector.mjs
    # scrape() before saveSnapshot()'s assignments INSERT.
    def item(self, **overrides):
        item = {
            "externalId": "778899",
            "courseExternalId": "445566",
            "title": "Assignment 2: Literature Review",
            "url": "https://learning.example.edu/mod/assign/view.php?id=778899",
            "dueAt": "2026-10-01T13:00:00+00:00",
            "dueText": "Thursday, 1 October 2026, 1:00 PM",
            "submissionStatus": "No attempt",
        }
        item.update(overrides)
        return item

    def test_source_event_id_is_external_assignment_id(self):
        env = map_moodle_assignment(self.item(), observed_at=NOW)
        self.assertEqual(env["source_event_id"], "778899")
        self.assertEqual(env["source"], "moodle")
        self.assertEqual(env["kind"], "assignment")

    def test_occurred_at_defaults_to_due_at(self):
        env = map_moodle_assignment(self.item(), observed_at=NOW)
        self.assertEqual(env["occurred_at"], "2026-10-01T13:00:00+00:00")

    def test_null_due_at_is_null_occurred_at_not_substituted(self):
        env = map_moodle_assignment(self.item(dueAt=None), observed_at=NOW)
        self.assertIsNone(env["occurred_at"])

    def test_payload_carries_course_and_status(self):
        env = map_moodle_assignment(self.item(), observed_at=NOW)
        self.assertEqual(env["payload"]["course_external_id"], "445566")
        self.assertEqual(env["payload"]["submission_status"], "No attempt")
        c.validate_envelope(env)


class AttendanceMappingTest(unittest.TestCase):
    # Row shape mirrors the params bound in extractor/attendance/pipeline.py's
    # attendance_codes INSERT (write_codes()).
    def row(self, **overrides):
        row = {
            "teaching_period": "S2 2026",
            "course_code": "MGW3681",
            "week": 7,
            "activity_type": "Tutorial",
            "tutorial_group": "3",
            "tutorial_group_raw": "Tut 3",
            "class_date": "2026-09-08",
            "class_time": "10:00-11:00",
            "attendance_code": "4471",
            "confidence": 0.97,
            "status": "verified",
            "source_kind": "moodle_text",
            "source_post_url": "https://learning.example.edu/mod/forum/discuss.php?d=1",
            "source_asset_url": "https://learning.example.edu/mod/forum/discuss.php?d=1#p1",
            "source_asset_sha256": "a" * 64,
            "source_modified_at": "2026-09-08T09:00:00+00:00",
        }
        row.update(overrides)
        return row

    def test_source_event_id_matches_unique_constraint_key(self):
        env = map_attendance_code(self.row(), observed_at=NOW)
        self.assertEqual(env["source_event_id"], "S2 2026:MGW3681:7:Tutorial:3")
        self.assertEqual(env["source"], "attendance")
        self.assertEqual(env["kind"], "attendance_code")

    def test_occurred_at_defaults_to_source_modified_at(self):
        env = map_attendance_code(self.row(), observed_at=NOW)
        self.assertEqual(env["occurred_at"], "2026-09-08T09:00:00+00:00")

    def test_missing_source_modified_at_is_null_occurred_at(self):
        env = map_attendance_code(self.row(source_modified_at=None), observed_at=NOW)
        self.assertIsNone(env["occurred_at"])

    def test_payload_carries_code_and_confidence(self):
        env = map_attendance_code(self.row(), observed_at=NOW)
        self.assertEqual(env["payload"]["attendance_code"], "4471")
        self.assertEqual(env["payload"]["confidence"], 0.97)
        c.validate_envelope(env)


if __name__ == "__main__":
    unittest.main()
