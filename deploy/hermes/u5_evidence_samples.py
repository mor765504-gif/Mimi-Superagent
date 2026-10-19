"""飞书历史验收脚本。

C0-only synthetic U5 sender. Importing/rendering never sends anything.

Run from the repository root with PYTHONPATH=core:.; supply the chat only via
stdin. Dry-run needs no credentials, creates no state and performs no API I/O.
Live runs use FEISHU_APP_ID/FEISHU_APP_SECRET and FEISHU_DOMAIN=lark. A private
.u5-evidence-state directory under the working directory retains send claims.
Keep that directory across runs: an uncertain send is recovered by GET, never
by another POST. This is message delivery evidence, not desktop acceptance.
"""
import argparse
import asyncio
from dataclasses import asdict
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote

# The deployed card modules use sibling absolute imports. Support both the
# direct script CLI and the required repository-root unittest/module import.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from adapters.capability_contracts import CapabilityResult, EvidenceItem, EvidencePack, MaterialRef
from adapters.moodle_gateway.ports import MoodleLarkFiles
from adapters.p34_host.documents import LarkHTTP
from adapters.p34_host.private import directory, load_json
from feishu_evidence_views import build_evidence_view, evidence_table_csv
from feishu_result_cards import card_metrics, render_result, validate_result
from feishu_ui_delivery import NAMESPACE, TrustedTurn, UiStore, deliver_once, digest


SAMPLE_NAMES = ('evidence_ok', 'evidence_unknown', 'evidence_partial',
                'evidence_large', 'original_file')
CARD_MAX_BYTES = 30_000
_GROUP = '秘秘 UI 验收'
_AS_OF = '2026-10-04T00:00:00Z'


def build_sample(name: str) -> tuple[CapabilityResult, EvidencePack]:
    """Only synthetic source text; use capability/v1, including coverage gaps."""
    if name not in SAMPLE_NAMES[:-1]:
        raise ValueError('invalid_evidence_sample')
    large = name == 'evidence_large'
    count = 100 if large else 2
    status, coverage, gaps = 'ok', 'complete', ()
    if name == 'evidence_unknown':
        status, coverage = 'unknown', 'unknown'
        gaps = ({'code': 'not_checked', 'detail': 'not_checked：合成来源尚未核查，覆盖不完整'},)
    elif name == 'evidence_partial':
        status, coverage = 'partial', 'partial'
        gaps = ({'code': 'external_handoff', 'detail': 'external_handoff：合成外部资料待取得'},)
    items = []
    for row in range(1, count + 1):
        source = 'synthetic-source-' + str(1 + (row - 1) % 2)
        text = ('合成表格行 ' if large else '合成原文段落 ') + str(row)
        locator = ({'kind': 'table_cell', 'table': 1, 'row': row, 'column': 1} if large
                   else {'kind': 'paragraph', 'paragraph': row})
        material = MaterialRef(source_ref={'source_id': source}, revision='synthetic-r1',
            sha256=hashlib.sha256(text.encode()).hexdigest(), mime='text/plain',
            original_name='synthetic-source.txt', blob_ref='private:u5-synthetic-' + str(row),
            fetched_at=_AS_OF, locators=(locator,), kind='original')
        items.append(EvidenceItem(evidence_id='synthetic-evidence-' + str(row),
            material_ref=material, locator=locator, excerpt=text, evidence_kind='original',
            language='zh', scope='仅限合成样例', published_at=None, effective_at=None,
            retrieved_at=_AS_OF, derivation_refs=()))
    pack = EvidencePack(task_ref='synthetic-u5-' + name, items=tuple(items),
        conflicts=(), missing_items=gaps, coverage={'status': coverage, 'scope': '仅限合成样例'},
        as_of=_AS_OF)
    result = CapabilityResult(status=status, data={'coverage': dict(pack.coverage)},
        evidence_refs=tuple(item.evidence_id for item in items), gaps=(), usage_refs=(), job_ref=None)
    return result, pack


