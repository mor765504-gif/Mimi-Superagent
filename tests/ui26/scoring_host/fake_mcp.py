#!/usr/bin/env python3
"""Authored synthetic MCP search fixture. No external service or capture data."""
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    result = {}
    if request['method'] == 'tools/call':
        assert request['params']['name'] == 'search_videos'
        assert request['params']['arguments']['platform'] == 'bilibili'
        result = {'videos': [{'video_id': 'BV1xx411c7mD', 'title': 'Synthetic title',
            'author': 'Not an identity', 'url': 'https://www.bilibili.com/video/BV1xx411c7mD',
            'publish_time': '2026-01-01', 'stats': {'views': 1, 'likes': 0}}]}
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': {'structuredContent': result}}), flush=True)
