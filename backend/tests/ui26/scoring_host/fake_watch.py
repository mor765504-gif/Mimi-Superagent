"""Authored synthetic watch port. Full text is deliberately longer than digest."""
import json
import os
from pathlib import Path
import sys

mode = os.environ.get('SCORING_WATCH_MODE', 'normal')
segments = [{'text': 'Synthetic captured learning evidence. ' * 95},
            {'text': '尾部 exact ending after the digest boundary.'}]
if os.environ.get('SCORING_CAPTURE_BATCH') == '1':
    segments = [{'text': sys.argv[1] + ' separate captured work. ' * 95},
                {'text': '尾部 unique captured tail for ' + sys.argv[1]}]
if mode == 'oversize':
    segments = [{'text': 'X' * 200001}]
if mode != 'missing':
    Path(sys.argv[2]).write_text(json.dumps({'segments': segments,
        'signed_media_url': 'https://fixture.invalid/private?signature=NEVER_COPY',
        'cookies': 'NEVER_COPY', 'headers': {'Authorization': 'NEVER_' + 'COPY'}}, ensure_ascii=False), encoding='utf-8')
