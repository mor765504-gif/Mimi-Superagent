"""L-20 local contract tests using isolated approval, journal and network fixtures."""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import base64
import hashlib
import hmac
import json
import ssl
import threading
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from deploy.mimi_cli.payment_gateway import (
    CardNetwork, DisputeRecord, ISO_4217_MINOR_UNITS, MastercardAgentPayAdapter,
    MastercardAgentPayConfig, MDESCryptogram, MDESOperation, MimiPaymentGateway,
    NetworkTokenRecord, PaymentAccess, PaymentGatewayError, PaymentIntent,
    PaymentPolicy, PaymentStatus, ProviderObservation, SpendLimits, TokenStatus,
    UserTakeoverRequired, VisaVicAdapter, VisaVicConfig, build_verifiable_intent_claims,
    order_approval_binding, payment_approval_binding,
)
from deploy.mimi_cli.payment_sandbox import SensitiveDataLeakageError


NOW = int(datetime(2026, 12, 3, 12, tzinfo=timezone.utc).timestamp())
MERCHANT = "https://shop.example"
VISA_API = "https://sandbox.api.visa.com/vdp/v1/instructions"
VISA_MCP = "https://sandbox.mcp.visa.com/runtime"
MC_API = "https://sandbox.api.mastercard.com/mdes/example"
VISA_CONFIG = VisaVicConfig(
    TRID="fixture-trid", external_app_id="fixture-app", bid="fixture-bid",
    vars_agent_id="fixture-vars", mtls_cert_ref="vault:cert", mle_key_ref="vault:mle",
    x_pay_key_ref="vault:xpay",
)
MC_CONFIG = MastercardAgentPayConfig(
    consumer_key="fixture-key", oauth1a_signing_key_ref="vault:sign",
    jwe_encryption_key_ref="vault:jwe", agent_registry_id="fixture-agent",
)
def fixture_jwe(enc, **headers):
    # Validate the profile supplied by the encryption port without wire traffic.
    header = {"alg": "RSA-OAEP-256", "enc": enc, "kid": "fixture-kid", **headers}
    protected = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    return protected + ".a2V5.aXY.Y2lwaGVy.dGFn"


VISA_JWE = fixture_jwe("A128GCM", iat=NOW * 1000)
MC_JWE = fixture_jwe("A256GCM")


class SecurityFixture:
    def __init__(self):
        self.has_credentials = True
        self.environment_allowed = True
        self.registry_verified = True
        self.plaintexts = []
        self.signature_bases = []
        self.intent_calls = []
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.api_key = "fixture-api-key"
        self.api_secret = b"fixture-xpay-secret"
        self.ciphertext = None
        self.signature = b"fixture-rsa-signature"
        self.verified_claims = None

    def credentials_available(self, config):
        return self.has_credentials

    def environment_approved(self, config):
        return self.environment_allowed

    def kya_verified(self, config):
        return self.registry_verified

    def mtls_context(self, config):
        return self.context

    def x_pay_credentials(self, config):
        return self.api_key, self.api_secret

    def encrypt_mle(self, config, plaintext):
        self.plaintexts.append((config, json.loads(plaintext)))
        return VISA_JWE if self.ciphertext is None else self.ciphertext

    def encrypt_jwe(self, config, plaintext):
        self.plaintexts.append((config, json.loads(plaintext)))
        return MC_JWE if self.ciphertext is None else self.ciphertext

    def sign_oauth1_rsa_sha256(self, config, signature_base):
        self.signature_bases.append((config, signature_base))
        return self.signature

    def verified_payment_claims(self, config, presentation, *, principal, token_ref, now):
        self.intent_calls.append((config, principal, token_ref, now))
        if presentation != b"issuer-verified-fixture":
            raise ValueError("fixture rejected upstream presentation")
        return self.verified_claims


class ApprovalFixture:
    """Signed test proof scoped to action, principal, exact binding and expiry."""

    key = b"fixture-native-approval-key"

    def __init__(self):
        self.calls = []

    def issue(self, action, binding, *, principal="alice", exp=NOW + 100):
        prefix = str(exp).encode()
        scope = json.dumps([principal, action, binding.hex(), exp]).encode()
        signature = hmac.digest(self.key, scope, "sha256").hex().encode()
        return PaymentAccess("native_user", principal, prefix + b"." + signature)

    def verify(self, *, principal, action, binding, evidence, now):
        self.calls.append((principal, action, binding, now))
        exp = int(evidence.split(b".", 1)[0])
        expected = self.issue(action, binding, exp=exp, principal=principal).signed_approval
        return exp if now < exp and hmac.compare_digest(evidence, expected) else None


class AccountFixture:
    def __init__(self):
        self.tokens = {}
        self.payments = {}
        self.disputes = {}

    def get_token(self, ref):
        return self.tokens.get(ref)

    def get_payment(self, ref):
        return self.payments.get(ref)

    def idempotency_key_used(self, key):
        return any(payment.idempotency_key == key for payment in self.payments.values())

    def nonce_used(self, nonce):
        return any(payment.intent.nonce == nonce for payment in self.payments.values())

    def reserved_spend(self, currency, since):
        return sum(payment.intent.amount_minor for payment in self.payments.values()
                   if payment.intent.currency == currency and payment.created_at >= since
                   and payment.status in (PaymentStatus.UNKNOWN, PaymentStatus.SUCCEEDED))

    def save_payment(self, payment):
        self.payments[payment.intent.order_ref] = payment

    def get_dispute(self, ref):
        return self.disputes.get(ref)

    def save_dispute(self, dispute):
        self.disputes[dispute.order_ref] = dispute


