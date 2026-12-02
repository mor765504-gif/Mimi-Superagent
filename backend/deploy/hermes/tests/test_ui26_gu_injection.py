from pathlib import Path

from deploy.hermes.ui26_gu_injection import CapabilityInjector


CATALOG = Path(__file__).resolve().parents[3] / 'frontend/prompts/genui/catalog.generated.json'


def _prepare(**capabilities):
    injector = CapabilityInjector(CATALOG)
    auth = {
        'authenticated': True,
        'principal': 'test-owner',
        'allowed_sessions': ['test-session'],
        'profile': {'genui': capabilities},
    }
    return injector.prepare_session_chat(auth, 'test-session', {'message': 'Find a route'})['instructions']


def test_life_and_maps_prompt_uses_verified_data_and_host_routing():
    prompt = _prepare(supports_ui=True)
    assert 'mainland China (cn_mainland) uses Tencent Maps or configured Amap for transit and POI' in prompt
    assert 'overseas uses Google Maps for transit and POI' in prompt
    assert 'Apple MapKit for native inline preview' in prompt
    assert 'routed_provider="apple_maps"' not in prompt
    for tag in ('Weather', 'HourlyForecast', 'DailyForecast', 'ProductCarousel', 'ProductCompare',
                'RideOptions', 'FareCompare', 'MapView', 'RouteView', 'PlaceCard'):
        assert f'{tag}:' in prompt
    assert 'the map_route ToolCard template' in prompt
    assert 'WAIT_AUTH, ERROR, and direct-link-only results' in prompt


def test_transaction_policy_applies_to_ui_and_text_without_enabling_unsupported_cards():
    for capabilities in ({'supports_ui': True}, {'supports_ui': True, 'components': ['Text']}, {'supports_ui': False}):
        prompt = _prepare(**capabilities)
        for tag in ('TransactionApproval', 'PaymentHandoff', 'PaymentReceipt', 'RefundStatus', 'Cancellation'):
            assert tag in prompt
        assert 'Only the host may render these cards from verified, signed host tool outputs' in prompt
        assert 'Never generate or reconstruct' in prompt
        assert 'Mimi Payment Gateway' in prompt
        if capabilities != {'supports_ui': True}:
            assert 'Life / Apple / Cloud result cards' not in prompt
            assert 'the map_route ToolCard template' not in prompt
