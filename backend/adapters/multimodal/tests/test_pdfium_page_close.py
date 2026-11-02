import io
import sys
import types
import unittest
from unittest.mock import patch

from adapters.multimodal import pdf_ocr


class _Bitmap:
    def __init__(self): self.closed = False
    def to_pil(self):
        from PIL import Image
        return Image.new('RGB', (10, 10), 'white')
    def close(self): self.closed = True


class _Page:
    """pypdfium2 5.x: PdfPage has close() but no context-manager protocol."""
    def __init__(self): self.closed = False
    def get_size(self): return (595.0, 842.0)
    def render(self, scale): return _Bitmap()
    def close(self): self.closed = True


class _Doc:
    def __init__(self, raw): self.page = _Page()
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def __getitem__(self, index): return self.page


class PageWithoutContextManagerTests(unittest.TestCase):
    def test_rasterize_closes_page_without_with_protocol(self):
        docs = []
        def make(raw):
            docs.append(_Doc(raw)); return docs[-1]
        fake = types.SimpleNamespace(PdfDocument=make)
        with patch.dict(sys.modules, {'pypdfium2': fake}):
            out = pdf_ocr.rasterize_page(b'%PDF', 1)
        self.assertTrue(out.startswith(b'\x89PNG'))
        self.assertTrue(docs[0].page.closed)


if __name__ == '__main__':
    unittest.main()