class JournalFixture:
    def __init__(self):
        self.accounts = defaultdict(AccountFixture)
        self.lock = threading.Lock()
        self.in_transaction = threading.local()
        self.fail_reservation_commit = False
        self.after_reservation_commit = lambda: None

    @contextmanager
    def transaction(self, principal):
        with self.lock:
            account = self.accounts[principal]
            before = account.payments.copy(), account.disputes.copy()
            self.in_transaction.active = True
            try:
                yield account
                if set(account.payments) != set(before[0]):
                    if self.fail_reservation_commit:
                        raise OSError("fixture commit failed")
                    self.after_reservation_commit()
            except BaseException:
                account.payments, account.disputes = before
                raise
            finally:
                self.in_transaction.active = False


class TransportFixture:
    def __init__(self):
        self.submits = []
        self.readbacks = []
        self.on_submit = lambda payment: self.observe(payment)
        self.on_readback = lambda payment: None

    @staticmethod
    def observe(payment, *, status=PaymentStatus.SUCCEEDED):
        order = payment.intent
        return ProviderObservation(
            payment.effect_ref, status, "provider:txn",
            order.amount_minor, order.currency, order.merchant_origin,
        )

    def submit(self, adapter, payment, token, **evidence):
        self.submits.append((adapter, payment, token, evidence))
        return self.on_submit(payment)

    def readback(self, adapter, payment):
        self.readbacks.append((adapter, payment))
        return self.on_readback(payment)


def token(network=CardNetwork.VISA, **changes):
    return replace(NetworkTokenRecord("vault:tok", network, "0123", 12, 2027, TokenStatus.ACTIVE), **changes)


def intent(**changes):
    return replace(
        PaymentIntent("order:1", "vault:tok", CardNetwork.VISA, 1000, "USD",
                      MERCHANT, "5411", NOW + 100, "nonce:1"), **changes,
    )


class GatewayFixture:
    def __init__(self):
        self.now = NOW
        self.security = SecurityFixture()
        self.approval = ApprovalFixture()
        self.journal = JournalFixture()
        self.transport = TransportFixture()
        self.journal.accounts["alice"].tokens["vault:tok"] = token()
        self.visa = VisaVicAdapter(VISA_CONFIG, self.security)
        self.mastercard = MastercardAgentPayAdapter(MC_CONFIG, self.security)
        self.policy = PaymentPolicy(
            frozenset({MERCHANT}), frozenset({"7995"}),
            {"USD": SpendLimits(2000, 3000, 5000), "JPY": SpendLimits(2000, 3000, 5000)},
        )
        self.gateway = self.make()

    def make(self, **changes):
        args = dict(
            journal=self.journal, verifier=self.approval, policy=self.policy,
            visa=self.visa, mastercard=self.mastercard, transport=self.transport,
            clock=lambda: self.now,
        )
        args.update(changes)
        return MimiPaymentGateway(**args)

    def approve_payment(self, order, key="key:1", **scope):
        return self.approval.issue("payment.submit", payment_approval_binding(order, key), **scope)

    def approve_order(self, verb, ref="order:1", **scope):
        return self.approval.issue(f"payment.{verb}", order_approval_binding(ref), **scope)

    def pay(self, order=None, key="key:1", **kwargs):
        order = intent() if order is None else order
        return self.gateway.pay(order, key, access=self.approve_payment(order, key), **kwargs)


@pytest.fixture
def runtime():
    return GatewayFixture()


def test_full_iso_4217_table_and_minor_units():
    assert len(ISO_4217_MINOR_UNITS) == 178
    assert {code: ISO_4217_MINOR_UNITS[code] for code in
            ("KRW", "JPY", "KWD", "BHD", "USD", "CNY", "HKD", "EUR", "SGD", "CLF", "UYI", "XAU")} == {
        "KRW": 0, "JPY": 0, "KWD": 3, "BHD": 3, "USD": 2, "CNY": 2, "HKD": 2,
        "EUR": 2, "SGD": 2, "CLF": 4, "UYI": 0, "XAU": None,
    }
    assert "TWD" in ISO_4217_MINOR_UNITS
    assert "BGN" not in ISO_4217_MINOR_UNITS
    with pytest.raises(TypeError):
        ISO_4217_MINOR_UNITS["JPY"] = 2


@pytest.mark.parametrize("changes, code", [
    ({"currency": "XXX"}, "UNSUPPORTED_CURRENCY"),
    ({"currency": "USX"}, "UNSUPPORTED_CURRENCY"),
    ({"currency": "usd"}, "UNSUPPORTED_CURRENCY"),
    ({"amount_minor": True}, "INVALID_MINOR_AMOUNT"),
    ({"amount_minor": 1.05}, "INVALID_MINOR_AMOUNT"),
    ({"amount_minor": 0}, "INVALID_MINOR_AMOUNT"),
    ({"amount_minor": -1}, "INVALID_MINOR_AMOUNT"),
    ({"category": "5411 "}, "INVALID_MCC"),
    ({"exp": False}, "INVALID_PAYMENT_EXPIRY"),
    ({"environment": "fixture"}, "INVALID_PAYMENT_ENVIRONMENT"),
    ({"nonce": "4111111111111111"}, "INVALID_PAYMENT_REFERENCE"),
    ({"merchant_origin": MERCHANT + "/checkout"}, "INVALID_MERCHANT_ORIGIN"),
    ({"merchant_origin": MERCHANT + "?"}, "INVALID_MERCHANT_ORIGIN"),
])
def test_intent_rejects_invalid_contract_fields(changes, code):
    with pytest.raises(PaymentGatewayError, match=code):
        intent(**changes)


