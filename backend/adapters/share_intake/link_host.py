"""Trusted single-user Share Intake host for the existing twelve platform leaves.

This facade shares the existing daemon/socket/profile-fixed delivery channels.
No model-provided owner, path, credentials, delivery target or authorization.
Only public provider resolutions are acquired. Native multimodal authorization
and paid/free quota gates are unchanged; this path returns original files.
"""
from copy import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time
import uuid

from adapters.capability_contracts import MaterialRef
from adapters.link_intake.fetch import SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from adapters.link_intake.completeness import (plan_candidates,unknown_completeness,
    validate_completeness,required_complete,MAX_TOTAL_BYTES)
from . import cards, signer
from .cache import SnapshotMissing
from .delivery_recovery import recovery_plan, require_current


def derivation_receipt_data(data):
    """Release text length or the exact finite diagnosis, never full content."""
    from .document_deriver import unsupported_outputs_data
    text = data.get('text')
    result = dict(parser=data.get('parser') if type(data.get('parser')) is str
                  and len(data['parser']) <= 64 else None,
                  text_characters=len(text) if isinstance(text, str) else 0)
    diagnosis = unsupported_outputs_data(data.get('requested_outputs'))
    if diagnosis is not None and all(data.get(key) == value for key, value in diagnosis.items()):
        result.update(diagnosis)
    return result


def extract_url(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 16384:
        raise ValueError('invalid_input')
    # Chinese punctuation adjoining a URL belongs to the share prose. ASCII
    # query punctuation is preserved; platform leaves still validate the URL.
    urls = re.findall(r'https?://[^\s<>"\u3000，。！？；：、（）【】]+', text)
    urls = list(dict.fromkeys(url.rstrip('.,!;:)]}') for url in urls))
    if len(urls) != 1:
        raise ValueError('multiple_urls' if urls else 'invalid_url')
    return urls[0]


def provider_registry(fetcher, locators, *, clock=None):
    from adapters.link_intake.providers.bilibili import BilibiliProvider
    from adapters.link_intake.providers.douyin import DouyinProvider
    from adapters.link_intake.providers.youtube import YouTubeProvider
    from adapters.link_intake.providers.x import XProvider
    from adapters.link_intake.providers.reddit import RedditProvider
    from adapters.link_intake.providers.xiaohongshu import XiaohongshuProvider
    from adapters.link_intake.providers.instagram import InstagramProvider
    from adapters.link_intake.providers.tiktok import TikTokProvider
    from adapters.link_intake.providers.wechat import WeChatProvider
    from adapters.link_intake.providers.chatgpt import ChatGPTProvider
    from adapters.link_intake.providers.claude import ClaudeProvider
    from adapters.link_intake.providers.claude_artifact import ClaudePublishedArtifactProvider
    from adapters.link_intake.providers.gemini import GeminiProvider
    classes = dict(bilibili=BilibiliProvider, douyin=DouyinProvider, youtube=YouTubeProvider,
        x=XProvider, reddit=RedditProvider, xiaohongshu=XiaohongshuProvider,
        instagram=InstagramProvider, tiktok=TikTokProvider, wechat=WeChatProvider,
        chatgpt=ChatGPTProvider, claude=ClaudeProvider, gemini=GeminiProvider,
        claude_artifact=ClaudePublishedArtifactProvider)
    return ProviderRegistry({name: cls(fetcher=fetcher, locators=locators, clock=clock)
                             for name, cls in classes.items()})


def supported_url(url):
    # Discovery needs no network, filesystem, credentials or locator vault.
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or '').lower()
    return host in {
        'bilibili.com', 'www.bilibili.com', 'b23.tv', 'douyin.com', 'www.douyin.com',
        'iesdouyin.com', 'www.iesdouyin.com', 'v.douyin.com', 'youtube.com', 'www.youtube.com',
        'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtu.be', 'x.com', 'www.x.com', 'm.x.com', 'mobile.x.com',
        'twitter.com', 'www.twitter.com', 'm.twitter.com', 'mobile.twitter.com',
        'reddit.com', 'www.reddit.com', 'old.reddit.com', 'new.reddit.com', 'np.reddit.com', 'm.reddit.com', 'redd.it', 'xiaohongshu.com',
        'www.xiaohongshu.com', 'xhslink.com', 'xhslink.cn', 'instagram.com', 'www.instagram.com',
        'tiktok.com', 'www.tiktok.com', 'vm.tiktok.com', 'vt.tiktok.com', 'mp.weixin.qq.com',
        'claude.ai', 'claude.site', 'gemini.google.com', 'g.co', 'share.gemini.google'}


class _InvocationAuthority:
    """Current fixed-channel request; discarded after this synchronous invocation.

    Socket access and channel targets are the existing single-user Share Intake
    trust boundary. Persisted references are identity only. An inactive binding
    or any private resolution cannot grant a read/export on a later invocation.
    """
    def __init__(self, binding, deadline):
        self.binding, self.active = binding, True
        self.deadline=deadline

    def authorize(self, selector, *, owner, task, resource, action):
        if not self.active or time.monotonic()>=self.deadline or (selector, owner, task) != (self.binding.selector, self.binding.owner, self.binding.task):
            return False
        if not isinstance(resource, dict):
            return False
        if action in ('resolve', 'fetch'):
            return ('url' in resource and len(resource) == 1 or resource.get('access') == 'public')
        if action == 'adopt' and resource.get('access') == 'public':
            return True
        return resource.get('kind') == 'original' and resource.get('source_ref', {}).get('access') == 'public'


