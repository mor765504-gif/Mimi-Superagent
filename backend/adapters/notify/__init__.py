"""Credential-free notification producers for the WeCom gateway outbox."""
from .outbox import Notifier, WecomOutboxNotifier

__all__ = ['Notifier', 'WecomOutboxNotifier']