def test_network_token_serialization_and_lifecycle():
    provisioning = token(status=TokenStatus.PROVISIONING)
    active = provisioning.transition(TokenStatus.ACTIVE)
    suspended = active.transition(TokenStatus.SUSPENDED)
    assert suspended.transition(TokenStatus.ACTIVE) == active
    record = active.transition(TokenStatus.REVOKED)
    assert record.transition(TokenStatus.REVOKED) == record
    assert NetworkTokenRecord.from_record(record.to_record()) == record
    assert record.to_record() == {
        "token_ref": "vault:tok", "network": "visa", "last4": "0123",
        "exp_month": 12, "exp_year": 2027, "status": "REVOKED",
    }
    for terminal in (record, active.transition(TokenStatus.EXPIRED)):
        with pytest.raises(PaymentGatewayError, match="INVALID_TOKEN_TRANSITION"):
            terminal.transition(TokenStatus.ACTIVE)
    with pytest.raises(PaymentGatewayError, match="INVALID_TOKEN_TRANSITION"):
        provisioning.transition(TokenStatus.SUSPENDED)
    assert active.usable_at(datetime(2027, 12, 31, tzinfo=timezone.utc))
    assert not active.usable_at(datetime(2028, 1, 1, tzinfo=timezone.utc))


@pytest.mark.parametrize("key, value", [
    ("pan", "4111111111111111"), ("cvv", "123"), ("PIN", "1234"),
    ("cardNumber", "4111111111111111"), ("secret", {"nested": "123"}),
    ("token_ref", "4111111111111111"), ("token_ref", "vault:4111111111111111"),
    ("token_ref", "1234"),
    ("last4", "4111111111111111"), ("last4", "１２３４"),
])
def test_token_persistence_rejects_raw_card_fields(key, value):
    record = token().to_record()
    record[key] = value
    with pytest.raises(SensitiveDataLeakageError) as caught:
        NetworkTokenRecord.from_record(record)
    assert str(value) not in str(caught.value)


@pytest.mark.parametrize("adapter, endpoint, code", [
    (VisaVicAdapter(VisaVicConfig()), VISA_API, "WAIT_VISA_SANDBOX_CONFIG"),
    (MastercardAgentPayAdapter(MastercardAgentPayConfig()), MC_API, "WAIT_MASTERCARD_SANDBOX_CONFIG"),
])
def test_no_default_provider_credentials(adapter, endpoint, code):
    with pytest.raises(PaymentGatewayError, match=code) as caught:
        adapter.build_request(endpoint, {})
    assert caught.value.status_code == 503


@pytest.mark.parametrize("environment", ["cte", "prod"])
def test_visa_requires_certification_for_selected_environment(environment):
    security = SecurityFixture()
    security.environment_allowed = False
    adapter = VisaVicAdapter(replace(VISA_CONFIG, environment=environment), security)
    with pytest.raises(PaymentGatewayError, match="WAIT_VISA_CTE_APPROVAL"):
        adapter.build_request(VISA_API, {})
    assert security.plaintexts == []


@pytest.mark.parametrize("environment", ["sandbox", "prod"])
def test_mastercard_requires_verified_kya_in_selected_environment(environment):
    security = SecurityFixture()
    security.registry_verified = False
    adapter = MastercardAgentPayAdapter(replace(MC_CONFIG, environment=environment), security)
    with pytest.raises(PaymentGatewayError, match="WAIT_MASTERCARD_KYA_APPROVAL"):
        adapter.build_request(MC_API, {})
    assert security.plaintexts == []


@pytest.mark.parametrize("url", [
    "https://visa.com/vdp/test", "https://visa.com.evil.test/vdp/test",
    "https://notvisa.com/vdp/test", "https://user@sandbox.api.visa.com/vdp/test",
    "http://sandbox.api.visa.com/vdp/test", "https://sandbox.api.visa.com:444/vdp/test",
    "https://sandbox.api.visa.com./vdp/test", "https://sandbox.api.visa.com/vdp/test#",
    "https://sandbox.api.visa.com\\@evil.test/vdp/test",
    "https://sandbox.api.visa.com\n.evil.test/vdp/test", "https://sandbox.api.visa.com:/vdp/test",
])
def test_visa_domain_and_tls_boundary(runtime, url):
    with pytest.raises(PaymentGatewayError, match="INVALID_HTTPS_ENDPOINT|DESTINATION_FORBIDDEN"):
        runtime.visa.build_request(url, {})
    assert runtime.security.plaintexts == []


def test_mastercard_rejects_spoofed_domains(runtime):
    with pytest.raises(PaymentGatewayError, match="DESTINATION_FORBIDDEN"):
        runtime.mastercard.build_request("https://sandbox.api.mastercard.com.evil.test/pay", {})
    with pytest.raises(PaymentGatewayError, match="DESTINATION_FORBIDDEN"):
        runtime.mastercard.build_request(VISA_API, {})
    assert runtime.security.plaintexts == []


