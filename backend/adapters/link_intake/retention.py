"""Narrow fallback adopted references, never a global material/pin catalogue.

Domain resource/school artifacts, MM sidecars and export manifests remain owned
by their existing services. Stored selector/binding is identity, NOT permission.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid
from adapters.capability_contracts import MaterialRef
from .contracts import bounded_text
from .fetch import private_root

class AuthorizationError(PermissionError): pass
class AuthorizationUnavailable(AuthorizationError): pass
class DomainReferenceUnavailable(AuthorizationError): pass
class DomainReferenceNotFound(AuthorizationError): pass

@dataclass(frozen=True)
class HostBinding:
    """Constructed by the privileged host, never parsed from model options."""
    owner: str
    task: str
    selector: str
    def __post_init__(self):
        for name in ('owner','task','selector'): bounded_text(getattr(self,name),name)

class Retention:
    def __init__(self,root,authority,*,existing_records=None):
        self.root=Path(root)
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=private_root(self.root); info=os.fstat(fd); self.identity=(info.st_dev,info.st_ino); os.close(fd)
        self.authority=authority; self.existing=existing_records
    def _fd(self):
        fd=private_root(self.root); info=os.fstat(fd)
        if (info.st_dev,info.st_ino)!=self.identity:
            os.close(fd); raise AuthorizationError('retention_root_changed')
        return fd
    @staticmethod
    def validate_material(material):
        if not isinstance(material,MaterialRef): raise ValueError('adopted_material_required')
        material.validate()
        if material.kind!='original' or material.source_ref.get('access') not in ('public','private'):
            raise ValueError('original_explicit_access_required')
    def authorize(self,binding,resource,action):
        if not isinstance(binding,HostBinding): raise AuthorizationError('host_binding_required')
        if action not in ('resolve','fetch','adopt','retain','read','derive','export'):
            raise AuthorizationError('unknown_action')
        if isinstance(resource,MaterialRef): resource=resource.to_dict()
        try:
            granted=self.authority.authorize(binding.selector,owner=binding.owner,task=binding.task,
                                             resource=resource,action=action)
        except Exception as exc: raise AuthorizationUnavailable('current_authority_unavailable') from exc
        if granted is not True: raise AuthorizationError('current_authority_required')
    def _read(self,opaque):
        if not isinstance(opaque,str) or re.fullmatch(r'ref:[0-9a-f]{64}',opaque) is None:
            raise AuthorizationError('unknown_adopted_ref')
        root_fd=self._fd(); fd=None
        try:
            fd=os.open(opaque[4:]+'.json',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077 or info.st_size>65536:
                raise AuthorizationError('invalid_retained_ref')
            with os.fdopen(fd,'r') as stream:
                fd=None; row=json.load(stream)
            if not isinstance(row,dict) or set(row)!={'opaqueRef','exactMaterialRef','hostBinding','authoritySourceSelector'} or row['opaqueRef']!=opaque:
                raise AuthorizationError('invalid_retained_ref')
            material=MaterialRef.from_dict(row['exactMaterialRef']); self.validate_material(material)
            if not isinstance(row['hostBinding'],dict) or set(row['hostBinding'])!={'owner','task'}:
                raise AuthorizationError('invalid_retained_binding')
            binding=HostBinding(**row['hostBinding'],selector=row['authoritySourceSelector'])
            expected=self._opaque(material,binding)
            if expected!=opaque: raise AuthorizationError('retained_identity_changed')
            return material,binding
        except AuthorizationError: raise
        except (OSError,ValueError,TypeError,KeyError) as exc:
            raise AuthorizationError('invalid_retained_ref') from exc
        finally:
            if fd is not None: os.close(fd)
            os.close(root_fd)
    @staticmethod
    def _opaque(material,binding):
        # Content-addressed exact-reference + binding identity for repeat adoption.
        data={'material':material.to_dict(),'owner':binding.owner,'task':binding.task,'selector':binding.selector}
        return 'ref:'+hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    def retain(self,material,binding):
        self.validate_material(material); self.authorize(binding,material,'retain')
        if self.existing is None: raise ValueError('domain_ownership_lookup_required')
        if self.existing is not None:
            opaque=self.existing.find(material,binding)
            if opaque is not None:
                if not isinstance(opaque,str) or not opaque or opaque.startswith('ref:'):
                    raise ValueError('domain_reference_invalid')
                exact=self.existing.resolve(opaque,binding)
                if exact!=material: raise ValueError('domain_material_mismatch')
                return opaque
        opaque=self._opaque(material,binding)
        row={'opaqueRef':opaque,'exactMaterialRef':material.to_dict(),
             'hostBinding':{'owner':binding.owner,'task':binding.task},'authoritySourceSelector':binding.selector}
        encoded=json.dumps(row,sort_keys=True,separators=(',',':')).encode()
        if len(encoded)>65536: raise ValueError('retention_metadata_limit')
        fd=self._fd(); temp='pending-'+uuid.uuid4().hex
        try:
            try:
                current,current_binding=self._read(opaque)
            except AuthorizationError:
                # Corruption or symlink never permits replacing an existing record.
                try: os.stat(opaque[4:]+'.json',dir_fd=fd,follow_symlinks=False)
                except FileNotFoundError: pass
                else: raise
            else:
                if current!=material or current_binding!=binding: raise ValueError('retention_conflict')
                return opaque
            out=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(out,'wb') as stream:
                stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
            # Link publishes without overwriting another host writer's record.
            try: os.link(temp,opaque[4:]+'.json',src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            except FileExistsError:
                current,current_binding=self._read(opaque)
                if current!=material or current_binding!=binding: raise ValueError('retention_conflict')
            os.fsync(fd)
            return opaque
        finally:
            try: os.unlink(temp,dir_fd=fd)
            except FileNotFoundError: pass
            os.close(fd)
    def _validate_domain_material(self,material,opaque,binding,action):
        self.validate_material(material)
    def get(self,opaque,binding,action):
        if not isinstance(binding,HostBinding) or not isinstance(opaque,str):
            raise AuthorizationError('host_binding_required')
        if opaque.startswith('ref:'):
            material,stored=self._read(opaque)
            if stored!=binding: raise AuthorizationError('host_binding_mismatch')
        elif self.existing is not None:
            try:
                material=self.existing.resolve(opaque,binding)
                if material is None: raise DomainReferenceNotFound('domain_reference_not_found')
                self._validate_domain_material(material,opaque,binding,action)
            except DomainReferenceNotFound: raise
            except Exception as exc: raise DomainReferenceUnavailable('domain_reference_unavailable') from exc
        else: raise AuthorizationError('unknown_adopted_ref')
        self.authorize(binding,material,action)
        return material