def validate_card(card: dict) -> None:
    """Conservative byte budget plus the deployed renderer's component limits."""
    if not isinstance(card, dict) or card.get('schema') != '2.0':
        raise ValueError('invalid_card')
    text = json.dumps(card, ensure_ascii=False, allow_nan=False)
    if len(text.encode('utf-8')) > CARD_MAX_BYTES:
        raise ValueError('card_size_limit')
    if any(0x1F000 <= ord(c) <= 0x1FAFF or 0x2300 <= ord(c) <= 0x27FF or
           ord(c) in (0xA9, 0xAE, 0x200D, 0x20E3, 0xFE0F) for c in text):
        raise ValueError('card_emoji_rejected')
    metrics = card_metrics(card)
    if metrics['components'] > 200 or metrics['container_depth'] > 5:
        raise ValueError('card_component_limit')


def render_sample(name: str, *, table_status='unknown') -> dict:
    result, pack = build_sample(name)
    options={}
    if name=='evidence_large':
        artifact=evidence_table_csv(result=result.to_dict(),pack=pack.to_dict())
        options['file_delivery']=dict(name=artifact['name'],row_count=artifact['row_count'],status=table_status)
    semantic = build_evidence_view('evidence', result=result.to_dict(), pack=pack.to_dict(),**options)
    card = render_result(validate_result(semantic))
    validate_card(card)
    return card


def synthetic_pdf() -> bytes:
    """A real one-page PDF with standard Helvetica, xref and byte lengths."""
    stream = (b'BT /F1 16 Tf 72 740 Td (Synthetic U5 original file) Tj '
              b'0 -28 Td /F1 11 Tf (Synthetic text only. No course or private content.) Tj ET\n')
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        ('<< /Length %d >>\nstream\n' % len(stream)).encode() + stream + b'endstream']
    pdf = b'%PDF-1.4\n'
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += ('%d 0 obj\n' % index).encode() + obj + b'\nendobj\n'
    xref = len(pdf)
    pdf += ('xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)).encode()
    pdf += b''.join(('%010d 00000 n \n' % offset).encode() for offset in offsets)
    pdf += ('trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n' %
            (len(objects) + 1, xref)).encode() + b'%%EOF\n'
    return pdf


class LarkTransport:
    """Reuse the existing file/auth/message HTTP path; add only chat-info GET.

    The shared LarkHTTP intentionally rejects chat routes. This small addition
    uses the same fixed TLS origin, no redirects, no retries and bounded reads.
    No SDK or logging client is needed, so lark_oapi is optional.
    """
    def __init__(self):
        self.messages = LarkHTTP()

    def request(self, method, path, *, token=None, json_body=None, file=None):
        if method == 'GET' and re.fullmatch(r'/im/v1/chats/[A-Za-z0-9_-]+', path):
            conn = http.client.HTTPSConnection('open.larksuite.com', timeout=30)
            try:
                conn.request('GET', '/open-apis' + path, headers={
                    'Authorization': 'Bearer ' + token, 'Accept-Encoding': 'identity',
                    'Connection': 'close'})
                response = conn.getresponse()
                if response.status != 200 or response.getheader('Content-Encoding', 'identity') != 'identity':
                    raise ValueError('chat_info_unavailable')
                content = response.read(1_000_001)
                if len(content) > 1_000_000:
                    raise ValueError('chat_info_limit')
                value = json.loads(content)
                if not isinstance(value, dict):
                    raise ValueError('chat_info_invalid')
                return value
            finally:
                conn.close()
        return self.messages.request(method, path, token=token, json_body=json_body, file=file)


def read_chat_id(stdin) -> str:
    line = stdin.readline(514)
    chat = line.removesuffix('\n').removesuffix('\r')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,512}', chat):
        raise ValueError('one_chat_id_line_required')
    return chat