@pytest.mark.parametrize("path, resource", [
    ("/vdp/v1/instructions", "v1/instructions"), ("/vts/provisionedTokens", "vts/provisionedTokens"),
])
def test_visa_envelope_uses_tls_and_signs_encrypted_body(runtime, path, resource):
    envelope = runtime.visa.build_request(
        f"https://sandbox.api.visa.com{path}?z=%2B&a=x", {"token_ref": "vault:tok"}, now=NOW,
    )
    parts = urlsplit(envelope.url)
    assert envelope.method == "POST"
    assert parts.query == "a=x&apikey=fixture-api-key&z=%2B"
    assert envelope.tls_context is runtime.security.context
    assert envelope.tls_context.verify_mode == ssl.CERT_REQUIRED
    assert envelope.tls_context.check_hostname
    assert json.loads(envelope.body) == {"encData": VISA_JWE}
    message = f"{NOW}{resource}{parts.query}".encode() + envelope.body
    expected = hmac.digest(runtime.security.api_secret, message, "sha256").hex()
    assert envelope.headers["X-PAY-TOKEN"] == f"xv2:{NOW}:{expected}"
    assert runtime.security.plaintexts == [(VISA_CONFIG, {"token_ref": "vault:tok"})]
    assert "fixture-api-key" not in repr(envelope)
    assert VISA_JWE not in repr(envelope)
    assert "fixture-trid" not in repr(VISA_CONFIG)


def test_visa_blocks_unverified_tls_and_untrusted_api_key(runtime):
    with pytest.raises(PaymentGatewayError, match="KEY_MUST_COME_FROM_VAULT"):
        runtime.visa.build_request(VISA_API + "?apiKey=overridden", {})
    runtime.security.context.check_hostname = False
    with pytest.raises(PaymentGatewayError, match="WAIT_VISA_SANDBOX_CONFIG"):
        runtime.visa.build_request(VISA_API, {})
    assert runtime.security.plaintexts == []


def test_visa_rest_host_must_match_approved_environment(runtime):
    adapter = VisaVicAdapter(replace(VISA_CONFIG, environment="cte"), runtime.security)
    with pytest.raises(PaymentGatewayError, match="VISA_ENDPOINT_ENVIRONMENT_MISMATCH"):
        adapter.build_request(VISA_API, {}, now=NOW)
    cte_url = VISA_API.replace("sandbox.api", "cert.api")
    assert urlsplit(adapter.build_request(cte_url, {}, now=NOW).url).hostname == "cert.api.visa.com"


def test_mastercard_signs_exact_jwe_with_oauth1a(runtime):
    envelope = runtime.mastercard.build_request(
        MC_API + "?tag=b&tag=a&blank=&literal=a%2Bb", {"token_ref": "vault:tok"}, now=NOW,
    )
    assert json.loads(envelope.body) == {"encryptedData": MC_JWE}
    assert envelope.url == MC_API + "?tag=b&tag=a&blank=&literal=a%2Bb"
    config, base = runtime.security.signature_bases[0]
    assert config is MC_CONFIG
    method, encoded_url, encoded_params = base.decode().split("&")
    assert (method, unquote(encoded_url)) == ("POST", MC_API)
    normalized = unquote(encoded_params)
    assert normalized.split("&") == sorted(normalized.split("&"))
    parameters = parse_qs(normalized, keep_blank_values=True)
    assert parameters["tag"] == ["a", "b"]
    assert parameters["blank"] == [""]
    assert parameters["literal"] == ["a+b"]
    assert parameters["oauth_signature_method"] == ["RSA-SHA256"]
    assert parameters["oauth_body_hash"] == [base64.b64encode(hashlib.sha256(envelope.body).digest()).decode()]
    assert parameters["oauth_timestamp"] == [str(NOW)]
    assert len(parameters["oauth_nonce"][0]) == 32
    assert "oauth_signature_method=\"RSA-SHA256\"" in envelope.headers["Authorization"]
    assert "oauth_signature=\"Zml4dHVyZS1yc2Etc2lnbmF0dXJl\"" in envelope.headers["Authorization"]
    assert runtime.security.plaintexts == [(MC_CONFIG, {"token_ref": "vault:tok"})]
    assert "fixture-key" not in repr(MC_CONFIG)
    assert "Authorization" not in repr(envelope)


@pytest.mark.parametrize("name, endpoint", [("visa", VISA_API), ("mastercard", MC_API)])
def test_envelopes_refuse_plaintext_and_raw_fields(runtime, name, endpoint):
    adapter = getattr(runtime, name)
    with pytest.raises(SensitiveDataLeakageError):
        adapter.build_request(endpoint, {"nested": {"cvv": "123"}})
    assert runtime.security.plaintexts == []
    runtime.security.ciphertext = "plaintext-fallback"
    with pytest.raises(PaymentGatewayError, match="NETWORK_JWE_REQUIRED"):
        adapter.build_request(endpoint, {"token_ref": "vault:tok"})
    runtime.security.ciphertext = fixture_jwe("A128GCM", alg="none")
    with pytest.raises(PaymentGatewayError, match="NETWORK_JWE_PROFILE_MISMATCH"):
        adapter.build_request(endpoint, {"token_ref": "vault:tok"})


def test_mastercard_blocks_oauth_query_and_empty_signature(runtime):
    with pytest.raises(PaymentGatewayError, match="OAUTH_QUERY_FORBIDDEN"):
        runtime.mastercard.build_request(MC_API + "?oauth_signature=caller", {})
    runtime.security.signature = b""
    with pytest.raises(PaymentGatewayError, match="SIGNATURE_REQUIRED"):
        runtime.mastercard.build_request(MC_API, {})


@pytest.mark.parametrize("field, tampered", [
    ("amount_minor", 1001), ("amount_minor", 1000.0), ("currency", "EUR"),
    ("merchant_origin", "https://other.example"), ("category", "7995"),
    ("exp", NOW + 99), ("nonce", "other-nonce"),
])
def test_verifiable_intent_requires_each_signed_claim(runtime, field, tampered):
    order = intent(network=CardNetwork.MASTERCARD)
    runtime.security.verified_claims = build_verifiable_intent_claims(order)
    runtime.security.verified_claims[field] = tampered
    with pytest.raises(UserTakeoverRequired):
        runtime.mastercard.verify_verifiable_intent(b"issuer-verified-fixture", order, principal="alice", now=NOW)