class _SnapshotRecords:
    """Consult the actual existing Share Intake snapshot domain before fallback."""
    def __init__(self, store):
        self.store = store

    def find(self, material, binding):
        if not self.store.root.exists():
            return None
        for path in self.store.root.iterdir():
            try:
                meta = self.store.read_json(path.name, 'meta.json')
            except SnapshotMissing:
                continue
            # Corrupt known domain state is uncertainty, never confirmed absence.
            if meta.get('host_binding') == vars(binding) and meta.get('material_ref') == material.to_dict():
                return 'share-original:' + path.name
        return None

    def resolve(self, opaque, binding):
        if not opaque.startswith('share-original:'):
            return None
        meta = self.store.read_json(opaque.removeprefix('share-original:'), 'meta.json')
        if meta.get('host_binding') != vars(binding):
            raise PermissionError('snapshot_binding_mismatch')
        return MaterialRef.from_dict(meta['material_ref'])


MESSAGES = {
    'http_access_denied': '平台接口拒绝了这次请求；尚不能确定是登录、区域还是平台访问策略。',
    'http_unavailable': '平台请求返回错误；没有取得对应文件，尚不能确定具体原因。',
    'request_deadline': '本次处理超过时限，未完成的文件没有标成成功。',
    'size_limit': '原件超过现有下载大小上限，没有保存为完整文件。',
    'private': '现有工具报告此内容需要访问权限；没有下载或绕过登录。',
    'rate_limited': '平台限制了请求频率，请稍后再试。',
    'deleted': '平台报告此内容已删除或失效。',
    'not_found': '平台返回内容不存在或链接已失效。',
    'unsupported_platform': '这个链接尚无对应的平台工具。',
    'unavailable': '现有平台工具未取得可验证的公开内容；可能是页面结构或访问限制，不能断言服务器拒绝。',
    'resolution_failed': '现有平台工具解析失败，尚未取得文件。',
    'current_authority_required': '本次转链接的固定聊天授权不可用。',
}


