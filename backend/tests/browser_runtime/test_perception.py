import json

import pytest

from adapters.browser_runtime.perception import normalize_atspi_tree, redact_ax_tree


@pytest.mark.parametrize(('source', 'field'), [
    ('at-spi', {'role': 'ATSPI_ROLE_PASSWORD_TEXT'}),
    ('at-spi', {'role': 'entry', 'states': 'ATSPI_STATE_PROTECTED'}),
    ('at-spi', {'role': 'entry', 'attributes': {'input-purpose': 'pin'}}),
    ('webdriver-dom', {'role': 'textbox', 'inputType': 'password'}),
    ('webdriver-dom', {'role': 'textbox', 'attributes': {'autocomplete': 'section-login one-time-code'}}),
    ('webdriver-dom', {'role': 'textbox', 'attributes': {'autocomplete': 'cc-number'}}),
    ('webdriver-dom', {'role': 'textbox', 'attributes': {'name': 'clientApiKey'}}),
])
def test_sensitive_field_payloads_and_echoes_are_redacted(source, field):
    secret = 'T5x-Fz913'
    node = {
        'value': secret,
        'text': secret,
        'name': 'Sign in',
        'description': f'Current value is {secret}',
        'bounds': [1, 2, 3, 4],
        'children': ({'role': 'text', 'name': 'inline credential echo', 'value': secret},),
        **field,
    }
    node['attributes'] = {**node.get('attributes', {}), 'aria-valuetext': secret}
    nodes = [node, {'role': 'text', 'name': f'Output: {secret}'}]
    clean = redact_ax_tree(nodes)
    assert clean[0]['value'] == clean[0]['text'] == '***REDACTED***'
    assert clean[0]['attributes']['aria-valuetext'] == '***REDACTED***'
    assert clean[0]['children'][0]['value'] == '***REDACTED***'
    assert secret not in json.dumps(clean)
    assert node['value'] == secret

    snapshot = normalize_atspi_tree(
        nodes, session_id='session', environment_id='env', observation_source=source,
        title=f'Current value is {secret}',
    ).to_dict()
    assert secret not in json.dumps(snapshot)
    assert snapshot['elements'][0]['value'] == '***REDACTED***'
    assert snapshot['elements'][0]['label'] == 'Sign in'
    assert snapshot['elements'][0]['bounds'] == [1, 2, 3, 4]
    assert snapshot['elements'][0]['sensitive'] and snapshot['elements'][0]['redacted']
    assert snapshot['elements'][2]['label'] == 'Output: ***REDACTED***'


def test_value_alias_and_dom_marker_use_the_perception_marker():
    snapshot = normalize_atspi_tree(
        [
            {'role': 'password text', 'attributes': {'aria-valuetext': 'typed-secret'}},
            {'role': 'entry', 'sensitive': True, 'value': '[REDACTED]'},
            {'role': 'entry', 'label': 'Shipping address', 'value': '221 Main St'},
        ],
        session_id='session', environment_id='env',
    ).to_dict()
    assert [element['value'] for element in snapshot['elements']] == [
        '***REDACTED***', '***REDACTED***', '221 Main St',
    ]
    assert not snapshot['elements'][2]['sensitive']
    assert 'typed-secret' not in json.dumps(snapshot)