def test_verifiable_intent_requires_upstream_signature_and_current_expiry(runtime):
    order = intent(network=CardNetwork.MASTERCARD)
    runtime.security.verified_claims = build_verifiable_intent_claims(order)
    runtime.mastercard.verify_verifiable_intent(b"issuer-verified-fixture", order, principal="alice", now=NOW)
    assert runtime.security.intent_calls == [(MC_CONFIG, "alice", order.token_ref, NOW)]
    for proof, when in ((None, NOW), (b"tampered-fixture", NOW), (b"issuer-verified-fixture", order.exp)):
        with pytest.raises(UserTakeoverRequired):
            runtime.mastercard.verify_verifiable_intent(proof, order, principal="alice", now=when)


@pytest.mark.parametrize("operation, state, mode", [
    (MDESOperation.PROVISION, TokenStatus.PROVISIONING, None),
    (MDESOperation.SUSPEND, TokenStatus.ACTIVE, None),
    (MDESOperation.RESUME, TokenStatus.SUSPENDED, None),
    (MDESOperation.REVOKE, TokenStatus.SUSPENDED, None),
    (MDESOperation.GENERATE_CREDENTIAL, TokenStatus.ACTIVE, MDESCryptogram.DSRP),
    (MDESOperation.GENERATE_CREDENTIAL, TokenStatus.ACTIVE, MDESCryptogram.DTVC),
])
def test_mdes_commands_take_token_references_only(runtime, operation, state, mode):
    record = token(CardNetwork.MASTERCARD, status=state)
    runtime.mastercard.build_mdes_request(MC_API, operation, record, cryptogram=mode, now=NOW)
    payload = {"tokenUniqueReference": record.token_ref}
    if mode is not None:
        payload["cryptogramType"] = mode.value
    assert runtime.security.plaintexts == [(MC_CONFIG, payload)]
    assert record.status == state


@pytest.mark.parametrize("record, operation, code", [
    (token(), MDESOperation.REVOKE, "MDES_TOKEN_UNAVAILABLE"),
    (token(CardNetwork.MASTERCARD, status=TokenStatus.REVOKED), MDESOperation.RESUME, "MDES_TOKEN_UNAVAILABLE"),
    (token(CardNetwork.MASTERCARD, status=TokenStatus.PROVISIONING),
     MDESOperation.GENERATE_CREDENTIAL, "INVALID_MDES_TOKEN_STATE"),
    (token(CardNetwork.MASTERCARD, exp_year=2025),
     MDESOperation.GENERATE_CREDENTIAL, "INVALID_MDES_TOKEN_STATE"),
])
def test_mdes_cannot_generate_or_reinstate_unusable_tokens(runtime, record, operation, code):
    with pytest.raises(PaymentGatewayError, match=code):
        runtime.mastercard.build_mdes_request(MC_API, operation, record, cryptogram=MDESCryptogram.DSRP, now=NOW)
    assert runtime.security.plaintexts == []


class McpFixture:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.calls = []

    def request(self, config, endpoint, method, params):
        self.calls.append((config, endpoint, method, dict(params)))
        return next(self.pages)


def test_visa_mcp_lists_only_real_authenticated_response_pages(runtime):
    tools = [{"name": name, "inputSchema": {"type": "object"}} for name in ("list_tokens", "submit_instruction")]
    client = McpFixture([{"tools": [tools[0]], "nextCursor": "page:2"}, {"tools": [tools[1]]}])
    gateway = runtime.make(visa_mcp_endpoint=VISA_MCP, visa_mcp_client=client)
    approval = runtime.approval.issue("visa.tools/list", b'{"version":1}')
    assert gateway.ordinary_mcp_direct_call_allowed is False
    with pytest.raises(UserTakeoverRequired) as caught:
        gateway.list_visa_tools(replace(approval, source="ordinary_mcp"))
    assert caught.value.status_code == 403
    assert client.calls == []
    assert gateway.list_visa_tools(approval) == tuple(tools)
    assert client.calls == [
        (VISA_CONFIG, VISA_MCP, "tools/list", {}),
        (VISA_CONFIG, VISA_MCP, "tools/list", {"cursor": "page:2"}),
    ]


@pytest.mark.parametrize("endpoint, pages, code", [
    ("https://visa.com.evil.test/runtime", [], "DESTINATION_FORBIDDEN"),
    (VISA_MCP, [], "VISA_MCP_REQUEST_FAILED"),
    (VISA_MCP, [{"tools": ["untrusted"]}], "INVALID_VISA_TOOLS_RESPONSE"),
    (VISA_MCP, [{"data": ["unverified"]}], "INVALID_VISA_TOOLS_RESPONSE"),
    (VISA_MCP, [{"tools": [], "nextCursor": "p"}] * 2, "INVALID_VISA_TOOLS_PAGINATION"),
])
def test_visa_mcp_refuses_untrusted_endpoint_or_bad_result(runtime, endpoint, pages, code):
    client = McpFixture(pages)
    gateway = runtime.make(visa_mcp_endpoint=endpoint, visa_mcp_client=client)
    approval = runtime.approval.issue("visa.tools/list", b'{"version":1}')
    with pytest.raises(PaymentGatewayError, match=code):
        gateway.list_visa_tools(approval)
    assert all(call[2] == "tools/list" for call in client.calls)