class LinkHost:
    def __init__(self, fetcher, core, blob_root, retention_root, *, clock=None,media_backend=None,douyin_backend_factory=None,article_node=None,social_context=None,release_authority=None,receipt_journal=None):
        self.fetcher, self.core = fetcher, core
        self.blob_root, self.retention_root = Path(blob_root), Path(retention_root)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.media_backend=media_backend
        self.release_authority, self.receipt_journal = release_authority, receipt_journal
        if douyin_backend_factory is not None and not callable(douyin_backend_factory):raise ValueError('douyin_backend_factory_invalid')
        self.douyin_backend_factory=douyin_backend_factory
        from .article_runtime import configured_node
        self.article_node=configured_node(article_node)
        # This trusted host captures native post bytes first. The generic leaf
        # keeps its public oEmbed default; models cannot choose source/config.
        self.social_context={'x_content_source':'fxembed',**dict(social_context or {})}
        if (not set(self.social_context)<={'x_content_source','reddit_comment_scope'}
                or self.social_context['x_content_source'] not in ('fxembed','oembed','syndication')
                or self.social_context.get('reddit_comment_scope','loaded_snapshot') not in ('none','loaded_snapshot')):
            raise ValueError('social_host_context_invalid')
        if not self.blob_root.is_absolute() or not self.blob_root.is_dir() or self.blob_root.resolve() != self.blob_root:
            raise ValueError('link_blob_root_invalid')

    def _export_subtitles(self, store, file, source, *, deadline=None):
        from .content_export import adopted_subtitles_guarded
        if self.release_authority is None:
            raise PermissionError('current_release_authority_unavailable')
        binding = self.release_authority.binding_for(file['snapshot_id'], operation='export',
                                                      content_sha256=file['sha256'])
        return adopted_subtitles_guarded(store, file, source, deadline=deadline,
                                         binding=binding, authority=self.release_authority)

    def _assemble_offline(self, module, parsed, completeness, provider, candidate_files,
                          positions, store, source):
        from .content_export import assemble_offline_guarded
        if self.release_authority is None:
            raise PermissionError('current_release_authority_unavailable')
        binding = self.release_authority.binding_for(source['snapshot_id'], operation='export',
                                                      content_sha256=source['sha256'])
        asset_bindings = {cid: self.release_authority.binding_for(file['snapshot_id'], operation='export')
                          for cid, file in candidate_files.items()}
        return assemble_offline_guarded(module, parsed, completeness, provider, candidate_files,
            positions, store, binding=binding, authority=self.release_authority,
            asset_bindings=asset_bindings, article_node=self.article_node)

    def _download_url(self, share, snapshot_id):
        if self.release_authority is None:
            raise PermissionError('current_release_authority_unavailable')
        now = self.clock()
        # Registration computes the locator expiry from authority.clock. Freeze
        # it to the signer's instant without mutating the shared HTTP authority.
        # The shallow copy retains the same persistent state/store and locks.
        authority = copy(self.release_authority)
        authority.clock = lambda: now.timestamp()
        authority.binding_for(snapshot_id, operation='download')
        return signer.download_url(share.public_base, share.secret, snapshot_id, now)

    def _deliver(self, share, channel, card, snapshot_id, request_uuid, *, dispatch=None):
        """One canonical intent, one dispatch attempt; uncertainty is lookup-only."""
        authority, journal = self.release_authority, self.receipt_journal
        try:
            destination = share.channels[channel][1]
            binding = authority.binding_for(snapshot_id, operation='deliver',
                destination=destination, idempotency_key=request_uuid)
            if (binding.operation != 'deliver' or binding.snapshot_id != snapshot_id
                    or binding.destination != destination or binding.idempotency_key != request_uuid):
                raise PermissionError('delivery_intent_mismatch')
        except Exception:
            return dict(action='refused', reason='current_release_authority_unavailable',
                        dispatched=False, receipt=None)
        plan = recovery_plan(binding, receipts=journal, authority=authority)
        from adapters.notify.outbox import WecomOutboxNotifier
        sender = share.channels[channel][0]
        queued = isinstance(sender, WecomOutboxNotifier)

        def reconcile(dispatched=False):
            from adapters.notify.receipts import successful_receipt
            try:
                row = journal.lookup(binding)
                if not row.get('outbox_complete') or not row.get('outbox'):
                    raise ValueError('outbox_dispatch_incomplete')
                acknowledgements = [successful_receipt(item['id'], sender.spool_dir,
                    expected={'to': destination, 'source': sender.source,
                              'envelope_sha256': item['sha256']}) for item in row['outbox']]
                if not all(acknowledgements):
                    return dict(action='reconcile', reason='outbox_pending_or_unknown',
                                dispatched=dispatched, receipt=None)
                receipt_id = acknowledgements[-1]['remote_receipt_id']
                journal.confirm(binding, receipt_id, outbox=row['outbox'], outbox_complete=True)
                return dict(action='report_confirmed', reason=None, dispatched=dispatched,
                            receipt=journal.lookup(binding))
            except Exception:
                return dict(action='reconcile', reason='outbox_receipt_unverified',
                            dispatched=dispatched, receipt=None)

        if plan['action'] != 'ready':
            if queued and (plan['action'] == 'reconcile' or
                    plan['action'] == 'report_confirmed' and not plan['receipt'].get('outbox_complete')):
                # Legacy journals confirmed the queue UUID. Without the bound
                # terminal ACK evidence they remain lookup-only, never success.
                return reconcile()
            return plan
        dispatched = False
        try:
            journal.begin(binding)
            require_current(authority, binding, operation='deliver', snapshot_id=snapshot_id)
            if share.channels[channel][1] != binding.destination:
                raise PermissionError('delivery_destination_changed')
            dispatched = True
            # Only trusted ShareIntake assembly supplies this callback, for the
            # same configured channel/key. It shares this one logical receipt
            # even when the transport needs a companion plus an action card.
            kwargs = {'release': (binding, journal)} if queued else {}
            receipt_id = (dispatch(**kwargs) if dispatch is not None
                          else share._send(channel, card, request_uuid, **kwargs))
            if not isinstance(receipt_id, str) or not receipt_id.strip():
                raise RuntimeError('delivery_outcome_unknown')
            if queued:
                journal.seal_outbox(binding, receipt_id)
                return reconcile(dispatched=True)
            journal.confirm(binding, receipt_id)
        except Exception as exc:
            reason = type(exc).__name__
            try:
                journal.mark_unknown(binding, reason=reason)
            except Exception:
                reason = 'receipt_journal_unavailable'
            return dict(action='reconcile', reason=reason, dispatched=dispatched, receipt=None)
        return dict(action='report_confirmed', reason=None, dispatched=True,
                    receipt=dict(receipt_id=receipt_id, binding=binding.to_dict(), status='confirmed'))

    def create(self, url, channel, share, *, requested_outputs=(),deadline=None):
        from .public_input import validate_link_input
        from adapters.link_intake.contracts import ContractError
        try:validate_link_input(url)
        except ContractError as exc:
            reason='unsupported_query' if exc.args==('unsupported_query',) else 'invalid_url'
            return dict(status='unavailable' if reason=='unsupported_query' else 'failed',reason=reason,
                message='源链接查询参数尚不支持。' if reason=='unsupported_query' else '源链接格式无效。',
                files=[],cards_delivered=False)
        target = share.channels.get(channel)
        if not target or not target[1]:
            return dict(status='needs_authorization', reason='channel_unconfigured',
                        message='本次转链接的固定聊天未配置；尚未调用平台。', files=[], cards_delivered=False)
        binding = HostBinding('share-channel:' + target[1], 'link-request:' + uuid.uuid4().hex, uuid.uuid4().hex)
        deadline=min(time.monotonic()+150,deadline) if deadline is not None else time.monotonic()+150
        authority = _InvocationAuthority(binding, deadline)
        locators = EphemeralLocators(binding, clock=self.clock)
        fetcher=SecureFetcher(self.fetcher.root, resolver=self.fetcher.resolver, fake_ip_range=getattr(self.fetcher, 'fake_ip_range', None), transport=self.fetcher.transport,
            clock=self.clock,max_bytes=self.fetcher.max_bytes,max_redirects=self.fetcher.max_redirects,deadline=deadline)
        fetcher.cancel_event=getattr(self.fetcher,'cancel_event',None)
        fetcher.root_identity=self.fetcher.root_identity
        media_phases=[];binary_sources=()
        if self.media_backend is not None:
            from adapters.link_intake.media_backend import MediaStageFetcher
            fetcher=MediaStageFetcher(fetcher)
        providers = provider_registry(fetcher, locators, clock=self.clock)
        from .content_export import ContentProvider
        content_sources=('wechat','xiaohongshu','x','reddit','instagram','bilibili')
        providers=ProviderRegistry({name:ContentProvider(provider,fetcher,
            ffmpeg=self.media_backend.ffmpeg if self.media_backend else '/usr/bin/ffmpeg',
            ffprobe=self.media_backend.ffprobe if self.media_backend else '/usr/bin/ffprobe')
            if name in content_sources else provider for name,provider in providers.providers.items()})
        if self.douyin_backend_factory is not None:
            from .douyin_host import NativeDouyinProvider
            entries=dict(providers.providers)
            entries['douyin']=NativeDouyinProvider(fetcher,locators,backend_factory=self.douyin_backend_factory,
                ffmpeg=self.media_backend.ffmpeg if self.media_backend else '/usr/bin/ffmpeg',
                ffprobe=self.media_backend.ffprobe if self.media_backend else '/usr/bin/ffprobe')
            providers=ProviderRegistry(entries);content_sources+=('douyin',)
        if self.media_backend is not None:
            from adapters.link_intake.media_backend import EXTRACTORS,MediaProvider
            binary_sources=tuple(name for name in providers.providers if name in EXTRACTORS)
            providers=ProviderRegistry({name:MediaProvider(name,provider,self.media_backend,fetcher,locators,media_phases,
                prefer_source_content=name in ('x','reddit','instagram'))
                if name in binary_sources else provider for name,provider in providers.providers.items()})
        retention = Retention(self.retention_root, authority, existing_records=_SnapshotRecords(share.store))
        from .document_deriver import NativeDocumentDeriver
        narrow=callable(getattr(self.core,'adopt_staged',None))
        original_stages={}
        def resolve_original(material):
            exact,stage=original_stages[material.sha256]
            if material!=exact:raise PermissionError('original_identity_mismatch')
            fetcher.verify(stage)
            return fetcher.root/stage.name
        def resolve_original_endpoint(material):
            # Only this invocation's semantically validated/adopted stage can
            # supply endpoint identity. Same-UID Core consumes that stage;
            # _load_material verifies its adopted blob. The FD path retains
            # worker bytes, so recheck its stage as well.
            exact,stage=original_stages[material.sha256]
            if material!=exact:raise PermissionError('original_identity_mismatch')
            if narrow:fetcher.verify(stage)
            return stage.effective_url
        service = LinkIntakeService(providers, fetcher, self.core, retention, binding, locators, clock=self.clock,
            provider_context={'capture_original':True,**self.social_context},
            binary_validation_sources=binary_sources+content_sources,
            input_validator=validate_link_input,
            deriver=NativeDocumentDeriver(fetcher.root if narrow else self.blob_root,binding,target[1],
                deadline=deadline,article_node=self.article_node,
                reddit_comment_scope=self.social_context.get('reddit_comment_scope','loaded_snapshot'),
                resolve_original=resolve_original if narrow else None,
                resolve_original_endpoint=resolve_original_endpoint))
        receipts, files, sends = [], [], []
        def deliver(card, snapshot_id):
            # Preserve the original transport UUID for the exact snapshot intent.
            plan = self._deliver(share, channel, card, snapshot_id, 'si-dl-' + snapshot_id)
            confirmed = plan['action'] == 'report_confirmed'
            receipts.append(dict(phase='deliver', status='ok' if confirmed else 'unavailable',
                                 snapshot_id=snapshot_id, **plan))
            return plan['receipt']['receipt_id'] if confirmed else None
        derivation_complete=True
        completeness=None
        adopted_ids=set()
        candidate_files={};content_document=None;content_source=None
        try:
            if not any(p.can_handle(url) for p in providers.providers.values()):
                return dict(status='unavailable', reason='unsupported_platform', message=MESSAGES['unsupported_platform'],
                            files=[], cards_delivered=False)
            resolved = service.resolve(url)
            receipts.append(resolved.to_dict())
            if resolved.status != 'ok':
                for p in providers.providers.values():
                    if p.can_handle(url) and isinstance(getattr(p,'phases',None),list):
                        receipts.extend({k:phase[k] for k in ('backend','phase','status','reason') if k in phase} for phase in p.phases)
                return dict(status=resolved.status, reason=resolved.reason,
                            message=('本次请求已取消，未继续处理。' if resolved.reason=='request_cancelled'
                                     else MESSAGES.get(resolved.reason, MESSAGES['resolution_failed'])),
                            phases=receipts, files=[], cards_delivered=False)
            resolution = resolved.result
            provider=providers.providers[resolution.source]
            if (resolution.source in ('gemini','claude','claude_artifact',*content_sources) and not requested_outputs
                    and (resolution.source!='bilibili' or any(c.candidate_id=='original_page' for c in resolution.candidates))
                    and (resolution.source not in binary_sources or resolution!=getattr(provider,'resolution',None))):
                requested_outputs=('document',)
            describe=getattr(type(provider),'describe_candidates',None)
            hints=describe(provider,resolution) if callable(describe) else None
            plan=plan_candidates(resolution,locators,binding,hints=hints)
            cancel_event=getattr(self.fetcher,'cancel_event',None)
            def cancelled_result():
                if not (receipts[-1].get('status')=='unavailable' and receipts[-1].get('reason')=='request_cancelled'):
                    receipts.append(dict(phase='fetch',status='unavailable',reason='request_cancelled'))
                return dict(status='unavailable',reason='request_cancelled',source=resolution.source,
                    message='本次请求已取消，未继续处理。',phases=receipts,files=files,
                    cards_delivered=bool(sends) and all(sends))
            total_bytes=0
            for candidate in plan['selected']:
                if cancel_event is not None and cancel_event.is_set():
                    return cancelled_result()
                if time.monotonic()>=deadline:
                    receipts.append(dict(phase='fetch',status='unavailable',reason='request_deadline'))
                    break
                remaining=MAX_TOTAL_BYTES-total_bytes
                if remaining<=0:
                    plan['missing_reasons'].append('total_bytes_limit');break
                per_file_limit=fetcher.max_bytes
                fetcher.max_bytes=min(per_file_limit,remaining)
                try:acquired = service.fetch(resolution, [candidate.candidate_id])[0]
                finally:fetcher.max_bytes=per_file_limit
                if (acquired.reason=='request_cancelled'
                        or cancel_event is not None and cancel_event.is_set()):
                    # Stop before another candidate, adoption, derivation or send.
                    # A cancelled transport interruption is not fetch_failed evidence.
                    if acquired.reason!='fetch_failed':receipts.append(acquired.to_dict())
                    return cancelled_result()
                receipts.append(acquired.to_dict())
                if acquired.status != 'ok':
                    continue
                stage=service._staged[acquired.result]['stage']
                total_bytes+=stage.bytes
                describe_original=getattr(type(provider),'describe_original',None)
                description=None
                if callable(describe_original):
                    retention.authorize(binding,resolution.to_dict(),'fetch')
                    proposed=describe_original(provider,resolution,candidate,stage)
                    if proposed is not None:
                        expected_hash=stage.sha256
                        if resolution.source in binary_sources and proposed.get('source_snapshot_sha256') is None:
                            expected_hash=None
                        description=validate_completeness(proposed,expected_hash)
                    fetcher.verify(stage)
                adopted = service.adopt(acquired.result)
                receipts.append(adopted.to_dict())
                if adopted.status != 'ok':
                    continue
                adopted_ids.add(candidate.candidate_id)
                if description is not None and not (resolution.source in content_sources and candidate.kind in ('image','video','audio')):
                    completeness=description
                original = retention.get(adopted.result, binding, 'export')
                stage=service._staged[acquired.result]['stage']
                original_stages[original.sha256]=(original,stage)
                if narrow:
                    source=resolve_original(original)
                else:source = self.blob_root / original.blob_ref
                # Core names originals by SHA256; no model paths or symlinks.
                if not re.fullmatch('[0-9a-f]{64}', original.blob_ref):
                    raise ValueError('invalid_core_blob')
                name = candidate.original_name or candidate.candidate_id + {
                    'text/html': '.html', 'application/json': '.json', 'video/mp4': '.mp4',
                    'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp',
                    'audio/mp4': '.m4a', 'audio/mpeg': '.mp3', 'text/plain': '.txt',
                    'text/vtt': '.vtt'}.get(candidate.mime, '.bin')
                name = re.sub(r'[\x00-\x1f/\\]', '_', name)[:180]
                original_meta=dict(source_type=resolution.source, title=resolution.title or resolution.source,
                    display_filename=name, content_type=original.mime, material_ref=original.to_dict(),
                    host_binding=vars(binding), channel=channel)
                if resolution.source=='claude_artifact':original_meta.update(representation='original_source',rendered=False)
                meta = share.store.create_file(source, original_meta, self.clock(), expected_sha256=original.sha256)
                retention.get(adopted.result, binding, 'export')
                link, exp = self._download_url(share, meta['snapshot_id'])
                card = cards._card('📎 文件已取得', 'blue', '**%s**\n%s\n\n[下载文件](%s)\n\n下载链接1小时后失效。' % (
                    cards._md(name), cards._size(meta['size_bytes']), link))
                if resolution.source=='claude_artifact':
                    card=cards._card('📎 原始来源文件（未渲染）','blue',
                        '**%s**\n公开 Artifact 的原始来源 HTML；未渲染，外部资源未核实。\n\n[下载原始来源](%s)'%(cards._md(name),link))
                retention.get(adopted.result, binding, 'export')
                message_id = deliver(card, meta['snapshot_id'])
                sends.append(bool(message_id))
                files.append(dict(snapshot_id=meta['snapshot_id'], filename=name, mime=original.mime,
                    size_bytes=meta['size_bytes'], download_url=link,
                    download_expires_at=datetime.fromtimestamp(exp, timezone.utc).isoformat(),
                    material_ref=original.to_dict(), delivery_message_id=message_id))
                files[-1]['sha256']=original.sha256
                if resolution.source=='claude_artifact':
                    files[-1].update(representation='original_source',rendered=False)
                files[-1]['asset_role']=plan['roles'][candidate.candidate_id]
                candidate_files[candidate.candidate_id]=files[-1]
                if resolution.source in binary_sources and resolution==provider.resolution:
                    artifact=next(a for a in provider.captured_manifest['artifacts'] if a.get('candidate_id')==candidate.candidate_id)
                    if candidate.kind in ('video','audio','image'):
                        files[-1].update(derived=True,representation='selected_media',
                            format_semantics='selected_download_format_may_be_merged')
                    elif artifact.get('content_kind')=='native_subtitle':
                        try:
                            subtitles=self._export_subtitles(share.store,files[-1],resolution.source,deadline=deadline)
                            for subtitle in subtitles:
                                retention.get(adopted.result,binding,'export')
                                filename=Path(name).stem+'.'+subtitle['format']
                                dm=share.store.create(subtitle['text'].encode('utf-8'),dict(source_type=resolution.source,
                                    title=resolution.title or resolution.source,display_filename=filename,content_type=subtitle['mime'],
                                    representation='derived_subtitle',derived=True,derived_from=original.to_dict(),channel=channel),self.clock())
                                dl,de=self._download_url(share,dm['snapshot_id'])
                                retention.get(adopted.result,binding,'export')
                                sent=deliver(cards._card('📄 字幕转换文件','blue',
                                    '**%s**\n由原字幕转换；状态：%s。\n\n[下载文件](%s)'%(cards._md(filename),subtitle['status'],dl)),dm['snapshot_id'])
                                sends.append(bool(sent))
                                files.append(dict(snapshot_id=dm['snapshot_id'],filename=filename,mime=subtitle['mime'],
                                    size_bytes=dm['size_bytes'],sha256=dm['content_sha256'],download_url=dl,
                                    download_expires_at=datetime.fromtimestamp(de,timezone.utc).isoformat(),representation='derived_subtitle',
                                    derived=True,derived_from=original.to_dict(),delivery_message_id=sent))
                        except (ValueError,OSError):
                            derivation_complete=False
                            receipts.append(dict(phase='derive',status='partial',reason='subtitle_derivation_failed'))
                if requested_outputs and not (resolution.source in content_sources and candidate.kind in ('image','video','audio')) and not (
                        resolution.source in binary_sources and resolution==provider.resolution and candidate.mime=='application/json'):
                    derived=service.derive(adopted.result,requested_outputs)
                    # Parser text is saved as a file; never emit the whole text
                    # in the MCP receipt/context or label it as original bytes.
                    receipt=derived.to_dict()
                    data=(receipt.get('result') or {}).get('data') or {}
                    text=data.get('text')
                    if isinstance(receipt.get('result'),dict):
                        result=dict(receipt['result']);result['data']=derivation_receipt_data(data);receipt['result']=result
                    receipts.append(receipt)
                    if derived.status not in ('ok','partial') or not isinstance(text,str) or not text.strip():
                        derivation_complete=False
                        continue
                    retention.get(adopted.result,binding,'export')
                    markdown=data.get('format')=='markdown'
                    derived_name=Path(name).stem+('.md' if markdown else '-document.txt')
                    dm=share.store.create(text.encode('utf-8'),dict(source_type=resolution.source,
                        title=resolution.title or resolution.source,display_filename=derived_name,
                        content_type='text/markdown' if markdown else 'text/plain',representation='derived_document',
                        derived_from=original.to_dict(),channel=channel),self.clock())
                    dl,de=self._download_url(share,dm['snapshot_id'])
                    dc=cards._card('📄 文本转换文件','blue','**%s**\n由原文件提取文本；状态：%s。\n\n[下载文件](%s)' % (
                        cards._md(derived_name),derived.status,dl))
                    retention.get(adopted.result,binding,'export')
                    did=deliver(dc,dm['snapshot_id']);sends.append(bool(did))
                    files.append(dict(snapshot_id=dm['snapshot_id'],filename=derived_name,mime=dm['content_type'],
                        size_bytes=dm['size_bytes'],download_url=dl,
                        sha256=dm['content_sha256'],
                        download_expires_at=datetime.fromtimestamp(de,timezone.utc).isoformat(),
                        representation='derived_document',derived_from=original.to_dict(),delivery_message_id=did))
                    content_text_complete=(resolution.source in content_sources and data.get('completeness',{}).get('text',{}).get('status')=='complete')
                    if derived.status!='ok' and not content_text_complete:derivation_complete=False
                    if markdown and isinstance(data.get('canonical'),dict):
                        previous_missing=completeness['missing_reasons'] if completeness else []
                        completeness=validate_completeness(data['completeness'],original.sha256)
                        completeness['missing_reasons']=list(dict.fromkeys(completeness['missing_reasons']+previous_missing))
                        if resolution.source in content_sources:
                            content_document=service.deriver.content_documents.get(original.sha256)
                            content_source=candidate_files[candidate.candidate_id]
                        cm=share.store.create(json.dumps(data['canonical'],ensure_ascii=False,indent=2).encode(),
                            dict(source_type=resolution.source,title=resolution.title or resolution.source,
                                display_filename=Path(name).stem+'-canonical.json',content_type='application/json',
                                representation='derived_canonical',derived_from=original.to_dict(),channel=channel),self.clock())
                        retention.get(adopted.result,binding,'export')
                        cl,ce=self._download_url(share,cm['snapshot_id'])
                        cid=deliver(cards._card('📄 对话结构文件','blue',
                            '**%s**\n\n[下载文件](%s)'%(cards._md(cm['display_filename']),cl)),cm['snapshot_id'])
                        sends.append(bool(cid))
                        files.append(dict(snapshot_id=cm['snapshot_id'],filename=cm['display_filename'],mime='application/json',
                            size_bytes=cm['size_bytes'],sha256=cm['content_sha256'],download_url=cl,
                            download_expires_at=datetime.fromtimestamp(ce,timezone.utc).isoformat(),
                            representation='derived_canonical',derived_from=original.to_dict(),delivery_message_id=cid))
            if content_document is not None:
                module,parsed=content_document
                try:
                    html,bundle,completeness=self._assemble_offline(module,parsed,completeness,provider,
                        candidate_files,plan['positions'],share.store,content_source)
                    exports=[('offline.zip',bundle,'application/zip','derived_bundle')]
                    # Resource-bearing HTML is an index inside the ZIP. Sending
                    # it alone would leave relative image/video paths broken.
                    if completeness['offline_resource_count']==0:
                        exports.insert(0,('offline.html',html,'text/html','derived_offline'))
                    for suffix,raw,mime,representation in exports:
                        retention.authorize(binding,resolution.to_dict(),'fetch')
                        filename=resolution.source+'-'+resolution.source_id+'-'+suffix
                        meta=share.store.create(raw,dict(source_type=resolution.source,title=resolution.title or resolution.source,
                            display_filename=filename,content_type=mime,representation=representation,derived=True,
                            derived_from=content_source['material_ref'],channel=channel),self.clock())
                        link,exp=self._download_url(share,meta['snapshot_id'])
                        retention.authorize(binding,resolution.to_dict(),'fetch')
                        sent=deliver(cards._card('📄 离线内容文件','blue',
                            '**%s**\n\n[下载文件](%s)'%(cards._md(filename),link)),meta['snapshot_id'])
                        sends.append(bool(sent))
                        files.append(dict(snapshot_id=meta['snapshot_id'],filename=filename,mime=mime,
                            size_bytes=meta['size_bytes'],sha256=meta['content_sha256'],download_url=link,
                            download_expires_at=datetime.fromtimestamp(exp,timezone.utc).isoformat(),
                            representation=representation,derived=True,delivery_message_id=sent))
                except (ValueError,OSError):
                    derivation_complete=False
                    completeness['missing_reasons'].append('offline_bundle_failed')
                    receipts.append(dict(phase='derive',status='partial',reason='offline_bundle_failed'))
            if resolution.source=='douyin' and isinstance(getattr(provider,'phases',None),list):receipts.extend(provider.phases)
            if resolution.source in binary_sources and provider.captured_manifest is not None:
                from adapters.link_intake.media_validate import completeness as media_completeness
                manifest=dict(provider.captured_manifest)
                manifest['source_snapshot_sha256']=None
                manifest['artifacts']=[a for a in manifest['artifacts'] if a.get('candidate_id') in adopted_ids]
                completeness=validate_completeness(media_completeness(manifest),None)
                if provider.auxiliary is not None or resolution.source in ('youtube','bilibili'):
                    completeness['required']=list(dict.fromkeys(['text',*completeness['required']]))
                    completeness['requested_scope']='selected_public_video'
                    if provider.auxiliary is None:completeness['missing_reasons'].append('subtitle_capture_unavailable')
                if resolution.source in ('x','reddit','instagram'):
                    completeness['required']=list(dict.fromkeys(['text',*completeness['required']]))
                    completeness['text']=dict(status='unknown',expected=None,observed=None)
                    completeness['missing_reasons'].append('social_source_content_unavailable')
                if provider.backend_status!='ok' or any(p.get('status') in ('failed','partial') for p in media_phases):
                    completeness['missing_reasons'].append('media_backend_incomplete')
                    if completeness['media']['status']=='complete':completeness['media']['status']='partial'
                # Only finite artifact fields are released; backend locators/headers
                # never enter the downloadable generated manifest.
                public_manifest=dict(schema='host-derived-media-manifest-v1',derived=True,
                    source=resolution.source,source_snapshot_sha256=None,
                    expected=manifest.get('expected'),completeness=completeness,
                    artifacts=[{k:a[k] for k in ('candidate_id','filename','axis','role','kind','mime','bytes',
                        'sha256','decode_status','duration','expected_duration','streams','width','height',
                        'audio_expected','audio_observed','content_kind','language','origin','source','source_id','cue_count') if k in a}
                        for a in manifest['artifacts']])
                if provider.auxiliary is not None:public_manifest['auxiliary']=provider.auxiliary
                for filename,value,representation in (
                        ('metadata.json',provider.generated_metadata,'derived_metadata'),
                        ('manifest.json',public_manifest,'derived_manifest')):
                    retention.authorize(binding,resolution.to_dict(),'fetch')
                    raw=json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False).encode()
                    meta=share.store.create(raw,dict(source_type=resolution.source,title=resolution.title or resolution.source,
                        display_filename=filename,content_type='application/json',derived=True,
                        representation=representation,channel=channel),self.clock())
                    link,exp=self._download_url(share,meta['snapshot_id'])
                    retention.authorize(binding,resolution.to_dict(),'fetch')
                    sent=deliver(cards._card('📄 派生记录文件','blue',
                        '**%s**\n\n[下载文件](%s)'%(filename,link)),meta['snapshot_id'])
                    sends.append(bool(sent))
                    files.append(dict(snapshot_id=meta['snapshot_id'],filename=filename,mime='application/json',
                        size_bytes=meta['size_bytes'],sha256=meta['content_sha256'],download_url=link,
                        download_expires_at=datetime.fromtimestamp(exp,timezone.utc).isoformat(),
                        representation=representation,derived=True,delivery_message_id=sent))
                    if representation=='derived_manifest':completeness['manifest_sha256']=meta['content_sha256']
                receipts.extend({k:p[k] for k in ('backend','phase','status','reason') if k in p} for p in media_phases)
            elif resolution.source in binary_sources:
                if content_document is None:completeness=provider.describe_fallback(resolution,adopted_ids)
            if resolution.source in ('x','reddit','instagram') and content_document is None:
                if completeness is None:completeness=unknown_completeness(resolution,files,plan)
                completeness['required']=list(dict.fromkeys(['text',*completeness['required']]))
                completeness['text']=dict(status='unknown',expected=None,observed=None)
                completeness['missing_reasons'].append('social_source_content_unavailable');derivation_complete=False
            originals=[f for f in files if f.get('material_ref')]
            acquired_all=len(adopted_ids)==len(plan['selected']) and bool(adopted_ids)
            if completeness is None:completeness=unknown_completeness(resolution,files,plan)
            completeness['missing_reasons']=list(dict.fromkeys(completeness['missing_reasons']+plan['missing_reasons']))
            completeness['asset_positions']=plan['positions']
            completeness['omitted_candidates']=plan['omitted']
            completeness['candidate_budget']=dict(expected=plan['expected_counts'],selected=plan['logical_counts'])
            complete=acquired_all and derivation_complete and not plan['omitted'] and not plan['missing_reasons'] and required_complete(completeness)
            # A watch-page original is a real HTML file, never a video download.
            message = '已取得%s个内容文件。' % len(originals) if files else '未取得文件，请查看各阶段失败回执。'
            if len(files)>len(originals):message+=' 另生成%s个派生文本文件。' % (len(files)-len(originals))
            if resolution.source=='claude_artifact':message+=' 公开 Artifact 仅保存原始来源与惰性源码；未渲染，外部资源未核实。'
            reason=next((r.get('reason') for r in receipts if r.get('status')!='ok' and r.get('reason')),None)
            if not files and reason in MESSAGES:message=MESSAGES[reason]
            if requested_outputs and not derivation_complete:message+=' 所请求的转换未全部完成，请查看转换回执。'
            delivered=bool(sends) and all(sends)
            if delivered:message+=' 下载卡片已发送到当前聊天。'
            out=dict(status='ok' if complete else 'partial' if files else 'failed', source=resolution.source,
                        message=message, reason=reason, representation='originals_and_derivations' if requested_outputs else 'originals', phases=receipts, files=files,
                        cards_delivered=delivered)
            if completeness is not None:
                completeness['artifacts']=[{k:f[k] for k in ('filename','mime','sha256','size_bytes','representation') if k in f} for f in files]
                out['completeness']=completeness
            return out
        except Exception:
            return dict(status='partial' if files else 'failed', reason='file_export_failed',
                        message='文件导出失败；已取得的原件保留，未确认的投递不会标成成功。',
                        phases=receipts, files=files, cards_delivered=False)
        finally:
            if narrow:
                for entry in tuple(service._staged.values()):
                    if entry['state']=='adopted':
                        try:fetcher.discard(entry['stage'])
                        except Exception:pass  # never delete a changed/unknown path
            for token in tuple(service._staged):
                service.discard_unadopted(token)
            fetcher.discard_captures()
            if self.media_backend is not None:
                fetcher.cleanup_local(entry['stage'] for entry in service._staged.values())
            authority.active = False
            service.gc()


