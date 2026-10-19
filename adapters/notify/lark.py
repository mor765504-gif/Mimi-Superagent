"""Rollback notifier over the existing Lark client and file transport.

The optional file_sender consumes an already-uploaded file reference. Existing
file journals retain their upload/readback and uncertain-send rules.
"""
import json
import uuid
from adapters.lark_status.lark import LarkClient, LarkUnknown


class LarkNotifier:
    backend = 'lark'

    def __init__(self, client=None, *, chat_id=None, file_sender=None):
        self.client, self.chat_id, self.file_sender = client, chat_id, file_sender
        self.file_receipt = None

    def __getattr__(self, name):
        # Restored status-state guards inspect the actual credential binding.
        return getattr(self.client, name)

    def _target(self, to):
        if to == 'owner':
            if not self.chat_id: raise ValueError('lark_owner_chat_required')
            return self.chat_id
        if not isinstance(to, str) or not to.startswith('chat:') or not to[5:]:
            raise ValueError('notification_target_required')
        return to[5:]

    def send_markdown(self, content, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        # Lark delivery is synchronous in call order. These parameters are
        # accepted for backend interchangeability; neither creates local state.
        payload = {'receive_id': self._target(to), 'msg_type': 'text',
                   'content': json.dumps({'text': content}, ensure_ascii=False)}
        if dedupe_key is not None: payload['uuid'] = dedupe_key
        result = self.client._call('POST', '/open-apis/im/v1/messages?receive_id_type=chat_id', payload)
        return result['data']['message_id']

    def send_card(self, template_card, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        return self.client.send_card(self._target(to), template_card, dedupe_key or str(uuid.uuid4()))

    def update_card(self, message_id, card):
        return self.client.update_card(message_id, card)

    def send_file(self, path, filename=None, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        if self.file_sender is None: raise ValueError('lark_file_transport_required')
        self.file_receipt = self.file_sender(path, self._target(to), dedupe_key)
        mid = self.file_receipt.get('message_id')
        if not isinstance(mid,str) or not mid.strip():raise LarkUnknown('file delivery has no message id')
        return mid

    def send_image(self, path, filename=None, *, to='owner', dedupe_key=None, after=None, sensitive=False):
        raise ValueError('lark_image_transport_unconfigured')
