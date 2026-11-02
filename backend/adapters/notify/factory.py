"""Single backend selection point. WeCom never evaluates Lark credentials."""
import os
from .outbox import Notifier, WecomOutboxNotifier


def backend_name(environ=None):
    env = os.environ if environ is None else environ
    name = env.get('ASSISTHUB_NOTIFY_BACKEND', 'lark').strip().lower()
    if name not in ('wecom', 'lark'):
        raise ValueError(f'unknown_notify_backend: {name!r}; allowed values: wecom|lark')
    return name


def is_wecom(notifier):
    return isinstance(notifier, WecomOutboxNotifier)


def get_notifier(*, source='assisthub', environ=None, client=None, chat_id=None, file_sender=None) -> Notifier:
    """Build either backend behind the shared Notifier protocol.

    Both implementations accept ``after`` and ``sensitive``. Lark sends in
    synchronous call order and retains no local message body; WeCom carries
    those options in its durable outbox contract.
    """
    env = os.environ if environ is None else environ
    if backend_name(env) == 'wecom':
        return WecomOutboxNotifier(env.get('ASSISTHUB_WECOM_OUTBOX'), source=source)
    from .lark import LarkNotifier, LarkClient
    if client is None and file_sender is None:
        app, secret = env.get('FEISHU_APP_ID'), env.get('FEISHU_APP_SECRET')
        if not app or not secret: raise ValueError('lark_credentials_required')
        client = LarkClient(app, secret, env.get('FEISHU_DOMAIN') or 'lark')
    return LarkNotifier(client, chat_id=chat_id or env.get('ASSISTHUB_NOTIFY_LARK_OWNER_CHAT_ID'), file_sender=file_sender)


def as_notifier(value, *, chat_id=None):
    """Compatibility for existing injected Lark transports, never ambient routing."""
    from .lark import LarkNotifier
    if isinstance(value, (LarkNotifier, WecomOutboxNotifier)): return value
    return LarkNotifier(value, chat_id=chat_id)


def get_documents(*, chat, state_dir, environ=None, credential_file=None, transport=None,
                  cancelled=lambda: False, media_paths=(), source='p34_host'):
    from adapters.p34_host.documents import LarkDocuments, OutboxDocuments
    if backend_name(environ) == 'wecom':
        return OutboxDocuments(chat=chat, state_dir=state_dir,
            notifier=get_notifier(source=source, environ=environ), cancelled=cancelled, media_paths=media_paths)
    return LarkDocuments(chat=chat, credential_file=credential_file, state_dir=state_dir,
                         transport=transport, cancelled=cancelled)
