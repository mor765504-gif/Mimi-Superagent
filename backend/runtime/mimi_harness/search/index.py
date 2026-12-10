"""Autonomous Tantivy-py CJK BM25 Index with Strict Physical Public/Private Isolation.

Uses real Tantivy Rust full-text indexing when `tantivy` is installed (reporting
`engine="tantivy_rust"`), and provides a deterministic pure-Python BM25 fallback
only when `tantivy` is unavailable (reporting `engine="python_bm25_fallback"`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Optional, Sequence

from ..contracts import AuthorityContext
from .cjk import cjk_tokenize_to_whitespace, tokenize_cjk_mixed

try:
    import tantivy as _tantivy  # type: ignore[import-untyped]
except Exception:
    _tantivy = None


@dataclass(frozen=True)
class SearchDocument:
    doc_id: str
    url: str
    title: str
    body: str
    source: str = "autonomous_index"
    domain: str = ""
    published_at: float = field(default_factory=time.time)
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchHit:
    doc_id: str
    url: str
    title: str
    snippet: str
    score: float
    source: str
    index_scope: str  # "public" | "private" | "vertical" | "live_discovery"
    body: str = ""
    published_at: float = 0.0
    metadata: Mapping[str, Any] = field(default_factory=dict)


class TantivyCJKIndex:
    """Single physical BM25 full-text index supporting CJK + English queries."""

    def __init__(self, index_dir: Optional[str | Path] = None, *, scope_label: str = "public") -> None:
        self.scope_label = scope_label
        self.index_dir = Path(index_dir).expanduser().resolve() if index_dir else None
        self._lock = threading.RLock()
        self._docs: dict[str, SearchDocument] = {}
        self._use_tantivy = _tantivy is not None
        self.engine = "tantivy_rust" if self._use_tantivy else "python_bm25_fallback"
        self._tv_index: Any = None

        if self._use_tantivy:
            builder = _tantivy.SchemaBuilder()
            builder.add_text_field("doc_id", stored=True, tokenizer_name="raw")
            builder.add_text_field("url", stored=True, tokenizer_name="raw")
            builder.add_text_field("title", stored=True)
            builder.add_text_field("body", stored=True)
            builder.add_text_field("cjk_title", stored=False, tokenizer_name="whitespace")
            builder.add_text_field("cjk_body", stored=False, tokenizer_name="whitespace")
            builder.add_text_field("source", stored=True, tokenizer_name="raw")
            builder.add_text_field("domain", stored=True, tokenizer_name="raw")
            schema = builder.build()
            if self.index_dir is not None:
                self.index_dir.mkdir(parents=True, exist_ok=True)
                self._tv_index = _tantivy.Index(schema, path=str(self.index_dir))
            else:
                self._tv_index = _tantivy.Index(schema)

    def add_documents(self, docs: Sequence[SearchDocument]) -> int:
        if not docs:
            return 0
        with self._lock:
            if self._use_tantivy and self._tv_index is not None:
                writer = self._tv_index.writer(heap_size=32_000_000)
                for doc in docs:
                    self._docs[doc.doc_id] = doc
                    writer.add_document(
                        _tantivy.Document(
                            doc_id=doc.doc_id,
                            url=doc.url,
                            title=doc.title,
                            body=doc.body,
                            cjk_title=cjk_tokenize_to_whitespace(doc.title),
                            cjk_body=cjk_tokenize_to_whitespace(doc.body),
                            source=doc.source,
                            domain=doc.domain,
                        )
                    )
                writer.commit()
                self._tv_index.reload()
            else:
                for doc in docs:
                    self._docs[doc.doc_id] = doc
            return len(docs)

    def add_document(self, doc: SearchDocument) -> None:
        self.add_documents([doc])

    def count(self) -> int:
        with self._lock:
            return len(self._docs)

    def search(self, query: str, *, limit: int = 10) -> list[SearchHit]:
        if not query or not query.strip():
            return []
        tokenized_q = cjk_tokenize_to_whitespace(query)
        if not tokenized_q:
            return []
        with self._lock:
            if self._use_tantivy and self._tv_index is not None:
                searcher = self._tv_index.searcher()
                parsed = self._tv_index.parse_query(tokenized_q, ["cjk_title", "cjk_body"])
                raw_hits = searcher.search(parsed, limit).hits
                hits: list[SearchHit] = []
                for score, doc_addr in raw_hits:
                    tv_doc = searcher.doc(doc_addr)
                    doc_id = str(tv_doc["doc_id"][0])
                    url = str(tv_doc["url"][0])
                    title = str(tv_doc["title"][0])
                    body = str(tv_doc["body"][0])
                    source = str(tv_doc["source"][0])
                    orig = self._docs.get(doc_id)
                    hits.append(
                        SearchHit(
                            doc_id=doc_id,
                            url=url,
                            title=title,
                            snippet=body[:240],
                            score=round(float(score), 4),
                            source=source,
                            index_scope=self.scope_label,
                            body=body,
                            published_at=orig.published_at if orig else 0.0,
                            metadata=orig.metadata if orig else {},
                        )
                    )
                return hits

            # Pure-Python BM25 fallback
            q_terms = tokenize_cjk_mixed(query)
            if not q_terms or not self._docs:
                return []
            doc_tokens = {
                doc_id: tokenize_cjk_mixed(doc.title + " " + doc.body)
                for doc_id, doc in self._docs.items()
            }
            n_docs = len(doc_tokens)
            avgdl = sum(len(t) for t in doc_tokens.values()) / max(1, n_docs)
            df: dict[str, int] = {}
            for toks in doc_tokens.values():
                for term in set(toks):
                    df[term] = df.get(term, 0) + 1
            scored: list[tuple[float, SearchDocument]] = []
            k1, b = 1.5, 0.75
            for doc_id, toks in doc_tokens.items():
                dl = len(toks) or 1
                tf: dict[str, int] = {}
                for t in toks:
                    tf[t] = tf.get(t, 0) + 1
                score = 0.0
                for qt in q_terms:
                    f = tf.get(qt, 0)
                    if f == 0:
                        continue
                    idf = math.log((n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5) + 1.0)
                    score += idf * ((f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / avgdl)))
                if score > 0:
                    scored.append((score, self._docs[doc_id]))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [
                SearchHit(
                    doc_id=doc.doc_id,
                    url=doc.url,
                    title=doc.title,
                    snippet=doc.body[:240],
                    score=round(score, 4),
                    source=doc.source,
                    index_scope=self.scope_label,
                    body=doc.body,
                    published_at=doc.published_at,
                    metadata=doc.metadata,
                )
                for score, doc in scored[:limit]
            ]


class IsolatedSearchIndexes:
    """Enforces strict physical & ACL separation between public and per-principal private indexes."""

    def __init__(self, root_dir: str | Path) -> None:
        self.root_dir = Path(root_dir).expanduser().resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.public_index = TantivyCJKIndex(self.root_dir / "public", scope_label="public")
        self._private_indexes: dict[str, TantivyCJKIndex] = {}

    @staticmethod
    def _private_partition_id(authority: AuthorityContext) -> str:
        raw = f"{authority.principal}|{authority.profile}|{authority.account}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:20]

    def private_index_for(self, authority: AuthorityContext) -> TantivyCJKIndex:
        part_id = self._private_partition_id(authority)
        with self._lock:
            idx = self._private_indexes.get(part_id)
            if idx is None:
                idx = TantivyCJKIndex(self.root_dir / "private" / part_id, scope_label="private")
                self._private_indexes[part_id] = idx
            return idx

    def index_public(self, docs: Sequence[SearchDocument]) -> int:
        return self.public_index.add_documents(docs)

    def index_private(self, authority: AuthorityContext, docs: Sequence[SearchDocument]) -> int:
        return self.private_index_for(authority).add_documents(docs)

    def search(
        self,
        query: str,
        authority: AuthorityContext,
        *,
        include_public: bool = True,
        include_private: bool = True,
        limit: int = 10,
    ) -> list[SearchHit]:
        hits: list[SearchHit] = []
        if include_public:
            hits.extend(self.public_index.search(query, limit=limit))
        if include_private:
            hits.extend(self.private_index_for(authority).search(query, limit=limit))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]
