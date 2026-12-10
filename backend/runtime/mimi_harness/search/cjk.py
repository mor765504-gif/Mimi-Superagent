"""CJK (Chinese/Japanese/Korean) + Latin tokenization for Tantivy-py BM25 recall."""
from __future__ import annotations

import re

# Unicode blocks covering CJK Unified Ideographs, Hiragana, Katakana, Hangul
_CJK_CHAR_RE = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]"
)
_SEGMENT_RE = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af]+|[A-Za-z0-9_]+(?:[-.][A-Za-z0-9_]+)*"
)


def tokenize_cjk_mixed(text: str) -> list[str]:
    """Produce high-recall tokens for mixed CJK + English queries/documents.

    - Latin/numeric words are lowercased as whole tokens.
    - Contiguous CJK runs emit overlapping bigrams AND unigrams so Tantivy's
      whitespace/default tokenizer achieves accurate BM25 matching across ZH/JA/KO.
    """
    if not text:
        return []
    tokens: list[str] = []
    for match in _SEGMENT_RE.finditer(text):
        seg = match.group(0)
        if _CJK_CHAR_RE.match(seg[0]):
            n = len(seg)
            if n == 1:
                tokens.append(seg)
            else:
                for i in range(n - 1):
                    tokens.append(seg[i : i + 2])
                for ch in seg:
                    tokens.append(ch)
        else:
            low = seg.lower()
            tokens.append(low)
            if "-" in low or "." in low:
                for sub in re.split(r"[-.]+", low):
                    if sub and sub != low:
                        tokens.append(sub)
    return tokens


def cjk_tokenize_to_whitespace(text: str) -> str:
    """Convert raw mixed-language text into space-delimited tokens for Tantivy indexing/querying."""
    return " ".join(tokenize_cjk_mixed(text))
