"""Host-only MM canonical-read assembly; no issuer, catalogue or ambient grant.

Only the current invocation's real Core read guard enables the MM domain
exception. Durable owner records restore identity, never a permission ticket.
"""
import json
from adapters.capability_contracts import MaterialRef
from .retention import (Retention,HostBinding,AuthorizationError,AuthorizationUnavailable,
                        DomainReferenceUnavailable,DomainReferenceNotFound)
from .service import LinkIntakeService


class MMExistingRecords:
    def __init__(self,registry):
        from adapters.multimodal.production import MaterialRegistry
        if type(registry) is not MaterialRegistry:raise PermissionError('mm_domain_owner_required')
        self.registry=registry

    def _owner(self,binding):
        if not isinstance(binding,HostBinding) or binding.owner!=self.registry.owner:
            raise PermissionError('mm_domain_owner_mismatch')

    def opaque(self,blob_ref):
        return 'mm-original:'+json.dumps([self.registry.owner,blob_ref],separators=(',',':'))

    def find(self,material,binding):
        self._owner(binding);material.validate()
        exact=self.registry.lookup(material.blob_ref)
        if exact is None:return None
        if exact!=material:raise PermissionError('mm_exact_original_mismatch')
        return self.opaque(material.blob_ref)

    def resolve(self,opaque_ref,binding):
        self._owner(binding)
        try:
            if not isinstance(opaque_ref,str) or not opaque_ref.startswith('mm-original:'):
                raise ValueError()
            fields=json.loads(opaque_ref[len('mm-original:'):])
            if (not isinstance(fields,list) or len(fields)!=2 or fields[0]!=binding.owner
                    or not isinstance(fields[1],str) or not fields[1]
                    or self.opaque(fields[1])!=opaque_ref):raise ValueError()
        except (ValueError,TypeError):
            raise PermissionError('mm_domain_reference_invalid') from None
        return self.registry.lookup(fields[1])


class _MMReadAuthority:
    def __init__(self,guard,binding,derived_store=None):
        self.guard,self.binding,self.derived_store=guard,binding,derived_store
    def authorize(self,selector,*,owner,task,resource,action):
        if (action!='read' or (owner,task,selector)!=
                (self.binding.owner,self.binding.task,self.binding.selector)
                ):return False
        from adapters.multimodal.production import MaterialAuthorityUnavailable
        try:
            ref=MaterialRef.from_dict(resource)
            if resource==self.guard.query['material']:self.guard.check(ref)
            else:
                from adapters.multimodal.job_store import ProcessingJobStore
                if type(self.derived_store) is not ProcessingJobStore:return False
                self.derived_store.check_derived_read(ref,self.guard,action='resume')
        except PermissionError:return False
        except MaterialAuthorityUnavailable:
            raise AuthorizationUnavailable('current_authority_unavailable') from None
        return True


class _MMReadRetention(Retention):
    def _validate_domain_material(self,material,opaque,binding,action):
        if action!='read':return super()._validate_domain_material(material,opaque,binding,action)
        if type(self.existing) is not MMExistingRecords:raise PermissionError('mm_domain_owner_required')
        self.existing._owner(binding)
        material.validate()
        if material.kind!='original' or self.existing.opaque(material.blob_ref)!=opaque:
            raise PermissionError('mm_original_required')


def read_mm_original(material,reader,*,host_ctx):
    """Create a read-only assembly for this invocation, consuming its live guard.

    The caller supplies the already controlled descriptor's bounded reader.
    No file is reopened and this assembly is never cached in a long-lived host.
    """
    from adapters.multimodal.production import (MaterialReadGuard,MaterialAuthorityUnavailable,
                                                MaterialLookupUnavailable)
    guard=host_ctx.get('material_read_guard');registry=host_ctx.get('material_registry')
    if host_ctx.get('material_authority_required') is not True or type(guard) is not MaterialReadGuard:
        raise PermissionError('current_mm_invocation_required')
    try:
        binding=HostBinding(guard.binding['owner'],guard.binding['task'],guard.binding['selector'])
        if (host_ctx.get('owner_ref')!=binding.owner or host_ctx.get('task_ref')!=binding.task
                or host_ctx.get('chat_id')!=guard.binding['chat'] or guard.query['action']!='read'):
            raise PermissionError('mm_invocation_binding_mismatch')
        records=MMExistingRecords(registry)
        opaque=records.find(material,binding)
        if opaque is None:raise DomainReferenceNotFound('domain_reference_not_found')
        retention=_MMReadRetention(registry.root,_MMReadAuthority(guard,binding,
            host_ctx.get('processing_job_store')),existing_records=records)
        service=LinkIntakeService(None,None,None,retention,binding,None)
        return service.read(opaque,reader)
    except (MaterialLookupUnavailable,DomainReferenceUnavailable,AuthorizationUnavailable):
        raise MaterialAuthorityUnavailable('canonical_material_read_unavailable') from None
    except (AuthorizationError,DomainReferenceNotFound):
        raise PermissionError('current_canonical_material_required') from None
