"""Deterministic inputs shared by tools and local ingest. Unknowns stay null."""
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from ..tasks import TaskInputError

STATUSES = ('active', 'paused', 'cancelled', 'expired', 'unknown')
KINDS = ('invoice', 'balance', 'usage', 'quota', 'renewal_notice', 'plan_change')
VERIFICATIONS = ('verified', 'user_confirmed', 'unverified', 'unknown', 'unavailable')
SOURCE_TYPES = ('manual', 'document', 'official_api', 'usage_ledger')
ASSET_FIELDS = ('service_name', 'account_alias', 'product_plan', 'status', 'billing_currency',
                'recurring_amount_minor', 'billing_period', 'renewal_at', 'auto_renew',
                'provider_account_ref', 'cancelled_at', 'access_until')
STALE_SECONDS = 7 * 86400


def require(condition, message):
    if not condition:
        raise TaskInputError(message)


def fields(args, allowed):
    require(isinstance(args, dict), 'arguments must be an object')
    require(not (set(args)-set(allowed)), 'unsupported fields: %s' % sorted(set(args)-set(allowed)))


def text(value, name, nullable=False):
    if value is None and nullable:
        return None
    require(isinstance(value, str) and bool(value.strip()), name+' must be nonempty text')
    return value.strip()


def integer(value, name, minimum=0):
    require(type(value) is int and minimum <= value <= 2**63-1, name+' must be an integer >= '+str(minimum))
    return value


def instant(value, name, nullable=False):
    if value is None and nullable:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        require(dt.tzinfo is not None, name+' needs timezone')
        return dt.astimezone(timezone.utc).isoformat()
    except (AttributeError, TypeError, ValueError) as exc:
        raise TaskInputError(name+' must be an ISO timestamp with timezone') from exc


def currency(value):
    if value is None:
        return None
    require(isinstance(value, str) and re.fullmatch('[A-Z]{3}', value) is not None, 'currency must be uppercase ISO code')
    return value


def decimal(value, name='original_value'):
    if value is None:
        return None
    require(isinstance(value, str) and len(value) <= 100 and re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', value) is not None,
            name+' must be a finite decimal string (no exponent) or null')
    try:
        number = Decimal(value)
        require(number.is_finite(), name+' must be finite')
    except InvalidOperation as exc:
        raise TaskInputError(name+' must be a decimal string') from exc
    return value


def asset_changes(args):
    result = {}
    for key in ASSET_FIELDS:
        if key not in args:
            continue
        value = args[key]
        if key in ('renewal_at', 'cancelled_at', 'access_until'):
            value = instant(value, key, nullable=True)
        elif key == 'status':
            require(value in STATUSES, 'invalid status')
        elif key == 'auto_renew':
            require(value is None or type(value) is bool, 'auto_renew must be boolean or null')
        elif key == 'recurring_amount_minor':
            if value is not None:
                integer(value, key)
        elif key == 'billing_currency':
            currency(value)
        else:
            value = text(value, key, nullable=key != 'service_name')
        result[key] = value
    return result


def observation(args, now):
    allowed = ('asset_id', 'kind', 'original_currency', 'original_value', 'normalized', 'observed_at',
               'source_ref', 'raw_locator', 'external_id', 'billing_period', 'content_hash',
               'request_key', 'confidence', 'verification', 'source_type')
    fields(args, allowed)
    out = {key: args.get(key) for key in allowed if key != 'request_key'}
    for key in ('asset_id', 'source_ref', 'raw_locator'):
        out[key] = text(out[key], key)
    require(out['kind'] in KINDS, 'invalid observation kind')
    out['source_type'] = args.get('source_type', 'manual')
    out['verification'] = args.get('verification', 'unknown')
    require(out['source_type'] in SOURCE_TYPES, 'invalid source_type')
    require(out['verification'] in VERIFICATIONS, 'invalid verification')
    require(out['source_type'] != 'usage_ledger' or out['kind'] == 'usage', 'usage is not balance')
    out['observed_at'] = instant(out['observed_at'], 'observed_at')
    require(datetime.fromisoformat(out['observed_at']) <= now, 'observation cannot be in the future')
    currency(out['original_currency'])
    decimal(out['original_value'])
    if out['kind'] in ('invoice', 'balance', 'usage') and out['original_value'] is not None:
        require(out['original_currency'] is not None, 'monetary value requires original currency')
    if out['verification'] in ('unknown', 'unavailable'):
        require(out['original_value'] is None, 'unknown/unavailable value must be null')
    confidence = out['confidence']
    require(confidence is None or (type(confidence) in (int, float) and 0 <= confidence <= 1), 'confidence must be 0..1 or null')
    for key in ('external_id', 'billing_period', 'content_hash'):
        out[key] = text(out[key], key, nullable=True)
    if out['content_hash'] is not None:
        require(re.fullmatch('sha256:[0-9a-f]{64}', out['content_hash']) is not None, 'invalid content_hash')
    normalized = args.get('normalized', {})
    fields(normalized, ('renewal_at', 'product_plan', 'amount_minor', 'quota_unit'))
    if 'renewal_at' in normalized:
        require(out['kind'] in ('invoice', 'renewal_notice', 'plan_change'), 'renewal date incompatible with kind')
        normalized = dict(normalized, renewal_at=instant(normalized['renewal_at'], 'renewal_at', True))
    if normalized.get('amount_minor') is not None:
        integer(normalized['amount_minor'], 'amount_minor')
        # Normalization is optional. Preserve original values for currencies we
        # do not normalize; never guess their minor-unit exponent.
        exponents = {'USD': 2, 'MYR': 2, 'CNY': 2, 'HKD': 2, 'SGD': 2, 'EUR': 2, 'GBP': 2,
                     'JPY': 0, 'KRW': 0, 'KWD': 3, 'BHD': 3, 'OMR': 3}
        exponent = exponents.get(out['original_currency'])
        require(out['kind'] in ('invoice', 'balance', 'usage') and exponent is not None
                and out['original_value'] is not None, 'amount_minor requires original monetary value and supported currency')
        require(Decimal(out['original_value']) * (10 ** exponent) == normalized['amount_minor'],
                'amount_minor does not match original value/currency')
    for key in ('product_plan', 'quota_unit'):
        if key in normalized:
            text(normalized[key], key, True)
    require(out['verification'] not in ('unknown', 'unavailable') or not any(v is not None for v in normalized.values()),
            'unknown observation cannot contain normalized facts')
    out['normalized'] = normalized
    if out['kind'] == 'invoice' and out['external_id'] is None:
        require(out['billing_period'] is not None and out['content_hash'] is not None,
                'invoice without external_id needs billing_period and content_hash')
    return out
