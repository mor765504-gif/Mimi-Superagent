import io
import json
import sys
import unittest
from unittest import mock

from adapters.scholar_raw import mcp_server


def rpc(*messages):
    out = io.StringIO()
    with mock.patch.object(sys, 'stdin', io.StringIO(''.join(json.dumps(m) + '\n' for m in messages))), \
            mock.patch.object(sys, 'stdout', out):
        mcp_server.main()
    return [json.loads(line) for line in out.getvalue().splitlines()]


class ScholarRawTests(unittest.TestCase):
    def test_lists_read_only_tools(self):
        init, listed = rpc({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                           {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                           {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
        self.assertEqual(init['result']['serverInfo']['name'], 'scholar-raw')
        tools = listed['result']['tools']
        self.assertEqual({t['name'] for t in tools}, set(mcp_server.TOOLS))
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in tools))

    def test_openalex_record_reconstructs_abstract(self):
        work = {'id': 'https://openalex.org/W1', 'doi': 'https://doi.org/10.1/x', 'title': 'T',
                'publication_year': 2020, 'abstract_inverted_index': {'world': [1], 'hello': [0]},
                'authorships': [{'author': {'display_name': 'A'}}], 'cited_by_count': 3,
                'primary_location': {'source': {'display_name': 'J'}}, 'open_access': {'oa_url': None}}
        with mock.patch.object(mcp_server, '_get', return_value=json.dumps({'results': [work]}).encode()) as get:
            (reply,) = rpc({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                            'params': {'name': 'openalex_search', 'arguments': {'query': 'q', 'from_year': 2019}}})
        record = json.loads(reply['result']['content'][0]['text'])[0]
        self.assertEqual((record['abstract'], record['venue'], record['authors']), ('hello world', 'J', ['A']))
        self.assertIn('from_publication_date:2019-01-01', get.call_args[0][1]['filter'])

    def test_upstream_error_is_tool_error_not_crash(self):
        with mock.patch.object(mcp_server, '_get', side_effect=OSError('down')):
            (reply,) = rpc({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                            'params': {'name': 'arxiv_search', 'arguments': {'query': 'q'}}})
        self.assertTrue(reply['result']['isError'])
        (unknown,) = rpc({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'nope'}})
        self.assertEqual(unknown['error']['code'], -32602)


if __name__ == '__main__':
    unittest.main()
