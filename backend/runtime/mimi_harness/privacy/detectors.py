"""Complementary Three-Mechanism Local Privacy Detectors.

1. ExplicitAssetAndRegexDetector: deterministic regex for secrets/PII/IPs/paths +
   Mimi explicit private asset markers & user-defined confidential watchlist.
2. AstrlinkOnnxDetector: QuantumNous/astrlink-guard (Apache-2.0, 36.9M, 512-token)
   ONNX Runtime + HuggingFace tokenizers adapter with exact character offset mapping.
3. PfServeSubprocessDetector: LocalAI-io/privacy-filter-GGUF (Apache-2.0) pf-serve
   4-byte little-endian stdin/stdout binary protocol adapter with UTF-8 byte-to-char mapping.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import time
from typing import Any, Callable, Mapping, Optional, Protocol, Sequence


class DetectorTimeoutError(TimeoutError):
    """Raised when a local privacy detector exceeds its deadline (triggers fail-closed)."""


@dataclass(frozen=True)
class DetectedSpan:
    start: int
    end: int
    label: str
    score: float = 1.0
    detector: str = "regex"


class Detector(Protocol):
    name: str
    model_sha: str
    max_chunk_tokens: int
    max_chunk_chars: int
    required: bool

    def detect(self, text: str, *, deadline: Optional[float] = None) -> list[DetectedSpan]:
        ...


# Deterministic high-signal patterns (secrets, keys, IPs, phones, emails, private paths)
_REGEX_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")),
    ("API_SECRET", re.compile(r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16})\b")),
    ("JWT_TOKEN", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("CN_MOBILE", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("CN_ID_CARD", re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")),
    ("IPV4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b")),
    ("LOCAL_PATH", re.compile(r"(?:/Users/[A-Za-z0-9._-]+(?:/[^\s'\"<>|)]+)*|/home/[A-Za-z0-9._-]+(?:/[^\s'\"<>|)]+)*)")),
    # Explicit Mimi private asset inline tag: [[MIMI_PRIVATE_ASSET: ... ]]
    ("PRIVATE_ASSET", re.compile(r"\[\[MIMI_PRIVATE_ASSET:[^\]]+\]\]")),
)


class ExplicitAssetAndRegexDetector:
    """Deterministic regex + explicit Mimi private asset & watchlist detector."""

    name = "explicit_asset_and_regex"
    max_chunk_tokens = 16_384
    max_chunk_chars = 65_536
    required = True

    def __init__(
        self,
        *,
        watchlist: Optional[Mapping[str, str]] = None,
        private_assets: Sequence[str] = (),
        extra_rules: Sequence[tuple[str, re.Pattern[str]]] = (),
    ) -> None:
        self._watchlist: dict[str, str] = {}
        for literal, label in (watchlist or {}).items():
            if literal and literal.strip():
                self._watchlist[literal] = str(label).upper()
        for asset in private_assets:
            if asset and asset.strip():
                self._watchlist[asset] = "PRIVATE_ASSET"
        self._extra_rules = tuple(extra_rules)
        self.model_sha = self._compute_sha()

    def _compute_sha(self) -> str:
        payload = {
            "version": "explicit_regex_v1",
            "watchlist": sorted(self._watchlist.items()),
            "extra": [r[0] for r in self._extra_rules],
        }
        return "regex_" + hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

    def add_private_asset(self, literal: str, *, label: str = "PRIVATE_ASSET") -> None:
        if literal and literal.strip():
            self._watchlist[literal] = label.upper()
            self.model_sha = self._compute_sha()

    def detect(self, text: str, *, deadline: Optional[float] = None) -> list[DetectedSpan]:
        if deadline is not None and time.monotonic() > deadline:
            raise DetectorTimeoutError("explicit_asset_and_regex exceeded deadline")
        spans: list[DetectedSpan] = []
        # 1. Explicit private assets & watchlist (longest first for deterministic match)
        for literal in sorted(self._watchlist.keys(), key=len, reverse=True):
            label = self._watchlist[literal]
            start = 0
            while True:
                idx = text.find(literal, start)
                if idx < 0:
                    break
                spans.append(DetectedSpan(idx, idx + len(literal), label, 1.0, self.name))
                start = idx + len(literal)
        # 2. Deterministic regex rules
        for label, pattern in (*_REGEX_RULES, *self._extra_rules):
            for match in pattern.finditer(text):
                spans.append(DetectedSpan(match.start(), match.end(), label, 1.0, self.name))
        return spans


class AstrlinkOnnxDetector:
    """QuantumNous/astrlink-guard (Apache-2.0, 36.9M, 512-token) ONNX detector adapter.

    Supports both live ONNX Runtime + HuggingFace tokenizers execution and an
    injectable `infer_fn` for fast deterministic testing without downloading weights.
    """

    name = "astrlink_guard_onnx"
    max_chunk_tokens = 480  # Safe margin inside astrlink-guard's 512-token limit
    max_chunk_chars = 960   # Conservative char cap for CJK-dense text (<= 1 char/token)

    def __init__(
        self,
        *,
        model_dir: Optional[str | Path] = None,
        infer_fn: Optional[Callable[[str, Optional[float]], list[DetectedSpan]]] = None,
        score_threshold: float = 0.5,
        required: bool = True,
    ) -> None:
        self.model_dir = Path(model_dir).expanduser() if model_dir else None
        self._infer_fn = infer_fn
        self.score_threshold = score_threshold
        self.required = required
        self._session: Any = None
        self._tokenizer: Any = None
        self._id2label: dict[int, str] = {}
        self.model_sha = self._resolve_model_sha()

    def _resolve_model_sha(self) -> str:
        if self._infer_fn is not None:
            return "astrlink_stub_v1"
        if self.model_dir and (self.model_dir / "model_int8.onnx").is_file():
            h = hashlib.sha256()
            p = self.model_dir / "model_int8.onnx"
            with p.open("rb") as fh:
                h.update(fh.read(256 * 1024))
            return "astrlink_onnx_" + h.hexdigest()[:16]
        return "astrlink_unloaded"

    def is_available(self) -> bool:
        if self._infer_fn is not None:
            return True
        if not self.model_dir:
            return False
        onnx_path = self.model_dir / "model_int8.onnx"
        tok_path = self.model_dir / "tokenizer.json"
        return onnx_path.is_file() and tok_path.is_file()

    def _ensure_loaded(self) -> None:
        if self._session is not None or self._infer_fn is not None:
            return
        if not self.model_dir:
            raise RuntimeError("astrlink_model_dir_not_configured")
        onnx_path = self.model_dir / "model_int8.onnx"
        tok_path = self.model_dir / "tokenizer.json"
        cfg_path = self.model_dir / "config.json"
        if not onnx_path.is_file() or not tok_path.is_file():
            raise FileNotFoundError(f"astrlink-guard model files missing under {self.model_dir}")
        import onnxruntime as ort  # type: ignore[import-untyped]
        from tokenizers import Tokenizer  # type: ignore[import-untyped]

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self._session = ort.InferenceSession(str(onnx_path), sess_options=opts, providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_file(str(tok_path))
        self._tokenizer.enable_truncation(max_length=512)
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            raw_map = cfg.get("id2label", {})
            self._id2label = {int(k): str(v) for k, v in raw_map.items()}

    def detect(self, text: str, *, deadline: Optional[float] = None) -> list[DetectedSpan]:
        if deadline is not None and time.monotonic() > deadline:
            raise DetectorTimeoutError("astrlink_guard_onnx deadline exceeded before inference")
        if self._infer_fn is not None:
            spans = self._infer_fn(text, deadline)
            if deadline is not None and time.monotonic() > deadline:
                raise DetectorTimeoutError("astrlink_guard_onnx deadline exceeded during inference")
            return list(spans)

        self._ensure_loaded()
        enc = self._tokenizer.encode(text)
        input_ids = [enc.ids]
        attention_mask = [enc.attention_mask]
        feed: dict[str, Any] = {"input_ids": input_ids, "attention_mask": attention_mask}
        input_names = {i.name for i in self._session.get_inputs()}
        if "token_type_ids" in input_names:
            feed["token_type_ids"] = [enc.type_ids]

        outputs = self._session.run(None, feed)
        if deadline is not None and time.monotonic() > deadline:
            raise DetectorTimeoutError("astrlink_guard_onnx deadline exceeded after inference")

        logits = outputs[0][0]  # shape: [seq_len, num_labels]
        offsets = enc.offsets
        spans: list[DetectedSpan] = []
        active_label: Optional[str] = None
        active_start = 0
        active_end = 0
        active_scores: list[float] = []

        def _flush() -> None:
            nonlocal active_label, active_scores
            if active_label is not None and active_end > active_start:
                avg = sum(active_scores) / max(1, len(active_scores))
                if avg >= self.score_threshold:
                    spans.append(DetectedSpan(active_start, active_end, active_label, avg, self.name))
            active_label = None
            active_scores = []

        import math

        for tok_idx, vec in enumerate(logits):
            start, end = offsets[tok_idx]
            if start == end:
                _flush()
                continue
            # Softmax over label logits
            max_v = max(float(x) for x in vec)
            exps = [math.exp(float(x) - max_v) for x in vec]
            denom = sum(exps) or 1.0
            best_i = max(range(len(exps)), key=lambda i: exps[i])
            prob = exps[best_i] / denom
            raw_tag = self._id2label.get(best_i, "O")
            if raw_tag == "O" or prob < self.score_threshold:
                _flush()
                continue
            clean_label = raw_tag.split("-", 1)[-1].upper()
            if raw_tag.startswith("B-") or active_label != clean_label:
                _flush()
                active_label = clean_label
                active_start = start
                active_end = end
                active_scores = [prob]
            else:
                active_end = end
                active_scores.append(prob)
        _flush()
        return spans


def _utf8_byte_offset_to_char_offset(text: str, byte_offset: int) -> int:
    """Accurately convert a UTF-8 byte offset (e.g. from C++ pf-serve) to Python str index."""
    if byte_offset <= 0:
        return 0
    raw = text.encode("utf-8")
    clamped = min(byte_offset, len(raw))
    return len(raw[:clamped].decode("utf-8", errors="ignore"))


def encode_pf_serve_request(texts: Sequence[str]) -> bytes:
    """Encode batch request matching yetone/magpie native/privacy-filter/pf-serve.cpp."""
    buf = io.BytesIO()
    buf.write(struct.pack("<I", len(texts)))
    for text in texts:
        b = text.encode("utf-8")
        buf.write(struct.pack("<I", len(b)))
        buf.write(b)
    return buf.getvalue()


def decode_pf_serve_response(data: bytes, texts: Sequence[str], *, detector_name: str = "pf_serve") -> list[list[DetectedSpan]]:
    """Decode binary response matching pf-serve.cpp (u32 status + per-text spans)."""
    stream = io.BytesIO(data)
    status_raw = stream.read(4)
    if len(status_raw) < 4:
        raise ValueError("pf_serve_truncated_status")
    (status,) = struct.unpack("<I", status_raw)
    if status != 0:
        raise RuntimeError(f"pf_serve_error_status:{status}")
    results: list[list[DetectedSpan]] = []
    for text in texts:
        cnt_raw = stream.read(4)
        if len(cnt_raw) < 4:
            raise ValueError("pf_serve_truncated_span_count")
        (count,) = struct.unpack("<I", cnt_raw)
        item_spans: list[DetectedSpan] = []
        for _ in range(count):
            hdr = stream.read(13)  # i32 start, i32 end, f32 score, u8 label_len
            if len(hdr) < 13:
                raise ValueError("pf_serve_truncated_span_header")
            b_start, b_end, score, label_len = struct.unpack("<iifB", hdr)
            label_bytes = stream.read(label_len)
            if len(label_bytes) < label_len:
                raise ValueError("pf_serve_truncated_label")
            label = label_bytes.decode("utf-8", errors="replace").upper()
            c_start = _utf8_byte_offset_to_char_offset(text, b_start)
            c_end = _utf8_byte_offset_to_char_offset(text, b_end)
            if c_end > c_start:
                item_spans.append(DetectedSpan(c_start, c_end, label, float(score), detector_name))
        results.append(item_spans)
    return results


class PfServeSubprocessDetector:
    """Optional subprocess client for LocalAI-io/privacy-filter-GGUF (pf-serve protocol)."""

    name = "pf_serve_gguf"
    max_chunk_tokens = 2048
    max_chunk_chars = 6144

    def __init__(
        self,
        *,
        binary_path: Optional[str | Path] = None,
        model_path: Optional[str | Path] = None,
        transport_fn: Optional[Callable[[bytes, Optional[float]], bytes]] = None,
        required: bool = True,
    ) -> None:
        self.binary_path = Path(binary_path).expanduser() if binary_path else None
        self.model_path = Path(model_path).expanduser() if model_path else None
        self._transport_fn = transport_fn
        self.required = required
        self.model_sha = self._resolve_sha()

    def _resolve_sha(self) -> str:
        if self._transport_fn is not None:
            return "pf_serve_stub_v1"
        if self.model_path and self.model_path.is_file():
            st = self.model_path.stat()
            return f"pf_serve_{st.st_size}_{int(st.st_mtime)}"
        return "pf_serve_unloaded"

    def detect(self, text: str, *, deadline: Optional[float] = None) -> list[DetectedSpan]:
        if deadline is not None and time.monotonic() > deadline:
            raise DetectorTimeoutError("pf_serve deadline exceeded before call")
        req_bytes = encode_pf_serve_request([text])
        if self._transport_fn is not None:
            resp_bytes = self._transport_fn(req_bytes, deadline)
            return decode_pf_serve_response(resp_bytes, [text], detector_name=self.name)[0]
        if not self.binary_path or not self.binary_path.is_file() or not self.model_path or not self.model_path.is_file():
            raise FileNotFoundError("pf_serve binary or GGUF model not found")
        timeout = max(0.1, deadline - time.monotonic()) if deadline is not None else 15.0
        try:
            proc = subprocess.run(
                [str(self.binary_path), "--model", str(self.model_path)],
                input=req_bytes,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DetectorTimeoutError("pf_serve subprocess timed out") from exc
        if proc.returncode != 0:
            raise RuntimeError(f"pf_serve_exit_{proc.returncode}")
        return decode_pf_serve_response(proc.stdout, [text], detector_name=self.name)[0]
