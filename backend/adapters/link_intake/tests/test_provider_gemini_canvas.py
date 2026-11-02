"""Authored tiny Canvas counterexamples; no public conversation/source copies."""
import hashlib
import json
import unittest
from adapters.link_intake.providers import gemini
from adapters.link_intake.tests.test_provider_gemini import SID, wire


def canvas_wire(slot=None):
    rows = json.loads(wire().decode()[5:])
    payload = json.loads(rows[0][2])
    candidate = payload[0][1][0][3][0][0]
    candidate.extend([None] * (31-len(candidate)))
    node = ['opaque.html', 'opaque-uuid', 'Example Canvas', None,
            '```html\r\n<p>中文</p>\r\n```', [], None, None,
            [[[None, None, None, ['<p>Earlier</p>', 'html']]]],
            'example.html', 2, None, False, None, ['<p>Different</p>', 'html']]
    candidate[30] = [node] if slot is None else slot
    rows[0][2] = json.dumps(payload, ensure_ascii=False)
    return (wire().decode()[:5] + json.dumps(rows, ensure_ascii=False)).encode()


class CanvasTests(unittest.TestCase):
    def test_whitespace_and_empty_strings_keep_every_source_position(self):
        paths = ([4], [8, 0, 0, 3, 0], [14, 0])
        for slot_path in paths:
            for text in (' \r\n\t', ''):
                with self.subTest(path=slot_path, text=repr(text)):
                    rows = json.loads(canvas_wire().decode()[5:])
                    payload = json.loads(rows[0][2])
                    node = payload[0][1][0][3][0][0][30][0]
                    target = node
                    for index in slot_path[:-1]:
                        target = target[index]
                    target[slot_path[-1]] = text
                    rows[0][2] = json.dumps(payload)
                    raw = (wire().decode()[:5] + json.dumps(rows)).encode()
                    parsed = gemini.parse_batchexecute(raw, SID)
                    canvas = parsed['canvases'][0]
                    self.assertEqual(len(canvas['variants']), 3)
                    variant = next(v for v in canvas['variants']
                                   if v['source_path'] == [0, 3, 0, 0, 30, 0] + slot_path)
                    self.assertEqual(variant['text'], text)
                    self.assertEqual(variant['text'].encode('utf-8'), text.encode('utf-8'))
                    self.assertEqual(variant['bytes'], len(text.encode('utf-8')))
                    self.assertEqual(variant['sha256'], hashlib.sha256(text.encode('utf-8')).hexdigest())
                    self.assertEqual(canvas['variant_semantics'], 'unknown')
                    self.assertEqual(canvas['source_snapshot_sha256'], hashlib.sha256(raw).hexdigest())
                    self.assertNotIn('canvas_source_slot_unmapped', parsed['warnings'])
                    self.assertIn('\n' + text + '\n', gemini.to_markdown(parsed))

    def test_three_variants_exact_hash_turn_binding_and_unknown_semantics(self):
        raw = canvas_wire()
        parsed = gemini.parse_batchexecute(raw, SID)
        self.assertIn('canvases', parsed)
        c = parsed['canvases'][0]
        self.assertEqual(c['turn_index'], 0)
        self.assertEqual(c['opaque_id'], 'opaque.html')
        self.assertEqual(c['opaque_uuid'], 'opaque-uuid')
        self.assertEqual(c['variant_semantics'], 'unknown')
        self.assertEqual(c['source_snapshot_sha256'], hashlib.sha256(raw).hexdigest())
        texts = ['```html\r\n<p>中文</p>\r\n```', '<p>Earlier</p>', '<p>Different</p>']
        self.assertEqual([v['text'] for v in c['variants']], texts)
        for v, text in zip(c['variants'], texts):
            self.assertEqual(v['sha256'], hashlib.sha256(text.encode()).hexdigest())
            self.assertEqual(v['bytes'], len(text.encode()))
        self.assertEqual([v['source_path'][-1] for v in c['variants']], [4, 0, 0])
        md = gemini.to_markdown(parsed)
        self.assertIn(texts[0], md)
        self.assertIn('variant semantics: unknown', md)
        self.assertIn('````html', md)
        completeness = gemini.original_completeness(raw, SID)
        self.assertIn('canvas_version_semantics_unverified', completeness['missing_reasons'])
        self.assertEqual(completeness['media']['status'], 'unknown')

    def test_populated_malformed_canvas_marks_partial_instead_of_false_complete(self):
        raw = canvas_wire([42])
        parsed = gemini.parse_batchexecute(raw, SID)
        self.assertIn('canvas_schema_unmapped', parsed['warnings'])
        self.assertEqual(gemini.original_completeness(raw, SID)['text']['status'], 'partial')

    def test_malformed_source_slot_does_not_hide_other_variants(self):
        rows = json.loads(canvas_wire().decode()[5:]); payload = json.loads(rows[0][2])
        payload[0][1][0][3][0][0][30][0][4] = {'not': 'source'}
        rows[0][2] = json.dumps(payload)
        raw = (wire().decode()[:5] + json.dumps(rows)).encode()
        parsed = gemini.parse_batchexecute(raw, SID)
        self.assertIn('canvases', parsed)
        self.assertEqual(len(parsed['canvases'][0]['variants']), 2)
        self.assertIn('canvas_source_slot_unmapped', parsed['warnings'])

    def test_distinct_equal_occurrences_and_long_fence_preserved(self):
        rows=json.loads(canvas_wire().decode()[5:]); p=json.loads(rows[0][2])
        node=p[0][1][0][3][0][0][30][0]; source='```html\n<p>```````</p>\n```'
        node[4]=node[14][0]=source;rows[0][2]=json.dumps(p)
        parsed=gemini.parse_batchexecute((wire().decode()[:5]+json.dumps(rows)).encode(),SID)
        self.assertIn('canvases', parsed)
        self.assertEqual(len(parsed['canvases'][0]['variants']),3)
        self.assertEqual(gemini.to_markdown(parsed).count(source),2)
        self.assertIn('````````html',gemini.to_markdown(parsed))

    def test_all_turn_node_group_positions_retained_without_deduplication(self):
        rows = json.loads(canvas_wire().decode()[5:])
        payload = json.loads(rows[0][2])
        turns = payload[0][1]
        first = turns[0][3][0][0][30][0]
        first[8].append([first[8][0][0], first[8][0][0]])
        turns[0][3][0][0][30].append(first)
        answer = turns[1][3][0][0]
        answer.extend([None] * (31 - len(answer)))
        answer[30] = [first]
        rows[0][2] = json.dumps(payload)
        raw = (wire().decode()[:5] + json.dumps(rows)).encode()
        parsed = gemini.parse_batchexecute(raw, SID)
        self.assertEqual([c['turn_index'] for c in parsed['canvases']], [0, 0, 1])
        for c in parsed['canvases']:
            self.assertEqual(len(c['variants']), 5)
            for v in c['variants']:
                node = turns
                for index in v['source_path']:
                    node = node[index]
                self.assertEqual(v['text'].encode(), node.encode())
            self.assertEqual(c['variants'][2]['source_path'][-5:], [8, 1, 0, 3, 0])
            self.assertEqual(c['variants'][3]['source_path'][-5:], [8, 1, 1, 3, 0])

    def test_populated_null_source_pairs_mark_partial(self):
        rows = json.loads(canvas_wire().decode()[5:])
        payload = json.loads(rows[0][2])
        node = payload[0][1][0][3][0][0][30][0]
        node[8][0][0][3][0] = None
        node[14][0] = None
        rows[0][2] = json.dumps(payload)
        raw = (wire().decode()[:5] + json.dumps(rows)).encode()
        self.assertEqual(len(gemini.parse_batchexecute(raw, SID)['canvases'][0]['variants']), 1)
        self.assertEqual(gemini.original_completeness(raw, SID)['text']['status'], 'partial')
