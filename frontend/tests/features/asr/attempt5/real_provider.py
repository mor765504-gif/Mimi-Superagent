"""C0-only runtime factory. Importing this module never reads host files/keys."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import stat

from bootstrap import stop_check


def projection(path):
    from adapters.multimodal import production as p
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('trusted_projection_path_required')
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o027:
        raise ValueError('root_managed_projection_required')
    for directory in (path.parent, *path.parent.parents):
        current = directory.stat()
        if current.st_uid != 0 or current.st_mode & 0o022:
            raise ValueError('root_managed_projection_ancestry_required')
    config = p.read_json(path)
    if config.get('free_quota_only_confirmed') is not True:
        raise ValueError('existing_outbound_policy_not_confirmed')
    return config


def provider_factory(*, host_projection, binding_file, verified_account_policy,
                     confirmed_unmanaged_account=False, owner_budget=None):
    """No root/budget override. Managed owner_budget is a trusted Python port.

    The owner port must already hold the owner's native invocation lease for
    this exact attempt when used. CLI refuses managed roots; C0/I0 owns wiring.
    """
    stop_check()
    if verified_account_policy is not True:
        raise ValueError('c0_account_policy_review_required')
    if os.geteuid() == 0 or pwd.getpwuid(os.geteuid()).pw_name != 'hermes':
        raise ValueError('existing_hermes_uid_required')
    from adapters.multimodal import production as p
    from adapters.multimodal.host import load_bailian_binding, controlled_secret_reader
    from account_usage import ExistingAccount, AccountUsageMirror
    from live_candidate import make_client
    config = projection(host_projection)
    root = p.private_root(config['blob_root'])
    marker = root/'mm-domain.json'
    managed = marker.exists() or marker.is_symlink()
    if not managed and confirmed_unmanaged_account is not True:
        raise ValueError('c0_explicit_mm_domain_check_required')
    # ExistingAccount rejects an existing managed marker without its owner port
    # BEFORE metadata binding construction or credential reader construction.
    account = ExistingAccount(root, owner_budget=owner_budget)
    binding = load_bailian_binding(binding_file)  # metadata selection; no key lookup
    if (binding.region != 'cn-beijing' or binding.budget_ref != p.BUDGET_REF or
            'qwen3-asr-flash' not in binding.allowed_model_ids or 'audio' not in binding.data_policy):
        raise ValueError('existing_account_asr_binding_required')
    # No custom reader, copied key, env key, key argv or new reader implementation.
    reader = controlled_secret_reader(binding_file, binding)
    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    selected = fingerprint(config)

    class ShortSyncTransport(p.FreeOnlyTransport):
        def authorize_request(self):
            stop_check()
            current = projection(host_projection)
            if fingerprint(current) != selected:
                raise ValueError('host_projection_changed')
            super().authorize_request()

        def handle_request(self, request):
            if (request.method != 'POST' or str(request.url) !=
                    'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'):
                raise ValueError('canary_sync_endpoint_only')
            return super().handle_request(request)

    def build(mm):
        if root == mm.guard.root or root in mm.guard.root.parents or mm.guard.root in root.parents:
            raise ValueError('account_and_canary_roots_must_be_disjoint')
        return make_client(binding, ShortSyncTransport(confirmed=True), reader, AccountUsageMirror(account, mm))
    build.account_root = root
    return build, account
