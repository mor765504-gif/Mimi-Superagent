"""P8.3 boundary for a future P2 source_extract callable (no P2 import).

Input: asset_id, kind, source_type, observed_at, source_ref, raw_locator, text,
locators {locator: excerpt}, optional external_id/billing_period/content_hash.
Output: {kind?: same kind, fields: {name: {value, supported: bool,
source_locator: locator}}}. Only allowlisted fields with a locator in the input
survive. Evidence support is not proof of authenticity; extracted facts are
unverified candidates, never asset updates or verified balance reads.
"""
from datetime import datetime
from . import contracts as c

EXTRACT_FIELDS = ('original_value', 'original_currency', 'renewal_at', 'product_plan', 'amount_minor', 'quota_unit')


def validate_input(material, now):
    c.fields(material, ('asset_id', 'kind', 'source_type', 'observed_at', 'source_ref', 'raw_locator', 'text',
                        'locators', 'external_id', 'billing_period', 'content_hash'))
    for key in ('asset_id', 'source_ref', 'raw_locator', 'text'):
        c.text(material.get(key), key)
    c.require(material.get('kind') in c.KINDS, 'invalid source observation kind')
    c.require(material.get('source_type') in c.SOURCE_TYPES, 'invalid source_type')
    c.require(material['source_type'] != 'usage_ledger' or material['kind'] == 'usage', 'usage is not balance')
    observed_at = c.instant(material.get('observed_at'), 'observed_at')
    c.require(datetime.fromisoformat(observed_at) <= now, 'observation cannot be in the future')
    locators = material.get('locators')
    c.require(isinstance(locators, dict), 'locators must map source locators to excerpts')
    for key, value in locators.items():
        c.text(key, 'source_locator')
        c.text(value, 'excerpt')
        c.require(value in material['text'], 'locator excerpt is absent from source text')
    return observed_at


def validate_output(material, output, now):
    observed_at = validate_input(material, now)
    c.fields(output, ('kind', 'fields'))
    c.require(output.get('kind', material['kind']) == material['kind'], 'extractor cannot change source kind (usage is not balance)')
    fields = output.get('fields')
    c.require(isinstance(fields, dict), 'extracted fields must be an object')
    values = {name: None for name in EXTRACT_FIELDS}
    evidence = {}
    for name, field in fields.items():
        if name not in EXTRACT_FIELDS:
            values[name] = None
            continue
        if not isinstance(field, dict) or field.get('supported') is not True:
            continue
        locator = field.get('source_locator')
        if not isinstance(locator, str) or locator not in material['locators']:
            continue
        value = field.get('value')
        if value is None:
            continue
        if name == 'original_value':
            c.decimal(value)
        elif name == 'original_currency':
            c.currency(value)
        elif name == 'renewal_at':
            if material['kind'] not in ('invoice', 'renewal_notice', 'plan_change'):
                continue
            value = c.instant(value, name)
        elif name == 'amount_minor':
            c.integer(value, name)
        else:
            c.text(value, name)
        values[name] = value
        evidence[name] = {'source_ref': material['source_ref'], 'source_locator': locator}
    if material['kind'] in ('invoice', 'balance', 'usage') and values['original_currency'] is None:
        values['original_value'] = None
        evidence.pop('original_value', None)
    normalized = {k: values[k] for k in ('renewal_at', 'product_plan', 'amount_minor', 'quota_unit') if values[k] is not None}
    obs = {k: material[k] for k in ('asset_id', 'kind', 'source_type', 'source_ref', 'raw_locator')}
    obs.update({k: material[k] for k in ('external_id', 'billing_period', 'content_hash') if k in material})
    obs.update(observed_at=observed_at, original_value=values['original_value'], original_currency=values['original_currency'],
               normalized=normalized, verification='unverified' if evidence else 'unknown')
    c.observation(obs, now)
    return {'status': 'candidate', 'fields': values, 'unknown_fields': [k for k, v in values.items() if v is None],
            'evidence': evidence, 'observation': obs,
            'stale': (now-datetime.fromisoformat(observed_at)).total_seconds() > c.STALE_SECONDS}
