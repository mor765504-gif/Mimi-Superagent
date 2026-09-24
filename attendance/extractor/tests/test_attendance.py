import hashlib
import io
import json
import sys
import unittest
import urllib.error
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from attendance.docx_map import DocxError, map_docx  # noqa: E402
from attendance.documents import DocumentUnreadable, export_urls, fetch_docx  # noqa: E402
from attendance.query import compute_course_view  # noqa: E402
from attendance.text_parser import parse_post_text  # noqa: E402
from attendance.validate import (Candidate, contiguous_calendar, decide_code_write, merge_consensus, normalize_group,  # noqa: E402
                                 parse_class_date, validate_extraction)
from attendance.vision import SCHEMA, DeepSeekVisionClient, VisionClient, VisionFailure  # noqa: E402
from fixtures_builder import MGW3681_ORDER, build_docx, tiny_png  # noqa: E402

CAL = contiguous_calendar(date(2026, 7, 27))

# Transcription of the real MGW3681 Week 7 table (docx media image5.png).
MGW_WEEK7_ROWS = [
    ('Tutorial', 'Tuesday, 8 Sep', '01', '12:00PM', 'CMZQB'),
    ('Tutorial', 'Tuesday, 8 Sep', '05', '12:00PM', 'GK7ZT'),
    ('Tutorial', 'Tuesday, 8 Sep', '02', '4:00PM', 'FSHKR'),
    ('Tutorial', 'Tuesday, 8 Sep', '06', '4:00PM', '3GM2K'),
    ('Tutorial', 'Tuesday, 8 Sep', '07', '6:00PM', '585MX'),
    ('Tutorial', 'Wednesday, 9 Sep', '03', '10:00AM', 'VXRJF'),
]


def vision_payload(rows, confidence=1.0):
    return {'is_attendance_table': True, 'notes': '', 'rows': [
        {'course_code': None, 'week': None, 'date': d, 'activity_type': a, 'tutorial_group': g, 'class_time': t,
         'attendance_code': c, 'confidence': confidence} for a, d, g, t, c in rows]}


def validate(payload, week_hint=7, course='MGW3681', source='docx_heading'):
    return validate_extraction(payload, course_code=course, week_hint=week_hint, week_hint_source=source, period_year=2026, calendar=CAL)


class DocxMappingTests(unittest.TestCase):
    def test_E_week_headings_map_to_following_images(self):
        mapped = map_docx(build_docx({1: 'a.png', 2: 'b.png'}))
        self.assertEqual([(i.week, i.media_path) for i in mapped.images], [(1, 'word/media/a.png'), (2, 'word/media/b.png')])
        self.assertEqual(mapped.headings, [1, 2])

    def test_F_media_filenames_in_non_week_order(self):
        data = build_docx(MGW3681_ORDER)
        mapped = map_docx(data)
        self.assertEqual({i.week: i.media_path.split('/')[-1] for i in mapped.images}, MGW3681_ORDER)

    def test_MGW3681_week7_selected_by_document_position_not_image7(self):
        data = build_docx(MGW3681_ORDER, media_bytes={name: tiny_png(week) for week, name in MGW3681_ORDER.items()})
        mapped = map_docx(data)
        week7 = mapped.for_week(7)
        self.assertEqual(len(week7), 1)
        self.assertEqual(week7[0].media_path, 'word/media/image5.png')
        self.assertEqual(week7[0].bytes, tiny_png(7))
        self.assertEqual(week7[0].position, 6)  # 7th image in document order
        image7 = next(i for i in mapped.images if i.media_path.endswith('image7.png'))
        self.assertEqual(image7.week, 2)
        self.assertNotEqual(hashlib.sha256(week7[0].bytes).hexdigest(), hashlib.sha256(image7.bytes).hexdigest())

    def test_invalid_docx_is_an_error_not_empty(self):
        with self.assertRaises(DocxError):
            map_docx(b'<html>sign in</html>')


