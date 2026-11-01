"""Trusted host composition; never expose the provider or selector to clients."""
from deploy.mimi_cli.enterprise_service import EnterpriseService
from deploy.mimi_cli.native_import_approval import NativeImportApprovalPort


def bind_finance_import(core_host, *, bindings, materials, native_provider=None, native_action_journal=None, **enterprise_options):
    if bindings is not core_host.native_enterprise_bindings or materials.store is not core_host.store:
        raise ValueError('finance_import_requires_current_core_owners')
    if 'native_import_port' in enterprise_options:
        raise ValueError('duplicate_native_import_port')
    from assisthub_core.memory_service import _WriterFence
    if not isinstance(core_host.store._lock, _WriterFence):
        raise ValueError('finance_import_requires_installed_reentrant_writer_fence')
    action_verifier = None
    source = core_host.material_authority.ui26_native_source
    if native_action_journal is not None:
        from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionJournal, NativeFinanceActionVerifier
        from deploy.mimi_cli.ui26_finance_approval import UI26FinanceTypedApprovalProvider
        if (type(native_action_journal) is not NativeFinanceActionJournal or source is None or
                source.ownership is not native_action_journal.ownership or source.finance_journal is not None or
                type(native_provider) is not UI26FinanceTypedApprovalProvider or native_provider.source is not source):
            raise ValueError('native_finance_action_owners_mismatch')
        action_verifier=NativeFinanceActionVerifier(journal=native_action_journal,authority=core_host.material_authority)
        source.finance_journal=native_action_journal
    port=NativeImportApprovalPort(bindings=bindings,materials=materials,provider=native_provider,action_verifier=action_verifier)
    try:
        service=EnterpriseService(core_host.store,bindings.session_context,native_import_port=port,**enterprise_options).bind(core_host)
    except BaseException:
        if native_action_journal is not None:
            source.finance_journal=None
        raise
    return service,port
