"""Exactly four subscription tools; no payment or infrastructure operation."""
from .contracts import STATUSES, KINDS

NAMES = ('get_subscriptions', 'record_subscription', 'record_subscription_observation', 'manage_subscription_reminder')
TEXT = {'type': 'string', 'minLength': 1}
NULL_TEXT = {'type': ['string', 'null'], 'minLength': 1}
TIME = {'type': ['string', 'null'], 'description': 'Actual ISO-8601 timestamp with timezone; null when unknown.'}
VERSION = {'type': 'integer', 'minimum': 1}


def spec(name, description, properties, required=()):
    return {'name': name, 'description': description, 'inputSchema': {
        'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}}


TOOL_SPECS = [
    spec('get_subscriptions', 'Read assets, latest observations and upcoming renewals. Exposes unknown/stale fields; '
         'usage is never balance. No external calls.', {'service': NULL_TEXT, 'status': {'enum': list(STATUSES)+[None]}, 'filter': NULL_TEXT}),
    spec('record_subscription', 'Record user-confirmed subscription facts. Update requires asset_id and expected_version. '
         'Unknowns are null. request_key deduplicates the command. Does not purchase, pay or renew anything.', {
             'asset_id': TEXT, 'expected_version': VERSION, 'service_name': TEXT, 'account_alias': NULL_TEXT,
             'product_plan': NULL_TEXT, 'status': {'enum': list(STATUSES)}, 'billing_currency': NULL_TEXT,
             'recurring_amount_minor': {'type': ['integer', 'null'], 'minimum': 0}, 'billing_period': NULL_TEXT,
             'renewal_at': TIME, 'auto_renew': {'type': ['boolean', 'null']}, 'provider_account_ref': NULL_TEXT,
             'cancelled_at': TIME, 'access_until': TIME, 'source_ref': TEXT, 'request_key': TEXT,
         }, ('source_ref', 'request_key')),
    spec('record_subscription_observation', 'Record an unverified invoice/balance/usage/quota/renewal_notice/plan_change candidate. '
         'Never infer balance from usage. Monetary values are decimal strings in original currency. '
         'Unavailable/unknown value must be null. Invoice identity needs source_ref+external_id, or billing_period+content_hash. '
         'Trusted provider evidence requires the separate host interface. Observations do not replace asset facts.', {
             'asset_id': TEXT, 'kind': {'enum': list(KINDS)}, 'original_value': NULL_TEXT, 'original_currency': NULL_TEXT,
             'observed_at': TEXT, 'source_ref': TEXT, 'raw_locator': TEXT, 'request_key': TEXT,
             'external_id': NULL_TEXT, 'billing_period': NULL_TEXT, 'content_hash': NULL_TEXT,
             'verification': {'enum': ['unverified', 'unknown', 'unavailable']}, 'source_type': {'enum': ['manual', 'document']},
             'confidence': {'type': ['number', 'null'], 'minimum': 0, 'maximum': 1},
             'normalized': {'type': 'object', 'properties': {
                 'renewal_at': TIME, 'product_plan': NULL_TEXT, 'amount_minor': {'type': ['integer', 'null'], 'minimum': 0},
                 'quota_unit': NULL_TEXT}, 'additionalProperties': False},
         }, ('asset_id', 'kind', 'observed_at', 'source_ref', 'raw_locator', 'request_key')),
    spec('manage_subscription_reminder', 'Create/update/pause/resume/cancel/list personal reminder policy. Mutations require '
         'request_key; existing reminders require reminder_id+expected_version. Renewal requires explicit lead_days and '
         'known asset renewal_at; balance requires verified fresh official API balance, threshold_value and matching currency. '
         'Enqueues Core jobs only; notification is not renewal or user-device receipt.', {
             'action': {'enum': ['create', 'update', 'pause', 'resume', 'cancel', 'list']},
             'asset_id': TEXT, 'reminder_id': TEXT, 'expected_version': VERSION, 'request_key': TEXT,
             'reminder_type': {'enum': ['renewal', 'balance']}, 'lead_days': {'type': ['integer', 'null'], 'minimum': 0, 'maximum': 3660},
             'threshold_value': NULL_TEXT, 'currency': NULL_TEXT,
         }, ('action',)),
]