class ValidationTests(unittest.TestCase):
    def test_mgw_week7_table_validates_and_group_normalises(self):
        v = validate(vision_payload(MGW_WEEK7_ROWS))
        self.assertIsNone(v.structural_error)
        mine = next(c for c in v.candidates if c.tutorial_group == '3')
        self.assertEqual((mine.attendance_code, mine.status, mine.class_date, mine.week), ('VXRJF', 'verified', date(2026, 9, 9), 7))
        self.assertEqual(mine.tutorial_group_raw, '03')

    def test_G_uncertain_characters_are_never_verified(self):
        v = validate(vision_payload([('Tutorial', 'Tuesday, 8 Sep', '03', '10:00AM', 'VXR?F')], confidence=0.6))
        self.assertTrue(v.needs_retry)
        self.assertEqual(v.candidates[0].status, 'ambiguous')
        self.assertIn('uncertain_characters', v.candidates[0].notes)

    def test_G_O_vs_0_low_confidence_is_ambiguous_even_without_question_mark(self):
        v = validate(vision_payload([('Tutorial', 'Tuesday, 8 Sep', '03', '10:00AM', 'C0ZQB')], confidence=0.8))
        self.assertFalse(v.needs_retry)
        self.assertEqual(v.candidates[0].status, 'ambiguous')

    def test_structurally_invalid_output_requests_retry(self):
        self.assertEqual(validate({'rows': 'nope'}).structural_error, 'rows_missing')
        bad = vision_payload([('Tutorial', 'x', None, 'x', 'ABCDE')])
        self.assertEqual(validate(bad).structural_error, 'row_0_group_missing')

    def test_week_conflict_with_visible_dates(self):
        v = validate(vision_payload([('Tutorial', 'Tuesday, 11 Aug', '03', '10:00AM', 'ABCDE')]), week_hint=7)
        self.assertEqual(v.candidates[0].status, 'ambiguous')
        self.assertIn('week_conflict', v.candidates[0].notes)

    def test_rows_spilling_into_next_week_use_their_own_date(self):
        # Real MGM3782 Week 7 image: ends with next Monday's (14 Sep) rows.
        rows = [('Tutorial', 'Monday, 7 Sep', '06', '8:00AM', 'ZYJ2N'), ('Tutorial', 'Thursday, 10 Sep', '03', '2:00PM', 'UZ4Z4'),
                ('Tutorial', 'Monday, 14 Sep', '06', '8:00AM', 'RXTP9')]
        v = validate(vision_payload(rows), week_hint=7, course='MGM3782', source='post_title')
        got = sorted((c.week, c.tutorial_group, c.attendance_code, c.status) for c in v.candidates)
        self.assertEqual(got, [(7, '3', 'UZ4Z4', 'verified'), (7, '6', 'ZYJ2N', 'verified'), (8, '6', 'RXTP9', 'verified')])

    def test_week_derived_from_dates_when_no_hint(self):
        v = validate(vision_payload([('Tutorial', 'Monday, 14 Sep', 'T10', '9:00AM', 'K2P9Q')]), week_hint=None, course='MKW1120')
        self.assertEqual(v.candidates[0].week, 8)
        self.assertEqual(v.candidates[0].tutorial_group, '10')

    def test_not_attendance_image(self):
        v = validate({'is_attendance_table': False, 'rows': [], 'notes': 'logo'})
        self.assertFalse(v.is_attendance)
        self.assertEqual(v.candidates, [])

    def test_group_and_date_normalisation(self):
        self.assertEqual([normalize_group(x) for x in ['03', 'T3', 'Tutorial 3', 'TG 03', '10']], ['3', '3', '3', '3', '10'])
        self.assertEqual(parse_class_date('17.8.2026', 2026), date(2026, 8, 17))
        self.assertEqual(parse_class_date('2026-09-08', 2026), date(2026, 9, 8))


