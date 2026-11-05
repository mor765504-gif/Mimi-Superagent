"""Mimi-owned material signatures and conservative sourced fact selection.

The verifier retains TurnVerifier's HMAC, payload binding, expiration, and nonce
replay checks. Session and event ownership are checked by UI26NativeSource.
"""
import re

from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier


class MimiTurnVerifier(TurnVerifier):
    """One installation verifier for its owned profile's native sessions."""
    def __init__(self, key, *, owner, profile):
        super().__init__(key, owner=owner, chat='unused', profile=profile)

    def check_event(self, event):
        if not isinstance(event, dict):
            raise ValueError('untrusted_native_turn')
        chat = event.get('chat')
        if type(chat) is not str or not chat or chat != chat.strip() or len(chat) > 256:
            raise ValueError('untrusted_native_turn')
        # Delegate the original schema/scope checks; never change this verifier's
        # mutable chat in place, since Core can verify concurrent requests.
        TurnSigner(self.key, owner=self.owner, profile=self.profile, chat=chat,
                   clock=self.clock).check_event(event)

    def signer(self, chat):
        if type(chat) is not str or not chat or chat != chat.strip() or len(chat) > 256:
            raise ValueError('invalid_native_chat')
        return TurnSigner(self.key, owner=self.owner, profile=self.profile,
                          chat=chat, clock=self.clock)


class FinanceMetadataNeedsInput(ValueError):
    """Extracted table does not provide one unambiguous fact scope."""


def select_sourced_facts(cells):
    """Select numeric cells only when the same table states all fact metadata.

    Supported table metadata is an explicit ISO currency (USD, EUR, GBP, CNY,
    HKD, AUD, JPY, KRW), unit (units, thousands, millions, billions), and FY or
    calendar year. Ambiguous/missing metadata and oversized tables fail closed.
    """
    if type(cells) is not list or not 1 <= len(cells) <= 10000:
        raise FinanceMetadataNeedsInput('finance_metadata_needs_input')
    grouped = {}
    for cell in cells:
        if (type(cell) is not dict or type(cell.get('text')) is not str or
                any(type(cell.get(k)) is not int or cell[k] < 1 for k in ('page','table','row','column'))):
            raise ValueError('invalid_extracted_cells')
        grouped.setdefault((cell['page'], cell['table']), []).append(cell)
    result = []
    number = re.compile(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?\Z')
    for group in grouped.values():
        # Metadata must be textual: a numeric data cell alone is not a year.
        headers = ' '.join(c['text'] for c in group if not number.fullmatch(c['text'].strip()))
        currencies = set(re.findall(r'\b(?:USD|EUR|GBP|CNY|HKD|AUD|JPY|KRW)\b', headers.upper()))
        units = set(x.lower() for x in re.findall(r'\b(?:units|thousands|millions|billions)\b', headers, re.I))
        periods = set(re.findall(r'\b(?:FY\s*|year\s+ended\s+)(20\d{2})\b', headers, re.I))
        numeric = [c for c in group if number.fullmatch(c['text'].strip())]
        if numeric and (len(currencies) != 1 or len(units) != 1 or len(periods) != 1):
            raise FinanceMetadataNeedsInput('finance_metadata_needs_input')
        for cell in numeric:
            point = {k: cell[k] for k in ('page','table','row','column')}
            result.append(dict(id='cell-'+'-'.join(str(point[k]) for k in point), cell=point,
                               currency=next(iter(currencies)), unit=next(iter(units)), period=next(iter(periods))))
            if len(result) > 100:
                raise FinanceMetadataNeedsInput('finance_selection_too_large')
    if not result:
        raise FinanceMetadataNeedsInput('finance_metadata_needs_input')
    return result
