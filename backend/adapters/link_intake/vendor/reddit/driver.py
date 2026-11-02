"""Isolated GPL-2.0-only gallery program; JSON data only, no network/imported host."""
import json
import sys
from gallery import GallerySlice

class SilentLog:
    def warning(self,*args):pass
    def error(self,*args):pass
    def debug(self,*args):pass

raw=sys.stdin.buffer.read(2*1024*1024+1)
if len(raw)>2*1024*1024:raise ValueError('gallery_input_limit')
source=json.loads(raw)
extractor=GallerySlice();extractor.log=SilentLog()
urls=list(extractor._extract_gallery(source))
result=json.dumps(urls).encode()
if len(result)>2*1024*1024:raise ValueError('gallery_output_limit')
sys.stdout.buffer.write(result)
