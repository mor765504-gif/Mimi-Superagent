"""Controlled artifacts checked by pure snippets from C0's pinned producer.

No import of bili_job/bili_api, and no execution of main(). The external
video-analysis digest writer is not in the pinned tree; these are explicitly
producer-shaped fixtures, not a live capture. sections() is the pinned oracle;
the cumulative report block below is compiled directly from its main AST.
"""
import ast
import os
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ.get('UI26_BILI_PRODUCER_SOURCE',
    str(HERE.parents[5] / 'sources/bili_job-e49f38b.py')))
VERSION = 'e49f38bce1d83c54bb26716f95f362b343be631a'


def producer_sections(text):
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'sections')
    scope = {'re': re}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SOURCE), 'exec'), scope)
    return scope['sections'](text)


def producer_report(text, digest, stamp='2026-10-26 09:00:00'):
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    lines = next(n for n in main.body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == 'lines' for t in n.targets))
    titles = next(n for n in main.body if isinstance(n, ast.For) and isinstance(n.iter, ast.Name)
                  and n.iter.id == 'vids')
    class FixedTime:
        @staticmethod
        def strftime(fmt):
            assert fmt == '%F %T'
            return stamp
    scope = {'time': FixedTime, 'kws': ['研究'], 'vids': producer_sections(text),
             'digest': digest, 'commented_bv': 'BV1test123', 'comment_line': '(本轮不评论)'}
    exec(compile(ast.Module(body=[lines, titles], type_ignores=[]), str(SOURCE), 'exec'), scope)
    return '\n'.join(scope['lines']) + '\n'


def write_artifacts(root):
    root = Path(root)
    (root / 'digests').mkdir()
    digest = root / 'digests/first.md'
    text = (HERE / 'fixtures/digest.md').read_text(encoding='utf-8')
    digest.write_text(text, encoding='utf-8')
    report = root / 'reports.md'
    report.write_text(producer_report(text, digest), encoding='utf-8')
    return report, digest, text