class ConsensusTests(unittest.TestCase):
    ROWS = [('Tutorial', 'Monday, 27 Jul', '19', '10:00AM', 'TKWV2'), ('Tutorial', 'Monday, 27 Jul', '14', '8:00AM', 'E2ZDN')]

    def read(self, rows):
        return validate(vision_payload(rows), week_hint=1, course='MKW1120', source='post_body')

    def test_agreeing_reads_verify(self):
        merged, more = merge_consensus([self.read(self.ROWS), self.read(self.ROWS)])
        self.assertFalse(more)
        self.assertTrue(all(c.status == 'verified' for c in merged.candidates))

    def test_real_transposition_TKWV2_vs_TKVW2_is_not_verified_until_majority(self):
        wrong = [('Tutorial', 'Monday, 27 Jul', '19', '10:00AM', 'TKVW2'), self.ROWS[1]]
        merged, more = merge_consensus([self.read(self.ROWS), self.read(wrong)])
        t19 = next(c for c in merged.candidates if c.tutorial_group == '19')
        self.assertTrue(more)
        self.assertEqual(t19.status, 'ambiguous')
        merged, more = merge_consensus([self.read(self.ROWS), self.read(wrong), self.read(self.ROWS)])
        t19 = next(c for c in merged.candidates if c.tutorial_group == '19')
        self.assertEqual((t19.attendance_code, t19.status), ('TKWV2', 'verified'))
        self.assertFalse(more)

    def test_hesitant_read_outvoted_by_two_confident_identical_reads(self):
        rows = [('Tutorial', 'Thursday, 17 Sep', '03', '2:00PM', '87B7R')]
        hesitant = validate(vision_payload(rows, confidence=0.95), week_hint=8, course='MGM3782')
        sure = validate(vision_payload(rows), week_hint=8, course='MGM3782')
        merged, _ = merge_consensus([hesitant, sure])
        self.assertEqual(merged.candidates[0].status, 'ambiguous')  # only one confident read
        merged, _ = merge_consensus([hesitant, sure, sure])
        self.assertEqual((merged.candidates[0].attendance_code, merged.candidates[0].status), ('87B7R', 'verified'))

    def test_read_that_skips_the_table_forces_tiebreak(self):
        empty = validate({'is_attendance_table': False, 'rows': [], 'notes': ''}, week_hint=4, course='MKW1120')
        merged, more = merge_consensus([empty, self.read(self.ROWS)])
        self.assertTrue(more)
        self.assertTrue(all(c.status == 'ambiguous' for c in merged.candidates))

    def test_structurally_invalid_read_does_not_vote(self):
        merged, more = merge_consensus([validate({'rows': 'x'}), self.read(self.ROWS)])
        self.assertTrue(more)
        self.assertTrue(all(c.status == 'ambiguous' for c in merged.candidates))


class TextParserTests(unittest.TestCase):
    def test_A_code_directly_in_html_table(self):
        payload = parse_post_text('Codes below', [[['Tutorial Group', 'Date', 'Time', 'Attendance Code'], ['T05', '15 Sep', '2pm', 'QW7RT']]])
        v = validate(payload, week_hint=8, course='BTW3201', source='post_title')
        self.assertEqual([(c.tutorial_group, c.attendance_code, c.status) for c in v.candidates], [('5', 'QW7RT', 'verified')])

    def test_A_code_directly_in_text_line(self):
        payload = parse_post_text('Dear students\nTutorial 3 attendance code: HX4LM\nRegards', [])
        self.assertEqual(payload['rows'][0]['attendance_code'], 'HX4LM')

    def test_plain_announcement_without_codes(self):
        payload = parse_post_text('Enclosed week 8 attendance code.\nRegards', [])
        self.assertEqual(payload['rows'], [])


class CodeWriteDecisionTests(unittest.TestCase):
    def cand(self, code, status='verified'):
        return Candidate('MGM3782', 8, 'Tutorial', '3', '03', None, None, code, 1.0, status)

    def test_I_same_code_seen_again_is_touch(self):
        self.assertEqual(decide_code_write({'attendance_code': 'ABCDE', 'status': 'verified'}, self.cand('ABCDE'), existing_asset_live=True)[0], 'touch')

    def test_J_changed_code_records_previous(self):
        self.assertEqual(decide_code_write({'attendance_code': 'ABCDE', 'status': 'verified', 'previous_code': None}, self.cand('ABCDF'), existing_asset_live=False),
                         ('update', 'ABCDE'))

    def test_verified_not_downgraded_by_uncertain_reread(self):
        self.assertEqual(decide_code_write({'attendance_code': 'ABCDE', 'status': 'verified'}, self.cand('ABC?E', 'ambiguous'), existing_asset_live=True)[0], 'keep')


