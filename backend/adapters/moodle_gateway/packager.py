"""Private digest-addressed ZIP parts of intact adopted originals."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import zipfile
from . import contract
from .limits import ORIGINAL_PART_MAX_BYTES


class OriginalPackager:
    def __init__(self, material_reader, *, max_file_bytes=100*1024*1024,
                 max_bundle_bytes=512*1024*1024, max_part_bytes=ORIGINAL_PART_MAX_BYTES, wecom=False):
        self.wecom = wecom
        self.reader = material_reader
        self.file_limit, self.bundle_limit = max_file_bytes, max_bundle_bytes
        if type(max_part_bytes) is not int or not 0 < max_part_bytes <= ORIGINAL_PART_MAX_BYTES:
            raise ValueError('Invalid part limit')
        self.part_limit = max_part_bytes

    def build(self, bundle, staging_dir):
        bundle = contract.validate_bundle(bundle)
        root = Path(staging_dir); info = root.lstat()
        if not root.is_absolute() or not stat.S_ISDIR(info.st_mode) or root.resolve()!=root or info.st_uid!=os.getuid() or info.st_mode&0o077:
            raise ValueError('Private staging required')
        originals = []; seen = set(); total = 0; handoffs = []
        for ev in bundle['evidence_refs']:
            if ev['kind'] != 'original' or ev['sha256'] in seen:
                continue
            material = contract.to_material_ref(ev); material.validate()
            data = self.reader(material)
            if not isinstance(data, bytes) or not 0 < len(data) <= self.file_limit or hashlib.sha256(data).hexdigest()!=material.sha256:
                raise ValueError('Original integrity failed')
            total += len(data)
            if total > self.bundle_limit:
                raise ValueError('Package limit')
            name = material.original_name or ('original-'+material.sha256)
            if len(name)>200 or any(c in name for c in ('/','\\','\0')) or name in ('.','..') or any(ord(c)<32 for c in name):
                raise ValueError('Unsafe original name')
            seen.add(material.sha256)
            entry = (f'originals/{len(seen)}-{name}', data, material, ev)
            if len(data) > self.part_limit and not self.wecom:
                handoffs.append(self._handoff(entry, 'original_exceeds_upload_limit'))
            else:
                originals.append(entry)
        if self.wecom:
            return self._build_wecom(bundle,originals,root)
        # Reserve the worst-case part counters before choosing file groups.
        # Manifest + ZIP headers are included in each size check, even if a
        # single intact original fits the raw limit but its archive does not.
        groups = []; current = []; count_bound = max(1, len(originals))
        # Prefer the exact single ZIP, including at the byte boundary.
        if len(self._zip(bundle, originals, handoffs, 1, 1)[0]) <= self.part_limit:
            count_bound = 1
        for entry in originals:
            candidate = current + [entry]
            if len(self._zip(bundle, candidate, handoffs, count_bound, count_bound)[0]) <= self.part_limit:
                current = candidate
                continue
            if current:
                groups.append(current); current = []
            if len(self._zip(bundle, [entry], handoffs, count_bound, count_bound)[0]) > self.part_limit:
                handoffs.append(self._handoff(entry, 'zip_metadata_exceeds_upload_limit'))
            else:
                current = [entry]
        if current or not groups:
            groups.append(current)
        # New handoff metadata can increase earlier parts. Repartition with
        # the final gap set; an indivisible file that no longer fits is a gap.
        while True:
            kept = [entry for group in groups for entry in group]
            groups = []; current = []; added = False
            for entry in kept:
                if len(self._zip(bundle, current+[entry], handoffs, count_bound, count_bound)[0]) <= self.part_limit:
                    current.append(entry); continue
                if current:
                    groups.append(current); current = []
                if len(self._zip(bundle, [entry], handoffs, count_bound, count_bound)[0]) > self.part_limit:
                    handoffs.append(self._handoff(entry, 'zip_metadata_exceeds_upload_limit')); added = True
                else:
                    current = [entry]
            if current or not groups:
                groups.append(current)
            if not added:
                break
        parts = []
        for number, group in enumerate(groups, 1):
            data, manifest = self._zip(bundle, group, handoffs, number, len(groups))
            if len(data) > self.part_limit:
                raise ValueError('Part metadata limit')
            sha = hashlib.sha256(data).hexdigest()
            fd, tmp = tempfile.mkstemp(prefix='.moodle-package-', dir=root)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(data); f.flush(); os.fsync(f.fileno())
                os.replace(tmp, root/('package-'+sha+'.zip'))
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
            parts.append(dict(package_ref='package:'+sha, sha256=sha, bytes=len(data),
                              number=number, total=len(groups), manifest=manifest))
        if len(parts) == 1:
            package = dict(parts[0])
        else:
            # Aggregate identity is over immutable part identities, never sent
            # as a file and never passed to the original-package reader.
            sha = hashlib.sha256(json.dumps([(p['sha256'], p['bytes']) for p in parts], separators=(',',':')).encode()).hexdigest()
            package = dict(package_ref='packages:'+sha, sha256=sha, bytes=sum(p['bytes'] for p in parts),
                           manifest={'external_handoff':handoffs})
        return dict(package, parts=parts, external_handoff=handoffs)

    def _build_wecom(self,bundle,originals,root):
        from .volumes import zip_volumes
        # Keep every adopted original intact inside one recoverable archive.
        # Oversized archives travel as independently readable chunk ZIPs rather
        # than silently omitting a large original as on the legacy backend.
        data, manifest=self._zip(bundle,originals,[],1,1)
        volumes=zip_volumes(data,'moodle-originals.zip')
        parts=[]
        for number,(name,content,mime) in enumerate(volumes,1):
            sha=hashlib.sha256(content).hexdigest()
            fd,tmp=tempfile.mkstemp(prefix='.moodle-package-',dir=root)
            try:
                with os.fdopen(fd,'wb') as f:
                    f.write(content);f.flush();os.fsync(f.fileno())
                os.replace(tmp,root/('package-'+sha+'.zip'))
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            parts.append(dict(package_ref='package:'+sha,sha256=sha,bytes=len(content),
                number=number,total=len(volumes),manifest=manifest))
        if len(parts)==1:package=dict(parts[0])
        else:
            sha=hashlib.sha256(json.dumps([(p['sha256'],p['bytes']) for p in parts],separators=(',',':')).encode()).hexdigest()
            package=dict(package_ref='packages:'+sha,sha256=sha,bytes=sum(p['bytes'] for p in parts),manifest=manifest)
        return dict(package,parts=parts,external_handoff=[])

    @staticmethod
    def _handoff(entry, reason):
        path, data, material, ev = entry
        return dict(name=material.original_name, sha256=material.sha256, bytes=len(data),
                    status='external_handoff', reason=reason, url=ev.get('url'))

    @staticmethod
    def _zip(bundle, originals, handoffs, number, total):
        derived = copy.deepcopy(bundle)
        if handoffs:
            derived['coverage']['complete_within_scope'] = False
            for gap in handoffs:
                name = 'original:'+gap['sha256']
                derived['coverage']['items'].append(dict(name=name, status='external_handoff'))
                derived['missing_items'].append(name)
        manifest = dict(assignment_ref=bundle['assignment_ref'], as_of=bundle['as_of'],
            coverage=derived['coverage'], missing_items=derived['missing_items'], external_handoff=handoffs,
            part={'number':number, 'total':total},
            files=[dict(path=p, sha256=m.sha256, bytes=len(d), mime=m.mime) for p,d,m,ev in originals])
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            def write(name, data):
                # Repeated exports produce the same bytes/journal identities.
                info = zipfile.ZipInfo(name, date_time=(1980,1,1,0,0,0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                z.writestr(info, data)
            for p,d,m,ev in originals: write(p, d)
            write('derived/bundle.json', json.dumps(derived, ensure_ascii=False))
            write('manifest.json', json.dumps(manifest, ensure_ascii=False))
        return out.getvalue(), manifest
