"""Deterministic-first source extraction seam; never reads a file, API or secret.

Call extract with an already-authorized source material object and a parser,
or inject the future P2 source_extract implementation if the parser has no
result. This local package intentionally ships no model/provider integration.
"""
from copy import deepcopy
from assisthub_core.subscriptions import contracts as c
from assisthub_core.subscriptions.extraction import validate_input, validate_output


def extract(material, extractor, now, parser=None):
    validate_input(material, now)
    output = parser(deepcopy(material)) if parser else None
    if output is None:
        if extractor is None:
            return {'status': 'unavailable', 'observation': None, 'reason': 'extractor_not_configured'}
        output = extractor(deepcopy(material))
    return validate_output(material, output, now)


def provider_balance(asset_id, source_ref, raw_locator, observed_at, result):
    """Normalize an already-obtained read-only response, never infer from usage."""
    c.require(isinstance(result, dict), 'provider result must be an object')
    available = result.get('status') == 'ok'
    if available:
        c.require(result.get('kind') == 'balance', 'provider did not return balance')
        c.require(result.get('value') is not None, 'available balance needs value')
    args = dict(asset_id=asset_id, source_ref=source_ref, raw_locator=raw_locator,
                observed_at=observed_at.isoformat(), kind='balance', source_type='official_api',
                verification='verified' if available else 'unavailable',
                original_value=result.get('value') if available else None,
                original_currency=result.get('currency') if available else None)
    c.observation(args, observed_at)
    return args
