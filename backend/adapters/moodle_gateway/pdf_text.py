"""Deterministic, isolated text from adopted Moodle PDF/DOCX originals."""
import hashlib
import io
import json
import logging
from pathlib import Path
import subprocess
import sys
import zipfile
from xml.etree import ElementTree


class _NoDTD(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError('DTD refused')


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


def _parse_docx(raw, max_paragraphs, max_chars):
    value=dict(status='fetched',pages=[],paragraphs=[],reason=None)
    def gap(reason,status='parse_failed'):
        value.update(status=status,reason=reason)
        return value
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names=archive.namelist()
            if len(names)>10000:return gap('docx_parse_budget_exceeded','budget_exceeded')
            if names.count('word/document.xml')!=1:return gap('docx_parse_failed')
            info=archive.getinfo('word/document.xml')
            if info.flag_bits&1:return gap('docx_encrypted')
            limit=16*1024*1024
            if info.file_size>limit:return gap('docx_parse_budget_exceeded','budget_exceeded')
            with archive.open(info) as stream:xml=stream.read(limit+1)
            if len(xml)>limit:return gap('docx_parse_budget_exceeded','budget_exceeded')
            document=ElementTree.fromstring(xml,parser=ElementTree.XMLParser(target=_NoDTD()))
            namespace='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
            body=document.find(namespace+'body')
            if body is None:return gap('docx_parse_failed')
            remaining=max_chars
            for index,paragraph in enumerate(body.iter(namespace+'p')):
                if index>=max_paragraphs or remaining<=0:return gap('docx_text_budget_exceeded','budget_exceeded')
                # Includes paragraphs in tables, in document order. Word page
                # layout needs rendering; never invent PDF-style page numbers.
                pieces=[]
                for node in paragraph.iter():
                    if node.tag==namespace+'t':pieces.append(node.text or '')
                    elif node.tag==namespace+'tab':pieces.append('\t')
                    elif node.tag in (namespace+'br',namespace+'cr'):pieces.append('\n')
                text=''.join(pieces)
                truncated=len(text)>remaining
                if text.strip():value['paragraphs'].append(dict(paragraph=index+1,text=text[:remaining]))
                remaining-=min(len(text),remaining)
                if truncated:return gap('docx_text_budget_exceeded','budget_exceeded')
            if not value['paragraphs']:return gap('docx_no_extractable_text')
            if any(name.startswith(('word/header','word/footer','word/footnotes','word/endnotes')) for name in names):
                return gap('docx_additional_parts_not_extracted','not_checked')
            return value
    except MemoryError:
        return gap('docx_parse_budget_exceeded','budget_exceeded')
    except Exception:
        return gap('docx_parse_failed')


def _extract(core, evidence, kind, max_items, max_chars, max_parser_seconds):
    from adapters.capability_contracts.mapping import moodle_evidence_ref_to_material_ref
    value=dict(evidence_ref=evidence,status='parse_failed',pages=[],reason=None)
    raw=core.read_blob(moodle_evidence_ref_to_material_ref(evidence))
    if hashlib.sha256(raw).hexdigest()!=evidence['sha256']:
        return dict(value,reason=kind+'_original_integrity_failed')
    # Page/character limits constrain output, not decompression or parser cost.
    # Parse outside Core, without credentials; timeout kills and reaps the worker.
    try:
        result=subprocess.run(
            [sys.executable,'-I',str(Path(__file__).resolve()),kind,str(max_items),str(max_chars)],
            input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={},
            timeout=max_parser_seconds,check=False,
        )
        if result.returncode!=0:
            if result.returncode<0:
                return dict(value,status='budget_exceeded',reason=kind+'_parse_budget_exceeded')
            return dict(value,reason=kind+'_parse_failed')
        parsed=json.loads(result.stdout)
        return dict(value,**parsed)
    except subprocess.TimeoutExpired:
        return dict(value,status='budget_exceeded',reason=kind+'_parse_budget_exceeded')
    except (OSError,ValueError):
        return dict(value,reason=kind+'_parse_failed')


def extract_pdf(core, evidence, *, max_pages=500, max_chars=60000, max_parser_seconds=15):
    return _extract(core,evidence,'pdf',max_pages,max_chars,max_parser_seconds)


def extract_docx(core, evidence, *, max_paragraphs=10000, max_chars=60000, max_parser_seconds=15):
    return _extract(core,evidence,'docx',max_paragraphs,max_chars,max_parser_seconds)


def _worker():
    # Production Linux: address-space cap includes decompressed streams and text.
    # Darwin supports CPU limits but not a reliable address-space limit.
    import resource
    resource.setrlimit(resource.RLIMIT_CPU,(10,10))
    if sys.platform.startswith('linux'):
        resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    parser={'pdf':_parse_pdf,'docx':_parse_docx}[sys.argv[1]]
    value=parser(sys.stdin.buffer.read(),int(sys.argv[2]),int(sys.argv[3]))
    sys.stdout.write(json.dumps(value))


if __name__=='__main__':
    _worker()