@pytest.mark.parametrize("source", ["model", "ordinary_mcp", "api", "passkey_pending", None])
def test_unapproved_entrypoints_return_takeover_required_before_any_work(runtime, source):
    approval = runtime.approve_payment(intent())
    access = None if source is None else replace(approval, source=source)
    for operation in (
        lambda: runtime.gateway.pay(intent(), "wrong-key", access=access),
        lambda: runtime.gateway.reconcile("order:1", access=access),
        lambda: runtime.gateway.open_dispute("order:1", access=access),
        lambda: runtime.gateway.list_visa_tools(access),
    ):
        with pytest.raises(UserTakeoverRequired) as caught:
            operation()
        assert caught.value.code == "MGRS_E3_G12_USER_TAKEOVER_REQUIRED"
        assert caught.value.status_code == 403
    assert runtime.approval.calls == []
    assert runtime.transport.submits == runtime.transport.readbacks == []


@pytest.mark.parametrize("change", [
    {"amount_minor": 999}, {"currency": "JPY"}, {"category": "5412"}, {"order_ref": "order:2"},
    {"merchant_origin": "https://alternate.example"}, {"nonce": "nonce:2"},
    {"token_ref": "vault:other"}, {"network": CardNetwork.MASTERCARD}, {"exp": NOW + 110},
    {"environment": "prod"},
])
def test_approval_binds_every_payment_field(runtime, change):
    original = intent()
    with pytest.raises(UserTakeoverRequired):
        runtime.gateway.pay(intent(**change), "key:1", access=runtime.approve_payment(original))
    assert runtime.transport.submits == []


def test_signed_native_approval_expiry_principal_action_and_idempotency_binding(runtime):
    order = intent()
    approval = runtime.approve_payment(order)
    for key, evidence in [
        ("key:2", approval),
        ("key:1", replace(approval, principal="bob")),
        ("key:1", replace(approval, signed_approval=b"unparseable")),
        ("key:1", runtime.approve_order("reconcile")),
        ("key:1", runtime.approve_payment(order, exp=NOW)),
    ]:
        with pytest.raises(UserTakeoverRequired):
            runtime.gateway.pay(order, key, access=evidence)
    with pytest.raises(UserTakeoverRequired):
        runtime.pay(intent(exp=NOW))
    assert runtime.transport.submits == []


def test_gateway_does_not_infer_provider_availability_or_success(runtime):
    for changes, code in [
        ({"visa": None}, "WAIT_VISA_SANDBOX_CONFIG"),
        ({"transport": None}, "WAIT_PAYMENT_TRANSPORT"),
    ]:
        runtime.gateway = runtime.make(**changes)
        with pytest.raises(PaymentGatewayError, match=code):
            runtime.pay()
    assert runtime.journal.accounts["alice"].payments == {}
    assert runtime.transport.submits == []


def test_network_environment_change_cannot_dispatch_or_reconcile(runtime):
    with pytest.raises(PaymentGatewayError, match="PAYMENT_NETWORK_ENVIRONMENT_MISMATCH"):
        runtime.pay(intent(environment="prod"))
    runtime.transport.on_submit = lambda payment: None
    original = runtime.pay()
    runtime.gateway = runtime.make(visa=VisaVicAdapter(replace(VISA_CONFIG, environment="prod"), runtime.security))
    with pytest.raises(PaymentGatewayError, match="PAYMENT_NETWORK_ENVIRONMENT_MISMATCH"):
        runtime.gateway.reconcile("order:1", access=runtime.approve_order("reconcile"))
    assert not runtime.transport.readbacks
    assert runtime.pay() == original


def test_approval_expiring_during_provider_preparation_prevents_reservation(runtime):
    def slow_vault(config):
        runtime.now += 2
        return True

    runtime.security.credentials_available = slow_vault
    order = intent()
    approval = runtime.approve_payment(order, exp=NOW + 1)
    with pytest.raises(UserTakeoverRequired):
        runtime.gateway.pay(order, "key:1", access=approval)
    assert runtime.journal.accounts["alice"].payments == {}
    assert runtime.transport.submits == []


def test_approval_expiring_during_commit_prevents_dispatch(runtime):
    def finish_commit():
        runtime.now = NOW + 2

    runtime.journal.after_reservation_commit = finish_commit
    order = intent()
    with pytest.raises(UserTakeoverRequired):
        runtime.gateway.pay(order, "key:1", access=runtime.approve_payment(order, exp=NOW + 1))
    reserved = runtime.journal.accounts["alice"].payments["order:1"]
    assert reserved.status is PaymentStatus.UNKNOWN
    assert runtime.pay() == reserved
    assert runtime.transport.submits == []


@pytest.mark.parametrize("changes, code", [
    ({"merchant_origin": "https://shop.example.evil.test"}, "MERCHANT_NOT_ALLOWLISTED"),
    ({"category": "7995"}, "RESTRICTED_MCC"),
    ({"amount_minor": 2001}, "PER_TRANSACTION_LIMIT_EXCEEDED"),
    ({"currency": "CNY"}, "PER_TRANSACTION_LIMIT_EXCEEDED"),
])
def test_policy_fence_runs_before_dispatch(runtime, changes, code):
    with pytest.raises(PaymentGatewayError, match=code):
        runtime.pay(intent(**changes))
    assert runtime.journal.accounts["alice"].payments == {}
    assert runtime.transport.submits == []


@pytest.mark.parametrize("record", [
    None, token(CardNetwork.MASTERCARD), token(status=TokenStatus.PROVISIONING),
    token(status=TokenStatus.SUSPENDED), token(status=TokenStatus.REVOKED),
    token(status=TokenStatus.EXPIRED), token(exp_year=2025),
    token(token_ref="vault:different"),
])
def test_gateway_checks_token_state_principal_and_network(runtime, record):
    runtime.journal.accounts["alice"].tokens["vault:tok"] = record
    with pytest.raises(PaymentGatewayError, match="PAYMENT_TOKEN_UNAVAILABLE"):
        runtime.pay()
    assert runtime.transport.submits == []