class SampleSender:
    """Host-bound sender with existing durable UI and Moodle file journals."""
    def __init__(self, *, chat: str, environ, transport, state_dir):
        if environ.get('FEISHU_DOMAIN') != 'lark':
            raise ValueError('lark_domain_required')
        values = [environ.get(name) for name in ('FEISHU_APP_ID', 'FEISHU_APP_SECRET')]
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError('lark_credentials_required')
        self.chat, self.app_id, self.secret = chat, *values
        self.environ = {name: environ[name] for name in
                        ('FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_DOMAIN')}
        self.transport = transport
        self.state_dir = Path(state_dir)
        self.checked = False

    def _request(self, method, path, **kwargs):
        auth = self.request('POST', '/auth/v3/tenant_access_token/internal',
            json_body={'app_id': self.app_id, 'app_secret': self.secret})
        token = auth.get('tenant_access_token')
        if auth.get('code') != 0 or not isinstance(token, str) or not token:
            raise ValueError('lark_auth_unconfirmed')
        value = self.request(method, path, token=token, **kwargs)
        if value.get('code') != 0 or not isinstance(value.get('data'), dict):
            raise ValueError('lark_operation_unconfirmed')
        return value['data']

    def request(self, method, path, **kwargs):
        """Transport port for MoodleLarkFiles; deleted messages cannot confirm."""
        value = self.transport.request(method, path, **kwargs)
        if (method == 'GET' and re.fullmatch(r'/im/v1/messages/[^/]+', path) and
                isinstance(value, dict) and isinstance(value.get('data'), dict)):
            items = value['data'].get('items')
            if isinstance(items, list):
                value = dict(value, data=dict(value['data'], items=[item for item in items
                    if isinstance(item, dict) and not item.get('deleted', False)]))
        return value

    def check_group(self) -> None:
        self.checked = False
        group = self._request('GET', '/im/v1/chats/' + quote(self.chat, safe=''))
        def one(value):
            return (type(value) is int and value == 1) or (type(value) is str and value == '1')
        if (group.get('name') != _GROUP or group.get('chat_mode') != 'group' or
                not one(group.get('user_count')) or not one(group.get('bot_count'))):
            raise ValueError('acceptance_group_mismatch')
        self.checked = True

    def _ready(self):
        if not self.checked:
            raise ValueError('group_check_required')
        directory(self.state_dir)

    def _card_readback(self, receipt) -> dict:
        mid = receipt.get('message_id')
        unknown = {'status': 'unknown', 'message_id': mid}
        if not isinstance(mid, str) or not mid:
            return unknown
        try:
            data = self._request('GET', '/im/v1/messages/' + quote(mid, safe=''))
            for item in data.get('items', []):
                # GET is a lossy card projection, not the original Card JSON.
                # Confirm message identity/recipient/type and present body only.
                content = item.get('body', {}).get('content')
                if (item.get('message_id') == mid and item.get('chat_id') == self.chat and
                        item.get('msg_type') == 'interactive' and not item.get('deleted', False) and
                        isinstance(content, str) and content.strip()):
                    return {'status': 'delivered', 'message_id': mid}
        except Exception:
            pass
        return unknown

    def send_card(self, name: str, card: dict) -> dict:
        self._ready()
        validate_card(card)
        store = UiStore(self.state_dir / 'cards.json')
        turn = TrustedTurn(self.app_id, 'default', self.chat, 'synthetic-u5-user',
                           'synthetic-u5-samples', name, 'synthetic-u5-root')
        payload = json.dumps(card, ensure_ascii=False)
        prior = store.peek_delivery(turn)
        if prior and prior['payload_digest'] != digest(['interactive', payload]):
            raise ValueError('turn_delivery_payload_conflict')
        if prior.get('status') == 'delivered':
            receipt = self._card_readback(prior)
            store.delivery_state(turn, prior['payload_digest'], receipt['status'],
                                 message_id=receipt.get('message_id'))
            return receipt

        async def send(kind, wire, uuid, quote_reply):
            data = self._request('POST', '/im/v1/messages?receive_id_type=chat_id',
                json_body={'receive_id': self.chat, 'msg_type': kind, 'content': wire,
                           'uuid': uuid[:32]})
            mid = data.get('message_id')
            # A POST acknowledgement is only an input to the mandatory GET.
            return {'status': 'unknown', 'message_id': mid if isinstance(mid, str) and mid else None}

        async def readback(receipt):
            return self._card_readback(receipt)

        return asyncio.run(deliver_once(store, turn, 'interactive', payload, send, readback))

    def send_original(self, content: bytes, *, media_type='application/pdf',
                      name='u5-synthetic-original.pdf', delivery_id=None) -> dict:
        self._ready()
        documents = MoodleLarkFiles.from_environment(chat=self.chat, state_dir=self.state_dir / 'files',
            environ=self.environ, transport=self)
        delivery_id = delivery_id or 'u5-original:' + digest([self.app_id, self.chat, 'original_file'])
        mid = None
        try:
            key = documents.upload_file(content, media_type, name, delivery_id)
            cached = load_json(documents._path(delivery_id))['status'] in ('sent', 'unknown')
            receipt = documents.send_document(key, self.chat, delivery_id)
            # Cached sent/unknown states carry no current readback evidence.
            if cached:
                receipt = documents.readback(delivery_id, self.chat)
            mid = receipt.get('message_id')
            evidence = receipt.get('evidence') or {}
            if (receipt.get('status') == 'sent' and isinstance(mid, str) and mid and
                    evidence.get('message_id') == mid and evidence.get('chat_id') == self.chat and
                    evidence.get('delivery_id') == delivery_id and
                    (evidence.get('readback'), evidence.get('match')) in (
                        ('message_chat_file_matched', 'file_key'),
                        ('message_chat_file_content_sha256_matched', 'content_sha256'))):
                return {'status': 'delivered', 'message_id': mid}
        except Exception:
            # Recover only the recorded ID for the status line, without another
            # upload/send/read. The existing journal preserves unknown claims.
            try:
                mid = load_json(documents._path(delivery_id)).get('message_id')
            except Exception:
                pass
        return {'status': 'unknown', 'message_id': mid}

    def send_large(self) -> dict:
        """The 100-row sample exercises the same full-table CSV and file note."""
        self._ready()
        store=UiStore(self.state_dir/'cards.json')
        turn=TrustedTurn(self.app_id,'default',self.chat,'synthetic-u5-user',
                         'synthetic-u5-samples','evidence_large','synthetic-u5-root')
        prior=store.peek_delivery(turn)
        if prior:
            # Preserve the initial card's file note/fingerprint across recovery;
            # an unknown file/card never triggers another POST.
            status=prior.get('table_status','unknown')
        else:
            result,pack=build_sample('evidence_large')
            artifact=evidence_table_csv(result=result.to_dict(),pack=pack.to_dict())
            receipt=self.send_original(artifact['content'],media_type=artifact['media_type'],
                name=artifact['name'],delivery_id='u5-large:'+digest([self.app_id,self.chat,'evidence_large']))
            status=receipt['status']
        card=render_sample('evidence_large',table_status=status)
        store.begin_delivery(turn,digest(['interactive',json.dumps(card,ensure_ascii=False)]))
        with store.transaction() as state:
            state['deliveries'][digest([NAMESPACE,asdict(turn),'result'])]['table_status']=status
        receipt=self.send_card('evidence_large',card)
        return receipt if status=='delivered' else dict(receipt,status='unknown')


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes an unrecognized argv value; never print it.
        raise ValueError('invalid_arguments')


