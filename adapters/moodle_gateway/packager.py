"""Private local ZIP from adopted originals. No publisher or credential reads."""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import zipfile
from . import contract


class OriginalPackager:
    def __init__(self, material_reader, *, max_file_bytes=100*1024*1024,max_bundle_bytes=512*1024*1024):
        self.reader=material_reader;self.file_limit=max_file_bytes;self.bundle_limit=max_bundle_bytes

    def build(self,bundle,staging_dir):
        bundle=contract.validate_bundle(bundle)
        root=Path(staging_dir);info=root.lstat()
        if not root.is_absolute() or not stat.S_ISDIR(info.st_mode) or root.resolve()!=root or info.st_uid!=os.getuid() or info.st_mode&0o077:
            raise ValueError('Private staging required')
        originals=[];seen=set();total=0
        for ev in bundle['evidence_refs']:
            if ev['kind']!='original' or ev['sha256'] in seen:continue
            material=contract.to_material_ref(ev);material.validate()
            data=self.reader(material)
            if not isinstance(data,bytes) or not 0<len(data)<=self.file_limit or hashlib.sha256(data).hexdigest()!=material.sha256:
                raise ValueError('Original integrity failed')
            total+=len(data)
            if total>self.bundle_limit:raise ValueError('Package limit')
            name=material.original_name or ('original-'+material.sha256)
            if len(name)>200 or any(c in name for c in ('/','\\','\0')) or name in ('.','..') or any(ord(c)<32 for c in name):raise ValueError('Unsafe original name')
            path=f'originals/{len(originals)+1}-{name}'
            originals.append((path,data,material));seen.add(material.sha256)
        # A package may contain no attachments when the authoritative bundle
        # explicitly reports absence; its original page/coverage remain in JSON.
        manifest={'assignment_ref':bundle['assignment_ref'],'as_of':bundle['as_of'],
            'coverage':bundle['coverage'],'missing_items':bundle['missing_items'],
            'files':[{'path':p,'sha256':m.sha256,'bytes':len(d),'mime':m.mime} for p,d,m in originals]}
        fd,tmp=tempfile.mkstemp(prefix='.moodle-package-',dir=root);os.close(fd)
        try:
            with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED) as z:
                for p,d,m in originals:z.writestr(p,d)
                z.writestr('derived/bundle.json',json.dumps(bundle,ensure_ascii=False))
                z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
            with open(tmp,'rb') as f:
                os.fsync(f.fileno());data=f.read()
            if len(data)>self.bundle_limit:raise ValueError('Package limit')
            sha=hashlib.sha256(data).hexdigest();os.replace(tmp,root/('package-'+sha+'.zip'))
            return {'package_ref':'package:'+sha,'sha256':sha,'bytes':len(data),'manifest':manifest}
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