def test_daily_and_monthly_caps_count_unknown_and_settled(runtime):
    runtime.transport.on_submit = lambda payment: None
    first = runtime.pay(intent(amount_minor=2000))
    assert first.status is PaymentStatus.UNKNOWN
    runtime.transport.on_submit = runtime.transport.observe
    second = runtime.pay(intent(order_ref="order:2", nonce="nonce:2"), "key:2")
    assert second.status is PaymentStatus.SUCCEEDED
    with pytest.raises(PaymentGatewayError, match="DAILY_LIMIT_EXCEEDED"):
        runtime.pay(intent(order_ref="order:3", nonce="nonce:3", amount_minor=1), "key:3")
    runtime.now += 86400
    third = intent(order_ref="order:3", nonce="nonce:3", amount_minor=2000, exp=runtime.now + 100)
    approval = runtime.approve_payment(third, "key:3", exp=runtime.now + 100)
    assert runtime.gateway.pay(third, "key:3", access=approval).status is PaymentStatus.SUCCEEDED
    with pytest.raises(PaymentGatewayError, match="MONTHLY_LIMIT_EXCEEDED"):
        fourth = replace(third, order_ref="order:4", nonce="nonce:4", amount_minor=1)
        runtime.gateway.pay(fourth, "key:4", access=runtime.approve_payment(fourth, "key:4", exp=runtime.now + 100))
    runtime.now = int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())
    january = replace(fourth, exp=runtime.now + 100)
    result = runtime.gateway.pay(january, "key:4", access=runtime.approve_payment(january, "key:4", exp=january.exp))
    assert result.status is PaymentStatus.SUCCEEDED


def test_currency_and_user_spend_counters_are_isolated(runtime):
    runtime.pay(intent(amount_minor=2000))
    runtime.pay(intent(order_ref="order:2", nonce="nonce:2", amount_minor=1000), "key:2")
    jpy = runtime.pay(intent(order_ref="order:3", nonce="nonce:3", currency="JPY", amount_minor=2000), "key:3")
    assert jpy.status is PaymentStatus.SUCCEEDED
    with pytest.raises(PaymentGatewayError, match="PAYMENT_TOKEN_UNAVAILABLE"):
        runtime.gateway.pay(intent(), "key:1", access=runtime.approve_payment(intent(), principal="bob"))
    runtime.journal.accounts["bob"].tokens["vault:tok"] = token()
    result = runtime.gateway.pay(intent(), "key:1", access=runtime.approve_payment(intent(), principal="bob"))
    assert result.status is PaymentStatus.SUCCEEDED
    assert result.effect_ref != runtime.journal.accounts["alice"].payments["order:1"].effect_ref


def test_reservation_precedes_submit_and_recovers_unknown_on_gateway_recreate(runtime):
    at_dispatch = []

    def lose_ack(payment):
        at_dispatch.append((runtime.journal.in_transaction.active,
                            runtime.journal.accounts["alice"].get_payment("order:1")))
        raise TimeoutError("network ACK lost")

    runtime.transport.on_submit = lose_ack
    unknown = runtime.pay()
    assert unknown.status is PaymentStatus.UNKNOWN
    assert at_dispatch == [(False, unknown)]
    runtime.gateway = runtime.make()
    runtime.security.has_credentials = False
    assert runtime.pay() == unknown
    for changed_intent, changed_key in [(intent(), "new-key"), (intent(amount_minor=42), "key:1")]:
        with pytest.raises(PaymentGatewayError, match="UNKNOWN_RECONCILIATION_REQUIRED_NEVER_DOUBLE_CHARGE"):
            runtime.pay(changed_intent, changed_key)
    runtime.security.has_credentials = True
    approval = runtime.approve_order("reconcile")
    assert runtime.gateway.reconcile("order:1", access=approval) == unknown
    runtime.transport.on_readback = runtime.transport.observe
    confirmed = runtime.gateway.reconcile("order:1", access=approval)
    assert confirmed.status is PaymentStatus.SUCCEEDED
    assert confirmed.effect_ref == unknown.effect_ref
    assert confirmed.provider_ref == "provider:txn"
    assert runtime.gateway.reconcile("order:1", access=approval) == confirmed
    assert runtime.pay() == confirmed
    assert len(runtime.transport.submits) == 1
    assert len(runtime.transport.readbacks) == 2


def test_reservation_commit_failure_has_no_payment_effect(runtime):
    runtime.journal.fail_reservation_commit = True
    with pytest.raises(OSError, match="fixture commit failed"):
        runtime.pay()
    assert runtime.journal.accounts["alice"].payments == {}
    assert runtime.transport.submits == []
    runtime.journal.fail_reservation_commit = False
    assert runtime.pay().status is PaymentStatus.SUCCEEDED


def test_competing_payments_see_same_reserved_effect_and_caps(runtime):
    entered = threading.Event()
    release = threading.Event()
    receipts = []
    errors = []

    def submit(payment):
        entered.set()
        assert release.wait(5)
        return runtime.transport.observe(payment)

    def pay_first():
        try:
            receipts.append(runtime.pay(intent(amount_minor=2000)))
        except BaseException as error:
            errors.append(error)

    runtime.transport.on_submit = submit
    thread = threading.Thread(target=pay_first, daemon=True)
    thread.start()
    try:
        assert entered.wait(5)
        replay = runtime.pay(intent(amount_minor=2000))
        assert replay.status is PaymentStatus.UNKNOWN
        with pytest.raises(PaymentGatewayError, match="DAILY_LIMIT_EXCEEDED"):
            runtime.pay(intent(order_ref="order:2", nonce="nonce:2", amount_minor=1001), "key:2")
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == []
    assert len(receipts) == 1
    assert receipts[0].effect_ref == replay.effect_ref
    assert receipts[0].status is PaymentStatus.SUCCEEDED
    assert len(runtime.transport.submits) == 1