def build_link_host(env, store):
    required = ('SHARE_INTAKE_ADOPTER_SOCKET', 'ASSISTHUB_BLOB_DIR')
    if not all(env.get(key) for key in required):
        return None
    from .original_adopter import AdoptionClient
    stage=Path(env.get('SHARE_INTAKE_STAGING_DIR') or str(store.root.parent/'staging'))
    stage.mkdir(mode=0o700,parents=True,exist_ok=True)
    from adapters.link_intake.media_backend import MediaBackend
    douyin_mode=env.get('SHARE_INTAKE_DOUYIN_BACKEND','off')
    if douyin_mode not in ('','off','public_guest'):raise ValueError('douyin_backend_invalid')
    from adapters.link_intake.douyin_backend import DouyinBackend
    from .article_runtime import configured_node,probe_node
    article_node=configured_node(env.get('SHARE_INTAKE_ARTICLE_NODE'))
    if article_node is not None:probe_node(article_node)
    return LinkHost(SecureFetcher(stage, fake_ip_range=env.get('SHARE_INTAKE_FAKE_IP_RANGE') or None),
                    AdoptionClient(env['SHARE_INTAKE_ADOPTER_SOCKET'],stage), env['ASSISTHUB_BLOB_DIR'],
                    store.root.parent / 'link-retained',media_backend=MediaBackend.from_env(env,stage),
                    douyin_backend_factory=DouyinBackend if douyin_mode=='public_guest' else None,article_node=article_node,
                    social_context={'x_content_source':env.get('SHARE_INTAKE_X_CONTENT_SOURCE','fxembed')})
