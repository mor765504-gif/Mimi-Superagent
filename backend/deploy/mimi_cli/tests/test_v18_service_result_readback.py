"""Controlled adapter results prove only their observed scope, never live acceptance."""
import pytest

from deploy.mimi_cli.native_service_registry import NativeServiceRegistry


@pytest.fixture
def registry_call():
    registry = NativeServiceRegistry()
    registry.set_credential("controlled-user", "zhihu", "controlled-opaque-reference")
    grant = registry.create_grant("controlled-user", "zhihu", ["search_site"])

    def call(raw):
        return registry.execute_action(
            "zhihu", "search_site", {"query": "controlled"},
            principal="controlled-user", grant_id=grant.grant_id,
            adapter=lambda **kwargs: raw,
        )

    return registry, call


INVALID_RESULTS = [
    None, [], "", "OK", False, 1, {},
    {"source": "controlled", "url": "https://example.invalid"},
    {"status": "OK"}, {"ok": True}, {"success": True},
    {"error": "controlled failure"}, {"errors": ["controlled failure"]},
    {"isError": True, "content": [{"type": "text", "text": "error"}]},
    {"ok": False, "items": [1]}, {"success": False, "items": [1]},
    {"status": "ERROR", "items": [1]},
    {"status": "WAIT_AUTH", "items": [1]},
    {"status": "UNVERIFIED", "items": [1]},
    {"status": "FAILED", "items": [1]},
    {"status": "unknown", "items": [1]},
    {"status": None, "items": [1]},
    {"items": None}, {"answer": ""}, {"answer": "   "},
    {"official_mcp_verified": True, "readback_state": "READBACK_OK"},
]


@pytest.mark.parametrize("raw", INVALID_RESULTS)
def test_invalid_result_never_promotes_success(registry_call, raw):
    registry, call = registry_call
    # A previous assertion must not mask failure of this particular call.
    registry.set_orthogonal_state(
        "zhihu", probe_state="PROBED_OK", readback_state="READBACK_OK",
        official_mcp_verified=True,
    )
    result = call(raw)
    assert result.status == "UNVERIFIED"
    assert result.probe_state == "PROBE_FAILED"
    assert result.readback_state == "NOT_VERIFIED"
    assert result.data is None
    states = registry.get_record("zhihu")["states"]
    assert states["probe_state"] == "PROBE_FAILED"
    assert states["readback_state"] == "NOT_VERIFIED"
    assert states["official_mcp_verified"] is False
    assert not registry.is_ready("zhihu")


@pytest.mark.parametrize("raw", [
    {"answer": "controlled answer", "source": "controlled"},
    {"items": []}, {"items": [1], "error": None},
    {"repos": ["controlled/repo"], "usage": {"prompt_tokens": 1}},
    {"trains": ["G1"]}, {"status": "OK", "items": []},
    {"items": [1], "official_mcp_verified": True, "readback_state": "READBACK_OK"},
])
def test_valid_payload_remains_ok_without_inventing_readback(registry_call, raw):
    registry, call = registry_call
    result = call(raw)
    assert result.status == "OK"
    assert result.data["payload"] == raw
    assert result.probe_state == "PROBED_OK"
    assert result.readback_state == "NOT_VERIFIED"
    assert result.provenance == "official_mcp"
    assert result.is_official  # Catalog provenance is preserved, not verification.
    states = registry.get_record("zhihu")["states"]
    assert states["readback_state"] == "NOT_VERIFIED"
    assert states["official_mcp_verified"] is False
    assert not registry.is_ready("zhihu")


def test_adapter_exception_clears_unsupported_success(registry_call):
    registry, _ = registry_call
    registry.set_orthogonal_state(
        "zhihu", probe_state="PROBED_OK", readback_state="READBACK_OK",
        official_mcp_verified=True,
    )
    grant = registry.create_grant("controlled-user", "zhihu", ["search_site"])

    def fail(**kwargs):
        raise RuntimeError("controlled adapter exception")

    with pytest.raises(RuntimeError, match="controlled adapter exception"):
        registry.execute_action(
            "zhihu", "search_site", {"query": "controlled"},
            principal="controlled-user", grant_id=grant.grant_id, adapter=fail,
        )
    states = registry.get_record("zhihu")["states"]
    assert states["probe_state"] == "PROBE_FAILED"
    assert states["readback_state"] == "NOT_VERIFIED"
    assert states["official_mcp_verified"] is False