class QueryStateTests(unittest.TestCase):
    MY = [{'course_code': 'MGW3681', 'activity_type': 'Tutorial', 'tutorial_group': '3'}]

    def code(self, group, code, status='verified'):
        return {'activity_type': 'Tutorial', 'tutorial_group': group, 'tutorial_group_raw': group, 'attendance_code': code, 'status': status,
                'confidence': 1.0, 'class_date': date(2026, 9, 9), 'class_time': '10:00AM', 'validation_notes': [], 'source_kind': 'docx_image',
                'source_post_url': 'p', 'source_asset_url': 'u', 'source_asset_sha256': 's', 'extracted_at': datetime(2026, 9, 13, tzinfo=timezone.utc)}

    def asset(self, fetch='fetched', status='extracted', kind='moodle_image', error=None):
        return {'source_kind': kind, 'fetch_status': fetch, 'fetch_error': error, 'extraction_status': status, 'extraction_error': None}

    def test_verified_code_for_my_group(self):
        view = compute_course_view('MGW3681', 7, self.MY, [self.code('1', 'CMZQB'), self.code('3', 'VXRJF')], [self.asset()], [], [])
        self.assertEqual((view['state'], view['attendance_code']), ('code_verified', 'VXRJF'))

    def test_group_unknown_returns_all_candidates_without_guessing(self):
        view = compute_course_view('MGW3681', 7, [], [self.code('1', 'CMZQB'), self.code('3', 'VXRJF')], [self.asset()], [], [])
        self.assertEqual(view['state'], 'group_unknown')
        self.assertTrue(view['needs_group_mapping'])
        self.assertIsNone(view['attendance_code'])
        self.assertEqual(len(view['candidates']), 2)

    def test_H_unreadable_resource_is_not_no_code(self):
        view = compute_course_view('BTW3201', 8, self.MY, [], [self.asset('unreadable', 'resource_unreadable', error='image_fetch_failed:403')], [], [{'post_url': 'x'}])
        self.assertEqual(view['state'], 'resource_unreadable')
        self.assertIsNone(view['attendance_code'])

    def test_ambiguous_my_row_not_presented_as_code(self):
        view = compute_course_view('MGW3681', 7, self.MY, [self.code('3', 'VXR?F', 'ambiguous')], [self.asset(status='extraction_ambiguous')], [], [])
        self.assertEqual(view['state'], 'extraction_ambiguous')
        self.assertIsNone(view['attendance_code'])

    def test_candidate_found_and_not_published(self):
        self.assertEqual(compute_course_view('MGM3782', 9, self.MY, [], [self.asset(status='pending')], [], [])['state'], 'candidate_found')
        doc = [{'status': 'fetched', 'error': None, 'weeks_found': [1, 2, 3, 4, 5, 6, 7], 'checked_at': datetime(2026, 9, 14, tzinfo=timezone.utc)}]
        self.assertEqual(compute_course_view('MGW3681', 8, self.MY, [], [], doc, [])['state'], 'not_published')
        bad_doc = [{'status': 'unreadable', 'error': 'http_403', 'weeks_found': [], 'checked_at': datetime(2026, 9, 14, tzinfo=timezone.utc)}]
        self.assertEqual(compute_course_view('MGW3681', 8, self.MY, [], [], bad_doc, [])['state'], 'resource_unreadable')

    def test_my_group_missing_is_ambiguous(self):
        view = compute_course_view('MGW3681', 7, self.MY, [self.code('1', 'CMZQB')], [self.asset()], [], [])
        self.assertEqual(view['state'], 'extraction_ambiguous')
        self.assertIn('my_group_row_missing_from_published_codes', view['reasons'])


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class VisionAndDocumentTransportTests(unittest.TestCase):
    def test_vision_request_uses_input_image_and_strict_schema(self):
        seen = {}

        def opener(request, timeout):
            seen['body'] = json.loads(request.data)
            out = {'id': 'resp_1', 'model': 'gpt-5.6-terra', 'status': 'completed',
                   'output': [{'content': [{'type': 'output_text', 'text': json.dumps(vision_payload(MGW_WEEK7_ROWS))}]}]}
            return FakeResponse(json.dumps(out).encode())

        client = VisionClient(base_url='https://api.openai.com', key='k', model='gpt-5.6-terra', opener=opener)
        payload, meta = client.extract(tiny_png(1), 'image/png', {'course_code': 'MGW3681'})
        content = seen['body']['input'][1]['content']
        self.assertEqual(content[1]['type'], 'input_image')
        self.assertTrue(content[1]['image_url'].startswith('data:image/png;base64,'))
        self.assertTrue(seen['body']['text']['format']['strict'])
        self.assertEqual(seen['body']['model'], 'gpt-5.6-terra')
        self.assertEqual(len(payload['rows']), 6)
        self.assertEqual(set(SCHEMA['properties']['rows']['items']['required']), set(SCHEMA['properties']['rows']['items']['properties']))

    def test_vision_http_error_is_failure_not_empty(self):
        def opener(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 503, 'x', {}, None)
        with self.assertRaises(VisionFailure) as ctx:
            VisionClient(base_url='https://api.openai.com', key='k', opener=opener).extract(tiny_png(1), 'image/png', {})
        self.assertTrue(ctx.exception.retryable)

    def test_deepseek_request_uses_image_url_and_json_mode(self):
        seen = {}

        def opener(request, timeout):
            seen['url'] = request.full_url
            seen['body'] = json.loads(request.data)
            out = {'id': 'ds_1', 'model': 'deepseek-flash', 'usage': {},
                   'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(vision_payload(MGW_WEEK7_ROWS))}}]}
            return FakeResponse(json.dumps(out).encode())

        client = DeepSeekVisionClient(base_url='https://api.deepseek.com', key='k', model='deepseek-flash', opener=opener)
        payload, meta = client.extract(tiny_png(1), 'image/png', {'course_code': 'MGW3681'})
        self.assertEqual(seen['url'], 'https://api.deepseek.com/chat/completions')
        content = seen['body']['messages'][1]['content']
        self.assertEqual(content[1]['type'], 'image_url')
        self.assertEqual(seen['body']['response_format'], {'type': 'json_object'})
        self.assertIn('"attendance_code"', seen['body']['messages'][0]['content'])
        mine = next(c for c in validate(payload).candidates if c.tutorial_group == '3')
        self.assertEqual((mine.attendance_code, mine.status), ('VXRJF', 'verified'))

    def test_deepseek_truncated_output_is_structural_error_and_402_is_quota(self):
        def truncated(request, timeout):
            return FakeResponse(json.dumps({'choices': [{'finish_reason': 'length', 'message': {'content': ''}}]}).encode())
        payload, _ = DeepSeekVisionClient(key='k', opener=truncated).extract(tiny_png(1), 'image/png', {})
        self.assertEqual(validate(payload).structural_error, 'rows_missing')

        def broke(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 402, 'Insufficient Balance', {}, None)
        with self.assertRaises(VisionFailure) as ctx:
            DeepSeekVisionClient(key='k', opener=broke).extract(tiny_png(1), 'image/png', {})
        self.assertEqual(str(ctx.exception), 'model_quota_exhausted')

    def test_H_google_doc_access_denied_is_unreadable(self):
        class Opener:
            def open(self, request, timeout):
                return FakeResponse(b'<!doctype html><title>Sign in</title>')
        with self.assertRaises(DocumentUnreadable) as ctx:
            fetch_docx('https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/edit', opener=Opener())
        self.assertIn('not_docx_probably_access_denied', str(ctx.exception))

    def test_export_urls(self):
        self.assertEqual(export_urls('https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/edit')[0],
                         'https://docs.google.com/document/d/1F__t9gNxBo_HLkO_ljfGnXxThXfZIYnS/export?format=docx')


class VisionGateTests(unittest.TestCase):
    def reason(self, kind='moodle_image', week=8, current=8, same=False, covered=False):
        from attendance.pipeline import vision_skip_reason
        return vision_skip_reason({'source_kind': kind, 'week_hint': week}, current_week=current,
                                  same_image_read=same, post_text_has_my_code=covered)

    def test_current_week_image_with_no_rule_goes_to_the_model(self):
        self.assertIsNone(self.reason())
        self.assertIsNone(self.reason(week=None))
        self.assertIsNone(self.reason(current=None, week=3))

    def test_each_rule_skips_the_model(self):
        self.assertEqual(self.reason(same=True), 'same_image_already_read')
        self.assertEqual(self.reason(week=7), 'past_week')
        self.assertEqual(self.reason(kind='docx_image', covered=True), 'post_text_has_my_code')

    def test_text_assets_are_never_gated(self):
        self.assertIsNone(self.reason(kind='moodle_text', week=1, same=True, covered=True))


if __name__ == '__main__':
    unittest.main()
