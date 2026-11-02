"""Acquisition primitives; Core owns adoption, authorization and delivery."""
from .download import DownloadError, DownloadResult, Resolver, Response, Transport, download
from .epub_verify import verify_epub
from .pdf_verify import verify_pdf

__all__ = ['DownloadError', 'DownloadResult', 'Resolver', 'Response', 'Transport',
           'download', 'verify_epub', 'verify_pdf']