def _status(stdout, name, status, mid=None):
    # Remote fields and exception text never become logs. Only safe suffixes.
    suffix = mid[-6:] if isinstance(mid, str) and re.fullmatch(r'[A-Za-z0-9_-]{6,512}', mid) else '-'
    print(name, status, suffix, file=stdout)


def main(argv=None, *, stdin=None, stdout=None, stderr=None, environ=None,
         transport=None, state_dir=None) -> int:
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    environ = os.environ if environ is None else environ
    parser = _Parser(description='Synthetic U5 samples; chat ID is accepted only on stdin.')
    parser.add_argument('--chat-id-stdin', action='store_true', required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--only', nargs='+', choices=SAMPLE_NAMES)
    try:
        args = parser.parse_args(argv)
        chat = read_chat_id(stdin)
        names = tuple(dict.fromkeys(args.only or SAMPLE_NAMES))
        rendered = {name: render_sample(name) for name in names if name != 'original_file'}
        pdf = synthetic_pdf() if 'original_file' in names else None
        if pdf is not None:
            MoodleLarkFiles.validate_file(pdf, 'application/pdf', 'u5-synthetic-original.pdf')
        if args.dry_run:
            for name in names: _status(stdout, name, 'validated')
            return 0
        sender = SampleSender(chat=chat, environ=environ,
            transport=transport if transport is not None else LarkTransport(),
            state_dir=Path.cwd() / '.u5-evidence-state' if state_dir is None else state_dir)
        sender.check_group()
    except Exception:
        _status(stdout, 'preflight', 'failed')
        return 1
    for name in names:
        try:
            receipt = (sender.send_original(pdf) if name == 'original_file' else
                       sender.send_large() if name == 'evidence_large' else sender.send_card(name, rendered[name]))
        except Exception:
            receipt = {'status': 'unknown'}
        status = 'delivered' if receipt.get('status') == 'delivered' else 'unknown'
        _status(stdout, name, status, receipt.get('message_id'))
        if status != 'delivered':
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