@pytest.mark.parametrize("result", [
    None, {"status": "SUCCEEDED"}, ProviderObservation("unrelated", PaymentStatus.SUCCEEDED, "provider:txn"),
    ProviderObservation("substitute", PaymentStatus.SUCCEEDED, None),
    ProviderObservation("substitute", "SUCCEEDED", "provider:txn"),
    ProviderObservation("substitute", PaymentStatus.SUCCEEDED, "4111111111111111"),
    ProviderObservation("substitute", PaymentStatus.UNKNOWN, "provider:txn"),
])
def test_ambiguous_or_malformed_provider_observation_never_succeeds(runtime, result):
    def observe(payment):
        if isinstance(result, ProviderObservation) and result.effect_ref == "substitute":
            return replace(result, effect_ref=payment.effect_ref, amount_minor=payment.intent.amount_minor,
                           currency=payment.intent.currency, merchant_origin=payment.intent.merchant_origin)
        return result

    runtime.transport.on_submit = observe
    payment = runtime.pay()
    assert payment.status is PaymentStatus.UNKNOWN
    assert payment.provider_ref is None


@pytest.mark.parametrize("changes", [
    {"amount_minor": 1001}, {"amount_minor": 1000.0}, {"currency": "JPY"},
    {"merchant_origin": "https://alternate.example"},
])
def test_provider_observations_must_match_the_payment_scope(runtime, changes):
    runtime.transport.on_submit = lambda payment: replace(runtime.transport.observe(payment), **changes)
    assert runtime.pay().status is PaymentStatus.UNKNOWN


def test_decline_frees_spend_but_burns_idempotency_key_and_nonce(runtime):
    runtime.transport.on_submit = lambda payment: runtime.transport.observe(payment, status=PaymentStatus.DECLINED)
    first = runtime.pay(intent(amount_minor=2000))
    assert first.status is PaymentStatus.DECLINED
    with pytest.raises(PaymentGatewayError, match="IDEMPOTENCY_KEY_CONFLICT"):
        runtime.pay(intent(order_ref="order:2", nonce="nonce:2"), "key:1")
    with pytest.raises(PaymentGatewayError, match="PAYMENT_NONCE_REPLAY"):
        runtime.pay(intent(order_ref="order:2"), "key:2")
    with pytest.raises(PaymentGatewayError, match="PAYMENT_ORDER_CONFLICT"):
        runtime.pay(intent(amount_minor=100), "new-key")
    runtime.transport.on_submit = runtime.transport.observe
    assert runtime.pay(intent(order_ref="order:2", nonce="nonce:2", amount_minor=2000), "key:2").status is PaymentStatus.SUCCEEDED


def test_dispute_evidence_bound_to_settled_mastercard_payment_and_exact_principal(runtime):
    order = intent(network=CardNetwork.MASTERCARD)
    runtime.journal.accounts["alice"].tokens["vault:tok"] = token(CardNetwork.MASTERCARD)
    runtime.security.verified_claims = build_verifiable_intent_claims(order)
    payment_approval = runtime.approve_payment(order)
    dispute_approval = runtime.approve_order("dispute")
    with pytest.raises(UserTakeoverRequired):
        runtime.gateway.pay(order, "key:1", access=payment_approval)
    assert runtime.transport.submits == []
    vi = b"issuer-verified-fixture"
    payment = runtime.gateway.pay(order, "key:1", access=payment_approval, verifiable_intent=vi)
    assert payment.status is PaymentStatus.SUCCEEDED
    assert runtime.transport.submits[0][3] == {
        "signed_approval": payment_approval.signed_approval,
        "verifiable_intent": vi,
        "authorized_until": order.exp,
    }
    with pytest.raises(PaymentGatewayError, match="PAYMENT_NOT_FOUND"):
        runtime.gateway.open_dispute("order:1", access=runtime.approve_order("dispute", principal="bob"))
    with pytest.raises(UserTakeoverRequired):
        runtime.gateway.open_dispute("order:1", access=runtime.approve_order("reconcile"))
    dispute = runtime.gateway.open_dispute("order:1", access=dispute_approval)
    assert dispute == DisputeRecord(
        order_ref="order:1", effect_ref=payment.effect_ref, network=CardNetwork.MASTERCARD,
        provider_ref="provider:txn", approval_sha256=hashlib.sha256(payment_approval.signed_approval).hexdigest(),
        verifiable_intent_sha256=hashlib.sha256(vi).hexdigest(),
        dispute_approval_sha256=hashlib.sha256(dispute_approval.signed_approval).hexdigest(), opened_at=NOW,
    )
    assert runtime.make().open_dispute("order:1", access=dispute_approval) == dispute
    assert len(runtime.transport.submits) == 1
    assert runtime.transport.readbacks == []


def test_unknown_payment_cannot_create_dispute(runtime):
    runtime.transport.on_submit = lambda payment: None
    assert runtime.pay().status is PaymentStatus.UNKNOWN
    with pytest.raises(PaymentGatewayError, match="PAYMENT_NOT_DISPUTABLE"):
        runtime.gateway.open_dispute("order:1", access=runtime.approve_order("dispute"))
    assert runtime.journal.accounts["alice"].disputes == {}
