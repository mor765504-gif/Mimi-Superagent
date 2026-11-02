"""Deterministic standalone ZIP volumes; concatenate numbered payload chunks.

Each ZIP has a manifest with the original digest, byte offsets and total count.
Every volume is independently readable by stdlib zipfile; no split-ZIP extension
or platform-specific executable is required to recover an oversized original.
"""
import hashlib
import io
import json
import zipfile

LIMIT = 20_000_000


def zip_volumes(content, filename, *, limit=LIMIT):
    if not isinstance(content,bytes) or not content:raise ValueError('original_file_required')
    if len(content)<=limit:return [(filename,content,None)]
    # ZIP_STORED makes overhead exact/bounded even for incompressible input.
    chunk_size=limit-4096
    if chunk_size<=0:raise ValueError('volume_limit_too_small')
    total=(len(content)+chunk_size-1)//chunk_size
    digest=hashlib.sha256(content).hexdigest()
    result=[]
    for index,offset in enumerate(range(0,len(content),chunk_size),1):
        chunk=content[offset:offset+chunk_size]
        manifest=dict(original_name=filename,sha256=digest,bytes=len(content),number=index,total=total,
                      part={'number':index,'total':total},offset=offset,chunk_sha256=hashlib.sha256(chunk).hexdigest(),reassemble='concatenate chunks in number order')
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED) as z:
            for name,data in [('chunk-%06d.bin'%index,chunk),('manifest.json',json.dumps(manifest,ensure_ascii=False).encode())]:
                info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.external_attr=0o600<<16
                z.writestr(info,data)
        data=out.getvalue()
        if len(data)>limit:raise ValueError('volume_metadata_exceeds_limit')
        result.append((f'moodle-originals-{index:06d}-of-{total:06d}.zip',data,'application/zip'))
    return result
