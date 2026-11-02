#!/usr/bin/env python3
"""Classify only modified, non-runtime Markdown prose; any uncertainty runs full CI."""
import re
import sys
from urllib.parse import unquote, urlsplit
from pathlib import Path


def is_prose(paths: bytes, diff: bytes) -> bool:
    if not paths.endswith(b'\0') or not paths:
        return False
    records = paths[:-1].split(b'\0')
    if len(records) % 2:
        return False
    names = []
    for status, name in zip(records[::2], records[1::2]):
        if status != b'M' or not re.fullmatch(rb'docs/[A-Za-z0-9_./-]+\.md', name):
            return False
        if any(word in name.lower() for word in (b'prompt', b'skill', b'agent', b'instruction')):
            return False
        names.append(name)
    if not names or len(set(names)) != len(names) or b'\0' in diff:
        return False
    # Git emits one complete, text-only patch per modified path. Validate every
    # record and hunk count; unknown metadata, binary patches and truncation fail.
    lines = diff.splitlines()
    i = 0
    seen = []
    while i < len(lines):
        m = re.fullmatch(rb'diff --git a/(docs/[A-Za-z0-9_./-]+\.md) b/\1', lines[i])
        if not m:
            return False
        name = m.group(1); seen.append(name); i += 1
        if i + 2 >= len(lines) or not re.fullmatch(rb'index [0-9a-f]+\.\.[0-9a-f]+ 100644', lines[i]):
            return False
        if lines[i+1] != b'--- a/' + name or lines[i+2] != b'+++ b/' + name:
            return False
        i += 3; hunks = 0; changed = False
        while i < len(lines) and lines[i].startswith(b'@@ '):
            h = re.fullmatch(rb'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?', lines[i])
            if not h:
                return False
            old = int(h.group(2) or b'1'); new = int(h.group(4) or b'1'); i += 1; hunks += 1
            while i < len(lines) and lines[i][:1] in (b' ', b'+', b'-'):
                line = lines[i]; content = line[1:]
                if b'<' in content or re.match(rb'\s*(```|~~~|\$ |#!)', content) or content.startswith((b'    ', b'\t')):
                    return False
                old -= line[:1] in (b' ', b'-'); new -= line[:1] in (b' ', b'+')
                changed |= line[:1] in (b'+', b'-')
                if old < 0 or new < 0:
                    return False
                i += 1
                if i < len(lines) and lines[i] == b'\\ No newline at end of file':
                    i += 1
            if old or new:
                return False
        if not hunks or not changed:
            return False
    return sorted(seen) == sorted(names)


def validate_links(paths: bytes, syntax_only: bool = False) -> None:
    """Validate simple inline links; reject syntax whose meaning is ambiguous."""
    for raw in paths[:-1].split(b'\0')[1::2]:
        document = Path(raw.decode('ascii'))
        content = document.read_text(encoding='utf-8')
        if not content.strip():
            raise ValueError('empty document')
        # Reference links, escaped delimiters, nested brackets, and multiline links
        # require a full Markdown parser; do not claim lightweight validation.
        pattern = re.compile(r'!?\[([^]\[\n]*)\]\(([^()\s]+)\)')
        remainder = pattern.sub('', content)
        if re.search(r'[\[\]\\]', remainder):
            raise ValueError('unsupported Markdown link syntax')
        for match in pattern.finditer(content):
            target = match.group(2)
            parts = urlsplit(target)
            if parts.scheme or parts.netloc or target.startswith('//'):
                continue
            if parts.query or '%' in target and re.search(r'%(?![0-9a-fA-F]{2})', target):
                raise ValueError('unsupported local link')
            path = unquote(parts.path)
            dest = document.parent / path if path else document
            if path.startswith('/') or (not syntax_only and not dest.exists()):
                raise ValueError('missing or unsupported local target: ' + target)
            # Anchors are intentionally not treated as filenames. GitHub anchor
            # generation is complex, so leave fragment validation to full checks.



if __name__ == '__main__':
    try:
        if sys.argv[1] == '--validate':
            validate_links(Path(sys.argv[2]).read_bytes())
        else:
            paths = Path(sys.argv[1]).read_bytes()
            if not is_prose(paths, Path(sys.argv[2]).read_bytes()):
                sys.exit(1)
            validate_links(paths, syntax_only=True)
    except (OSError, IndexError, ValueError):
        sys.exit(1)
