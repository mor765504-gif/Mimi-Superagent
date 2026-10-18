"""Authored minimal snapshot schema; no private sessions or live claim."""
import hashlib, json, unittest
from adapters.link_intake.providers import claude
from adapters.link_intake.errors import ProviderResolutionError
SID = '11111111-2222-4333-8444-555555555555'

def snapshot(extra=None):
    value = {'uuid': SID, 'name': 'Example', 'chat_messages': [{'sender': 'human', 'content': [{'type': 'text', 'text': 'Example prompt'}]}, {'sender': 'assistant', 'content': [{'type': 'text', 'text': 'Example answer'}, {'type': 'tool_use', 'name': 'artifacts', 'input': {'command': 'create', 'id': 'example', 'title': 'Demo', 'type': 'text/html', 'content': '<h1>Demo</h1>'}}, {'type': 'tool_use', 'name': 'artifacts', 'input': {'command': 'update', 'id': 'example', 'old_str': 'Demo', 'new_str': 'Updated'}}]}]}
    if extra:
        value['chat_messages'][-1]['content'].append(extra)
    return json.dumps(value).encode()

class ClaudeSnapshotTests(unittest.TestCase):

    def test_snapshot_messages_and_artifact_source(self):
        p = claude.parse_snapshot(snapshot(), SID)
        self.assertEqual(len(p['messages']), 2)
        self.assertEqual(p['artifacts'][0]['content'], '<h1>Updated</h1>')
        self.assertEqual(p['artifacts'][0]['status'], 'source_captured')
        self.assertIn('<h1>Updated</h1>', claude.to_markdown(p))

    def test_unknown_block_retained_and_partial(self):
        raw = snapshot({'type': 'future_block', 'payload': {'example': 1}})
        p = claude.parse_snapshot(raw, SID)
        self.assertEqual(p['messages'][-1]['blocks'][-1]['type'], 'future_block')
        c = claude.original_completeness(raw, SID)
        self.assertEqual(c['text']['status'], 'partial')
        self.assertEqual(c['source_snapshot_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertIn('unknown_content_block', c['missing_reasons'])
        self.assertEqual(c['attachments']['status'], 'unavailable')

    def test_ambiguous_update_partial(self):
        value = json.loads(snapshot())
        value['chat_messages'][-1]['content'][-1]['input']['old_str'] = 'absent'
        p = claude.parse_snapshot(json.dumps(value).encode(), SID)
        self.assertEqual(p['artifacts'][0]['status'], 'partial')
        self.assertIn('artifact_update_match_invalid:example', p['warnings'])

    def test_shell_empty_duplicate_keys_and_identity_refuse(self):
        for raw in [b'<html>shell</html>', b'{"chat_messages":[]}', b'{"uuid":"x","uuid":"y"}', snapshot()[:-1]]:
            with self.assertRaises(ProviderResolutionError):
                claude.parse_snapshot(raw, SID)
        value = json.loads(snapshot())
        value['snapshot_uuid'] = 'different'
        with self.assertRaises(ProviderResolutionError):
            claude.parse_snapshot(json.dumps(value).encode(), SID)

    def test_conversation_uuid_does_not_claim_snapshot_identity(self):
        value = json.loads(snapshot())
        value['uuid'] = 'conversation-id-is-different'
        self.assertEqual(claude.parse_snapshot(json.dumps(value).encode(), SID)['id'], SID)
        value['snapshot_uuid'] = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        with self.assertRaises(ProviderResolutionError):
            claude.parse_snapshot(json.dumps(value).encode(), SID)

    def test_empty_human_and_unmapped_tool_are_not_text_complete(self):
        value = json.loads(snapshot())
        value['chat_messages'][0]['content'][0]['text'] = '   '
        with self.assertRaises(ProviderResolutionError):
            claude.parse_snapshot(json.dumps(value).encode(), SID)
        raw = snapshot({'type': 'tool_use', 'name': 'future_tool', 'input': {'field': 'value'}})
        self.assertEqual(claude.original_completeness(raw, SID)['text']['status'], 'partial')

    def test_artifact_and_tool_blocks_export_as_nonexecuting_fenced_source(self):
        source = '  <h1>示例</h1>\n<script>alert("example")</script>\n```\n`````html\n  '
        value = json.loads(snapshot())
        blocks = value['chat_messages'][-1]['content']
        blocks[1]['input']['content'] = source
        del blocks[2]
        blocks.append({'type': 'tool_result', 'name': 'example', 'content': [
            {'text': '<script>example()</script> ``` `````'}]})
        canonical = claude.parse_snapshot(json.dumps(value).encode(), SID)
        markdown = claude.to_markdown(canonical)
        self.assertIn('``````html\n' + source + '\n``````', markdown)
        self.assertIn('``````json\n' + json.dumps(blocks[1], ensure_ascii=False, indent=2) + '\n``````', markdown)
        self.assertIn('``````json\n' + json.dumps(blocks[2], ensure_ascii=False, indent=2) + '\n``````', markdown)
        fence = None
        outside = []
        import re
        for line in markdown.splitlines():
            if fence is None:
                match = re.fullmatch(r'(`{3,})([a-z]*)', line)
                if match:
                    fence = match[1]
                else:
                    outside.append(line)
            elif line == fence:
                fence = None
        self.assertIsNone(fence)
        self.assertNotIn('<h1>', '\n'.join(outside))
        self.assertNotIn('<script>', '\n'.join(outside))

    def test_unknown_artifact_mime_cannot_inject_fence_language(self):
        value = json.loads(snapshot())
        blocks = value['chat_messages'][-1]['content']
        blocks[1]['input']['type'] = 'unknown\n<script>example()</script>'
        blocks[1]['input']['content'] = '<h1>Example</h1>'
        del blocks[2]
        markdown = claude.to_markdown(claude.parse_snapshot(json.dumps(value).encode(), SID))
        self.assertIn('## Artifact source: Demo\n\n```\n<h1>Example</h1>\n```', markdown)
