"""Trusted local-upload reader. Never accepts paths from an MCP tool argument.

PDF enrollment converts physical pages with the pinned offline MarkItDown
PdfConverter. Physical page indices are zero based. EPUB locators use the actual spine,
heading path and a hash of extracted text, never invented page numbers.
"""
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import io
from importlib.metadata import version
from pathlib import Path, PurePosixPath
import posixpath
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile


class ReaderError(ValueError):
    pass


@dataclass(frozen=True)
class BookDocument:
    revision: str
    units: list
    cache_variant: str = ''


PDF_CONVERTER = 'markitdown-0.1.8-pdf-v1'


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _split(text, limit):
    text=text.strip()
    while text:
        end=min(limit,len(text))
        if end<len(text):
            boundary=max(text.rfind('\n',0,end),text.rfind(' ',0,end))
            if boundary>limit//2: end=boundary
        yield text[:end]
        text=text[end:].lstrip()


def _markdown_parts(text, page_index, limit):
    """Frame bounded converter output; do not parse/rewrite its text or tables."""
    header = '## PDF page %d (page_index=%d), part %%d\n\n' % (page_index+1, page_index)
    body_limit = limit - len(header % 9999)
    if body_limit < 1: raise ReaderError('invalid_chunk_limit')
    part = 0
    while text:
        end = min(body_limit, len(text))
        if end < len(text):
            boundary = text.rfind('\n', 0, end)
            if boundary > body_limit//2: end = boundary+1
        yield part, (header % part) + text[:end]
        text = text[end:]
        part += 1


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.path=[];self.parts=[];self.sections=[];self.heading=None;self.skip=0
    def flush(self):
        text=''.join(self.parts).strip()
        if text: self.sections.append((list(self.path),text))
        self.parts=[]
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'): self.skip+=1
        if self.skip: return
        if tag in ('h1','h2','h3','h4','h5','h6'):
            self.flush();self.heading=int(tag[1]);self.parts=[]
        elif tag in ('p','div','li','br','section'): self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style'):
            self.skip=max(0,self.skip-1);return
        if self.skip: return
        if tag in ('h1','h2','h3','h4','h5','h6') and self.heading:
            heading=''.join(self.parts).strip()
            self.path=self.path[:self.heading-1]+[heading]
            self.parts=[heading,'\n'];self.heading=None
        elif tag in ('p','div','li','section'): self.parts.append('\n')
    def handle_data(self,data):
        if not self.skip: self.parts.append(data)


def _xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ReaderError('xml_entities_forbidden')
    return ET.fromstring(data)


def _member(base, href):
    value=unquote(href.split('#',1)[0])
    if not value or ':' in value or '\\' in value or value.startswith('/'):
        raise ReaderError('invalid_epub_href')
    result=posixpath.normpath(posixpath.join(base,value))
    if result=='..' or result.startswith('../'): raise ReaderError('epub_path_escape')
    return result


def read_book(path, *, max_chars=24000, max_bytes=50*1024*1024):
    if '://' in str(path): raise ReaderError('local_file_required')
    if type(max_chars) is not int or not 64<=max_chars<=24000: raise ReaderError('invalid_chunk_limit')
    path=Path(path)
    if not path.is_file() or path.stat().st_size>max_bytes: raise ReaderError('source_unavailable_or_too_large')
    with path.open('rb') as f: data=f.read(max_bytes+1)
    if len(data)>max_bytes: raise ReaderError('source_too_large')
    revision=_hash(data); units=[]
    def append(text, locator):
        if not text.strip(): raise ReaderError('unit_has_no_extractable_text')
        for part, chunk in enumerate(_split(text,max_chars)):
            loc=dict(locator, part=part, text_hash=_hash(chunk.encode()))
            units.append(dict(unit_ref='u%06d'%len(units),locator=loc,text=chunk))
            if len(units)>10000: raise ReaderError('too_many_units')
    try:
        if path.suffix.lower()=='.pdf':
            from pypdf import PdfReader, PdfWriter
            from markitdown import StreamInfo
            from markitdown.converters import PdfConverter
            if version('markitdown') != '0.1.8': raise ReaderError('pdf_converter_version_mismatch')
            reader=PdfReader(io.BytesIO(data),strict=True)
            if reader.is_encrypted: raise ReaderError('encrypted_pdf_unsupported')
            if len(reader.pages)>10000: raise ReaderError('too_many_pages')
            converter=PdfConverter()
            for index,page in enumerate(reader.pages):
                original=page.extract_text() or ''
                if not original.strip(): raise ReaderError('unit_has_no_extractable_text')
                writer=PdfWriter();writer.add_page(page)
                stream=io.BytesIO();writer.write(stream);stream.seek(0)
                markdown=converter.convert(stream,StreamInfo(extension='.pdf',mimetype='application/pdf')).markdown
                if not isinstance(markdown,str) or not markdown.strip():
                    raise ReaderError('unit_has_no_extractable_text')
                for part,chunk in _markdown_parts(markdown,index,max_chars):
                    loc=dict(format='pdf',page_index=index,part=part,content_format='markdown',
                             converter=PDF_CONVERTER,source_text_hash=_hash(original.encode()),
                             page_markdown_hash=_hash(markdown.encode()),text_hash=_hash(chunk.encode()))
                    units.append(dict(unit_ref='u%06d'%len(units),locator=loc,text=chunk))
                    if len(units)>10000: raise ReaderError('too_many_units')
        elif path.suffix.lower()=='.epub':
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos=archive.infolist()
                if len(infos)>10000 or sum(i.file_size for i in infos)>100*1024*1024:
                    raise ReaderError('epub_expansion_limit')
                if len({i.filename for i in infos})!=len(infos): raise ReaderError('duplicate_epub_members')
                if 'META-INF/encryption.xml' in archive.namelist(): raise ReaderError('encrypted_epub_unsupported')
                container=_xml(archive.read('META-INF/container.xml'))
                roots=[el.attrib['full-path'] for el in container.iter() if el.tag.split('}')[-1]=='rootfile']
                if len(roots)!=1: raise ReaderError('ambiguous_epub_package')
                package_path=_member('',roots[0]); package=_xml(archive.read(package_path))
                manifest={el.attrib['id']:el.attrib for el in package.iter() if el.tag.split('}')[-1]=='item'}
                spine=[el.attrib['idref'] for el in package.iter() if el.tag.split('}')[-1]=='itemref']
                for index,ref in enumerate(spine):
                    item=manifest[ref]
                    if item.get('media-type') not in ('application/xhtml+xml','text/html'): raise ReaderError('nontext_spine_unsupported')
                    href=_member(str(PurePosixPath(package_path).parent),item['href'])
                    html=_HTML();html.feed(archive.read(href).decode('utf-8-sig'));html.close();html.flush()
                    if not html.sections: raise ReaderError('unit_has_no_extractable_text')
                    for section,(heading,text) in enumerate(html.sections):
                        append(text,dict(format='epub',spine_index=index,href=href,heading_path=heading,section=section))
        else: raise ReaderError('unsupported_book_format')
    except ReaderError: raise
    except Exception as exc:
        # Parser-specific errors (including pypdf PdfReadError) share one
        # bounded failure contract; never treat malformed sources as empty.
        raise ReaderError('book_parse_unavailable') from exc
    if not units: raise ReaderError('empty_book')
    return BookDocument(revision,units,PDF_CONVERTER if path.suffix.lower()=='.pdf' else '')
