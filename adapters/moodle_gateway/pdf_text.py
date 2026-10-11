"""Deterministic, isolated text extraction from adopted Moodle PDF originals."""
import hashlib
import io
import json
import logging
from pathlib import Path
import subprocess
import sys


def _parse_pdf(raw, max_pages, max_chars):
    value=dict(status='fetched',pages=[],reason=None)
    def gap(reason,status='parse_failed'):
        value.update(status=status,reason=reason)
        return value
    try:
        from pypdf import PdfReader
    except ImportError:
        return gap('pdf_extractor_unavailable','not_checked')
    # Parser warnings may quote original contents; the worker emits only JSON.
    logging.getLogger('pypdf').disabled=True
    try:
        reader=PdfReader(io.BytesIO(raw),strict=True)
        if reader.is_encrypted:return gap('pdf_encrypted')
        remaining=max_chars;blank=False
        for index,page in enumerate(reader.pages):
            if index>=max_pages or remaining<=0:return gap('pdf_text_budget_exceeded','budget_exceeded')
            text=page.extract_text() or ''
            if not text.strip():blank=True
            truncated=len(text)>remaining
            value['pages'].append(dict(page=index+1,text=text[:remaining]))
            remaining-=min(len(text),remaining)
            if truncated:return gap('pdf_text_budget_exceeded','budget_exceeded')
        if blank or not value['pages']:return gap('pdf_no_extractable_text')
        return value
    except MemoryError:
        return gap('pdf_parse_budget_exceeded','budget_exceeded')
    except Exception:
        return gap('pdf_parse_failed')


def extract_pdf(core, evidence, *, max_pages=500, max_chars=60000, max_parser_seconds=15):
    from adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref
    value=dict(evidence_ref=evidence,status='parse_failed',pages=[],reason=None)
    raw=core.read_blob(moodle_evidence_ref_to_material_ref(evidence))
    if hashlib.sha256(raw).hexdigest()!=evidence['sha256']:
        return dict(value,reason='pdf_original_integrity_failed')
    # Page/character limits constrain output, not decompression or parser cost.
    # Parse outside Core, without credentials; timeout kills and reaps the worker.
    try:
        result=subprocess.run(
            [sys.executable,'-I',str(Path(__file__).resolve()),str(max_pages),str(max_chars)],
            input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={},
            timeout=max_parser_seconds,check=False,
        )
        if result.returncode!=0:
            if result.returncode<0:
                return dict(value,status='budget_exceeded',reason='pdf_parse_budget_exceeded')
            return dict(value,reason='pdf_parse_failed')
        parsed=json.loads(result.stdout)
        return dict(value,**parsed)
    except subprocess.TimeoutExpired:
        return dict(value,status='budget_exceeded',reason='pdf_parse_budget_exceeded')
    except (OSError,ValueError):
        return dict(value,reason='pdf_parse_failed')


def _worker():
    # Production Linux: address-space cap includes decompressed streams and text.
    # Darwin supports CPU limits but not a reliable address-space limit.
    import resource
    resource.setrlimit(resource.RLIMIT_CPU,(10,10))
    if sys.platform.startswith('linux'):
        resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    value=_parse_pdf(sys.stdin.buffer.read(),int(sys.argv[1]),int(sys.argv[2]))
    sys.stdout.write(json.dumps(value))


if __name__=='__main__':
    _worker()
