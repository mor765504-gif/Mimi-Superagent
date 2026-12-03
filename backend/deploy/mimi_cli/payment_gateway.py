"""Private payment runtime contracts for Visa VIC and Mastercard Agent Pay.

Construct this gateway in the isolated payment process. Ports belong to trusted
host code: native approval verification, environment-scoped key custody, network
transport and the Core-owned journal. This module registers no route, MCP tool,
credential fallback or transport. Provider endpoints are operator-provisioned.
"""
from __future__ import annotations

import base64
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timezone
from enum import Enum
import hashlib
import hmac
import json
import re
import secrets
import ssl
import time
from types import MappingProxyType
from typing import Callable, Mapping, Protocol
from urllib.parse import SplitResult, parse_qsl, quote, urlencode, urlsplit

from deploy.mimi_cli.payment_sandbox import (
    MGRSE3G12Violation,
    SensitiveDataLeakageError,
    contains_sensitive_payment_fields,
)


# SIX, ISO 4217 List One, published 2026-09-17. None represents N.A.
# https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml
_CURRENCY_GROUPS = {
    0: "BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX UYI VND VUV XAF XOF XPF",
    2: """
        AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BMD BND BOB BOV BRL BSD
        BTN BWP BYN BZD CAD CDF CHE CHF CHW CNY COP COU CRC CUP CVE CZK DKK DOP
        DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GTQ GYD HKD HNL HTG HUF
        IDR ILS INR IRR JMD KES KGS KHR KPW KYD KZT LAK LBP LKR LRD LSL MAD MDL
        MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR
        NZD PAB PEN PGK PHP PKR PLN QAR RON RSD RUB SAR SBD SCR SDG SEK SGD SHP
        SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TOP TRY TTD TWD TZS UAH USD
        USN UYU UZS VED VES WST XAD XCD XCG YER ZAR ZMW ZWG
    """,
    3: "BHD IQD JOD KWD LYD OMR TND",
    4: "CLF UYW",
    None: "XAG XAU XBA XBB XBC XBD XDR XPD XPT XSU XTS XUA XXX",
}
ISO_4217_MINOR_UNITS: Mapping[str, int | None] = MappingProxyType({
    code: places for places, codes in _CURRENCY_GROUPS.items() for code in codes.split()
})


class PaymentGatewayError(RuntimeError):
    def __init__(self, code: str, status_code: int = 400):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


class UserTakeoverRequired(MGRSE3G12Violation):
    status_code = 403

    def __init__(self):
        super().__init__(self.code)


class CardNetwork(str, Enum):
    VISA = "visa"
    MASTERCARD = "mastercard"


class TokenStatus(str, Enum):
    PROVISIONING = "PROVISIONING"
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


_TOKEN_TRANSITIONS = {
    TokenStatus.PROVISIONING: {TokenStatus.ACTIVE, TokenStatus.REVOKED, TokenStatus.EXPIRED},
    TokenStatus.ACTIVE: {TokenStatus.SUSPENDED, TokenStatus.REVOKED, TokenStatus.EXPIRED},
    TokenStatus.SUSPENDED: {TokenStatus.ACTIVE, TokenStatus.REVOKED, TokenStatus.EXPIRED},
    TokenStatus.REVOKED: set(),
    TokenStatus.EXPIRED: set(),
}


def _opaque_ref(value: object) -> bool:
    return (
        type(value) is str
        and re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", value) is not None
        and re.search(r"[0-9]{12}", value) is None
        and not contains_sensitive_payment_fields(value)
    )


@dataclass(frozen=True)
class NetworkTokenRecord:
    token_ref: str
    network: CardNetwork
    last4: str
    exp_month: int
    exp_year: int
    status: TokenStatus = TokenStatus.PROVISIONING

    def __post_init__(self):
        if not _opaque_ref(self.token_ref) or self.token_ref.isdecimal() or (
            type(self.last4) is not str or not re.fullmatch(r"[0-9]{4}", self.last4)
        ):
            raise SensitiveDataLeakageError("Only an opaque token reference and four digits are allowed")
        if (type(self.exp_month) is not int or not 1 <= self.exp_month <= 12
                or type(self.exp_year) is not int or not 2000 <= self.exp_year <= 9999):
            raise PaymentGatewayError("INVALID_TOKEN_EXPIRY")
        object.__setattr__(self, "network", CardNetwork(self.network))
        object.__setattr__(self, "status", TokenStatus(self.status))

    @classmethod
    def from_record(cls, data: Mapping[str, object]) -> NetworkTokenRecord:
        if data.keys() != {item.name for item in fields(cls)}:
            raise SensitiveDataLeakageError("Token record fields must match the persistence schema")
        return cls(**data)

    def to_record(self) -> dict[str, str | int]:
        return {
            "token_ref": self.token_ref, "network": self.network.value, "last4": self.last4,
            "exp_month": self.exp_month, "exp_year": self.exp_year, "status": self.status.value,
        }

    def transition(self, status: TokenStatus) -> NetworkTokenRecord:
        """Apply an authenticated issuer event. Repeated events are idempotent."""
        status = TokenStatus(status)
        if status != self.status and status not in _TOKEN_TRANSITIONS[self.status]:
            raise PaymentGatewayError("INVALID_TOKEN_TRANSITION", 409)
        return replace(self, status=status)

    def expired_at(self, at: datetime) -> bool:
        return (at.year, at.month) > (self.exp_year, self.exp_month)

    def usable_at(self, at: datetime) -> bool:
        return self.status is TokenStatus.ACTIVE and not self.expired_at(at)


def _https_url(url: str) -> SplitResult:
    try:
        if type(url) is not str or re.search(r"[^!-~]|[\\#]", url):
            raise ValueError
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.username is not None
                or parts.netloc.endswith(":") or not 0 < (parts.port or 443) <= 65535
                or parts.port == 0 or len(host) > 253
                or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                           for label in host.split("."))):
            raise ValueError
        return parts
    except ValueError:
        raise PaymentGatewayError("INVALID_HTTPS_ENDPOINT") from None


def _origin(parts: SplitResult) -> str:
    port = f":{parts.port}" if parts.port not in (None, 443) else ""
    return f"https://{parts.hostname}{port}"


def _merchant_origin(url: str) -> str:
    parts = _https_url(url)
    if parts.path not in ("", "/") or "?" in url or "." not in parts.hostname:
        raise PaymentGatewayError("INVALID_MERCHANT_ORIGIN")
    return _origin(parts)


def _official_url(url: str, domain: str) -> SplitResult:
    parts = _https_url(url)
    if parts.port not in (None, 443) or not parts.hostname.endswith("." + domain):
        raise PaymentGatewayError("PAYMENT_NETWORK_DESTINATION_FORBIDDEN", 403)
    return parts


def _json(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True)
class VisaVicConfig:
    TRID: str | None = field(default=None, repr=False)
    external_app_id: str | None = field(default=None, repr=False)
    bid: str | None = field(default=None, repr=False)
    vars_agent_id: str | None = field(default=None, repr=False)
    mtls_cert_ref: str | None = field(default=None, repr=False)
    mle_key_ref: str | None = field(default=None, repr=False)
    x_pay_key_ref: str | None = field(default=None, repr=False)
    environment: str = "sandbox"

    def __post_init__(self):
        if self.environment not in ("sandbox", "cte", "prod"):
            raise PaymentGatewayError("INVALID_VISA_ENVIRONMENT")


@dataclass(frozen=True)
class MastercardAgentPayConfig:
    consumer_key: str | None = field(default=None, repr=False)
    oauth1a_signing_key_ref: str | None = field(default=None, repr=False)
    jwe_encryption_key_ref: str | None = field(default=None, repr=False)
    agent_registry_id: str | None = field(default=None, repr=False)
    environment: str = "sandbox"

    def __post_init__(self):
        if self.environment not in ("sandbox", "prod"):
            raise PaymentGatewayError("INVALID_MASTERCARD_ENVIRONMENT")


def _configured(config: VisaVicConfig | MastercardAgentPayConfig) -> bool:
    return all(type(value) is str and bool(value.strip()) and value.strip() == value
               for value in vars(config).values())


class VisaSecurity(Protocol):
    """Private vault and certification authorities, scoped to this exact config."""

    def credentials_available(self, config: VisaVicConfig) -> bool: ...
    def environment_approved(self, config: VisaVicConfig) -> bool:
        """Verify CTE admission for CTE and completed certification for production."""
        ...

    def mtls_context(self, config: VisaVicConfig) -> ssl.SSLContext:
        """Load the assigned client certificate and private key into a TLS context."""
        ...

    def x_pay_credentials(self, config: VisaVicConfig) -> tuple[str, bytes]: ...
    def encrypt_mle(self, config: VisaVicConfig, plaintext: bytes) -> str:
        """Encrypt to the Visa MLE key and return compact JWE."""
        ...


class MastercardSecurity(Protocol):
    """Environment-scoped vault, Agent Registry and official VI trust authorities."""

    def credentials_available(self, config: MastercardAgentPayConfig) -> bool: ...
    def kya_verified(self, config: MastercardAgentPayConfig) -> bool: ...
    def encrypt_jwe(self, config: MastercardAgentPayConfig, plaintext: bytes) -> str: ...
    def sign_oauth1_rsa_sha256(self, config: MastercardAgentPayConfig, signature_base: bytes) -> bytes:
        """Use the configured key with RSASSA-PKCS1-v1_5 and SHA-256."""
        ...

    def verified_payment_claims(
        self, config: MastercardAgentPayConfig, presentation: bytes,
        *, principal: str, token_ref: str, now: int,
    ) -> Mapping[str, object]:
        """Verify the issuer/user SD-JWT chain, holder, key binding, audience and
        disclosures for this principal and token. Map the verified immediate
        payment mandate to the gateway claim names. Raise on invalid proof.
        """
        ...


@dataclass(frozen=True)
class NetworkEnvelope:
    method: str
    url: str = field(repr=False)
    headers: Mapping[str, str] = field(repr=False)
    body: bytes = field(repr=False)
    tls_context: ssl.SSLContext | None = field(default=None, repr=False, compare=False)


def _encrypted_body(jwe: str, field_name: str, encryption: str, *, visa_mle: bool = False) -> bytes:
    if type(jwe) is not str or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){4}", jwe):
        raise PaymentGatewayError("NETWORK_JWE_REQUIRED", 503)
    encoded = jwe.split(".", 1)[0]
    try:
        header = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if (type(header) is dict and header.get("alg") == "RSA-OAEP-256"
                and header.get("enc") == encryption and isinstance(header.get("kid"), str)
                and header["kid"].strip() and "crit" not in header
                and (not visa_mle or type(header.get("iat")) is int and header["iat"] > 0)):
            return _json({field_name: jwe})
    except (ValueError, TypeError):
        pass
    raise PaymentGatewayError("NETWORK_JWE_PROFILE_MISMATCH", 503)


def _safe_payload(payload: Mapping[str, object]) -> bytes:
    # The trusted adapter caller supplies endpoint-specific schemas. Reject raw
    # payment secrets before asking the private key port to encrypt a payload.
    if contains_sensitive_payment_fields(dict(payload)):
        raise SensitiveDataLeakageError("Use network token references in payment requests")
    return _json(dict(payload))


class VisaAgentMcpClient(Protocol):
    def request(
        self, config: VisaVicConfig, endpoint: str, method: str, params: Mapping[str, str],
    ) -> Mapping[str, object]:
        """Issue an authenticated request through the initialized Streamable HTTP
        session. Verify TLS and refuse redirects. Return the JSON-RPC result.
        """
        ...


class VisaVicAdapter:
    network = CardNetwork.VISA
    _rest_hosts = {
        "sandbox": "sandbox.api.visa.com", "cte": "cert.api.visa.com", "prod": "api.visa.com",
    }

    def __init__(self, config: VisaVicConfig, security: VisaSecurity | None = None):
        self.config = config
        self._security = security

    def require_ready(self) -> VisaSecurity:
        security = self._security
        if security is None or not _configured(self.config):
            raise PaymentGatewayError("WAIT_VISA_SANDBOX_CONFIG", 503)
        if self.config.environment != "sandbox" and security.environment_approved(self.config) is not True:
            raise PaymentGatewayError("WAIT_VISA_CTE_APPROVAL", 503)
        if security.credentials_available(self.config) is not True:
            raise PaymentGatewayError("WAIT_VISA_SANDBOX_CONFIG", 503)
        return security

    def build_request(
        self, url: str, payload: Mapping[str, object], *, now: int | None = None,
    ) -> NetworkEnvelope:
        """Build a POST to a configured Visa REST resource using Visa MLE."""
        parts = _official_url(url, "visa.com")
        security = self.require_ready()
        if parts.hostname != self._rest_hosts[self.config.environment]:
            raise PaymentGatewayError("VISA_ENDPOINT_ENVIRONMENT_MISMATCH", 403)
        context = security.mtls_context(self.config)
        api_key, secret = security.x_pay_credentials(self.config)
        if (not isinstance(context, ssl.SSLContext) or not context.check_hostname
                or context.verify_mode != ssl.CERT_REQUIRED
                or type(api_key) is not str or not api_key.strip()
                or type(secret) is not bytes or not secret):
            raise PaymentGatewayError("WAIT_VISA_SANDBOX_CONFIG", 503)
        context_path, _, resource = parts.path.lstrip("/").partition("/")
        if not resource:
            raise PaymentGatewayError("VISA_RESOURCE_PATH_REQUIRED")
        if context_path in {"vts", "vtis"}:
            resource = parts.path.lstrip("/")
        query_pairs = parse_qsl(parts.query, keep_blank_values=True, errors="strict")
        if any(key.lower() == "apikey" for key, _ in query_pairs):
            raise PaymentGatewayError("VISA_API_KEY_MUST_COME_FROM_VAULT")
        query = urlencode(sorted([*query_pairs, ("apikey", api_key)]))
        body = _encrypted_body(
            security.encrypt_mle(self.config, _safe_payload(payload)), "encData", "A128GCM", visa_mle=True,
        )
        timestamp = int(time.time()) if now is None else now
        message = f"{timestamp}{resource}{query}".encode() + body
        digest = hmac.new(secret, message, hashlib.sha256).hexdigest()
        return NetworkEnvelope(
            "POST", f"{_origin(parts)}{parts.path}?{query}",
            MappingProxyType({"Content-Type": "application/json", "X-PAY-TOKEN": f"xv2:{timestamp}:{digest}"}),
            body, context,
        )

    def _list_tools(self, endpoint: str, client: VisaAgentMcpClient) -> tuple[Mapping[str, object], ...]:
        _official_url(endpoint, "visa.com")
        self.require_ready()
        tools = []
        names: set[str] = set()
        cursors: set[str] = set()
        params: dict[str, str] = {}
        for _ in range(100):
            try:
                result = client.request(self.config, endpoint, "tools/list", params)
            except Exception:
                raise PaymentGatewayError("VISA_MCP_REQUEST_FAILED", 502) from None
            if not isinstance(result, Mapping) or not isinstance(result.get("tools"), list):
                raise PaymentGatewayError("INVALID_VISA_TOOLS_RESPONSE", 502)
            for tool in result["tools"]:
                name = tool.get("name") if isinstance(tool, Mapping) else None
                if (type(name) is not str or not name.strip() or name in names
                        or not isinstance(tool.get("inputSchema"), Mapping)):
                    raise PaymentGatewayError("INVALID_VISA_TOOLS_RESPONSE", 502)
                names.add(name)
                tools.append(tool)
            if "nextCursor" not in result:
                return tuple(tools)
            cursor = result["nextCursor"]
            if type(cursor) is not str or not cursor or cursor in cursors:
                break
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise PaymentGatewayError("INVALID_VISA_TOOLS_PAGINATION", 502)


class MDESOperation(str, Enum):
    PROVISION = "provision"
    SUSPEND = "suspend"
    RESUME = "resume"
    REVOKE = "revoke"
    GENERATE_CREDENTIAL = "generate_credential"


class MDESCryptogram(str, Enum):
    DSRP = "DSRP"
    DTVC = "DTVC"


@dataclass(frozen=True)
class PaymentIntent:
    order_ref: str
    token_ref: str
    network: CardNetwork
    amount_minor: int
    currency: str
    merchant_origin: str
    category: str
    exp: int
    nonce: str
    environment: str = "sandbox"

    def __post_init__(self):
        if not all(_opaque_ref(ref) for ref in (self.order_ref, self.token_ref, self.nonce)):
            raise PaymentGatewayError("INVALID_PAYMENT_REFERENCE")
        if type(self.amount_minor) is not int or self.amount_minor <= 0:
            raise PaymentGatewayError("INVALID_MINOR_AMOUNT")
        if type(self.currency) is not str or ISO_4217_MINOR_UNITS.get(self.currency) is None:
            raise PaymentGatewayError("UNSUPPORTED_CURRENCY")
        if type(self.category) is not str or not re.fullmatch(r"[0-9]{4}", self.category):
            raise PaymentGatewayError("INVALID_MCC")
        if type(self.exp) is not int or self.exp <= 0:
            raise PaymentGatewayError("INVALID_PAYMENT_EXPIRY")
        network = CardNetwork(self.network)
        if self.environment not in ("sandbox", "prod") and (network, self.environment) != (CardNetwork.VISA, "cte"):
            raise PaymentGatewayError("INVALID_PAYMENT_ENVIRONMENT")
        object.__setattr__(self, "network", network)
        object.__setattr__(self, "merchant_origin", _merchant_origin(self.merchant_origin))


def build_verifiable_intent_claims(intent: PaymentIntent) -> dict[str, int | str]:
    """Gateway claims for a selectively disclosed immediate payment mandate."""
    return {
        "amount_minor": intent.amount_minor, "currency": intent.currency,
        "merchant_origin": intent.merchant_origin, "category": intent.category,
        "exp": intent.exp, "nonce": intent.nonce,
    }


class MastercardAgentPayAdapter:
    network = CardNetwork.MASTERCARD

    def __init__(self, config: MastercardAgentPayConfig, security: MastercardSecurity | None = None):
        self.config = config
        self._security = security

    def require_ready(self) -> MastercardSecurity:
        security = self._security
        if (security is None or not _configured(self.config)
                or security.credentials_available(self.config) is not True):
            raise PaymentGatewayError("WAIT_MASTERCARD_SANDBOX_CONFIG", 503)
        if security.kya_verified(self.config) is not True:
            raise PaymentGatewayError("WAIT_MASTERCARD_KYA_APPROVAL", 503)
        return security

    def verify_verifiable_intent(
        self, presentation: bytes | None, intent: PaymentIntent, *, principal: str, now: int,
    ) -> None:
        if (intent.network is not self.network or intent.environment != self.config.environment
                or not _opaque_ref(principal)
                or type(presentation) is not bytes or not presentation or intent.exp <= now):
            raise UserTakeoverRequired()
        security = self.require_ready()
        try:
            actual = security.verified_payment_claims(
                self.config, presentation, principal=principal, token_ref=intent.token_ref, now=now,
            )
            if isinstance(actual, Mapping) and _json(dict(actual)) == _json(build_verifiable_intent_claims(intent)):
                return
        except Exception:
            pass  # A verifier outage or invalid proof grants no authority.
        raise UserTakeoverRequired()

    def build_request(
        self, url: str, payload: Mapping[str, object], *, now: int | None = None,
    ) -> NetworkEnvelope:
        """Build an encrypted JSON POST, signing the exact transmitted body."""
        parts = _official_url(url, "mastercard.com")
        security = self.require_ready()
        query = parse_qsl(parts.query, keep_blank_values=True, errors="strict")
        if any(key.lower().startswith("oauth_") for key, _ in query):
            raise PaymentGatewayError("MASTERCARD_OAUTH_QUERY_FORBIDDEN")
        target = _origin(parts) + (parts.path or "/")
        body = _encrypted_body(
            security.encrypt_jwe(self.config, _safe_payload(payload)), "encryptedData", "A256GCM",
        )
        parameters = {
            "oauth_body_hash": base64.b64encode(hashlib.sha256(body).digest()).decode("ascii"),
            "oauth_consumer_key": self.config.consumer_key,
            "oauth_nonce": secrets.token_hex(16),
            "oauth_signature_method": "RSA-SHA256",
            "oauth_timestamp": str(int(time.time()) if now is None else now),
            "oauth_version": "1.0",
        }
        encoded = sorted((quote(key, safe=""), quote(value, safe=""))
                         for key, value in [*query, *parameters.items()])
        normalized = "&".join(f"{key}={value}" for key, value in encoded)
        signature_base = "&".join(("POST", quote(target, safe=""), quote(normalized, safe="")))
        signature = security.sign_oauth1_rsa_sha256(self.config, signature_base.encode("ascii"))
        if type(signature) is not bytes or not signature:
            raise PaymentGatewayError("MASTERCARD_OAUTH_SIGNATURE_REQUIRED", 503)
        parameters["oauth_signature"] = base64.b64encode(signature).decode("ascii")
        authorization = "OAuth " + ", ".join(
            f'{key}="{quote(value, safe="")}"' for key, value in sorted(parameters.items())
        )
        return NetworkEnvelope(
            "POST", target + ("?" + parts.query if parts.query else ""),
            MappingProxyType({"Content-Type": "application/json", "Authorization": authorization}),
            body,
        )

    def build_mdes_request(
        self, endpoint: str, operation: MDESOperation, token: NetworkTokenRecord,
        *, cryptogram: MDESCryptogram | None = None, now: int | None = None,
    ) -> NetworkEnvelope:
        """Prepare an MDES command for a provisioned endpoint. Apply issuer
        lifecycle changes only when an authenticated network event confirms them.
        """
        operation = MDESOperation(operation)
        timestamp = int(time.time()) if now is None else now
        at = datetime.fromtimestamp(timestamp, timezone.utc)
        if token.network is not self.network or token.status in {TokenStatus.REVOKED, TokenStatus.EXPIRED}:
            raise PaymentGatewayError("MDES_TOKEN_UNAVAILABLE", 409)
        expected = {
            MDESOperation.PROVISION: TokenStatus.PROVISIONING,
            MDESOperation.SUSPEND: TokenStatus.ACTIVE,
            MDESOperation.RESUME: TokenStatus.SUSPENDED,
            MDESOperation.GENERATE_CREDENTIAL: TokenStatus.ACTIVE,
        }.get(operation)
        if expected is not None and (token.status != expected or token.expired_at(at)):
            raise PaymentGatewayError("INVALID_MDES_TOKEN_STATE", 409)
        payload = {"tokenUniqueReference": token.token_ref}
        if operation is MDESOperation.GENERATE_CREDENTIAL:
            payload["cryptogramType"] = MDESCryptogram(cryptogram).value
        elif cryptogram is not None:
            raise PaymentGatewayError("MDES_CRYPTOGRAM_OPERATION_MISMATCH")
        return self.build_request(endpoint, payload, now=timestamp)


@dataclass(frozen=True)
class SpendLimits:
    per_transaction: int
    daily: int
    monthly: int

    def __post_init__(self):
        limits = (self.per_transaction, self.daily, self.monthly)
        if any(type(limit) is not int or limit < 0 for limit in limits):
            raise PaymentGatewayError("INVALID_SPEND_LIMITS")


@dataclass(frozen=True)
class PaymentPolicy:
    merchant_allowlist: frozenset[str]
    restricted_mccs: frozenset[str]
    limits: Mapping[str, SpendLimits]

    def __post_init__(self):
        if any(type(mcc) is not str or not re.fullmatch(r"[0-9]{4}", mcc) for mcc in self.restricted_mccs):
            raise PaymentGatewayError("INVALID_MCC")
        if any(ISO_4217_MINOR_UNITS.get(code) is None or type(limit) is not SpendLimits
               for code, limit in self.limits.items()):
            raise PaymentGatewayError("INVALID_CURRENCY_LIMITS")
        object.__setattr__(self, "merchant_allowlist", frozenset(map(_merchant_origin, self.merchant_allowlist)))
        object.__setattr__(self, "restricted_mccs", frozenset(self.restricted_mccs))
        object.__setattr__(self, "limits", MappingProxyType(dict(self.limits)))

    def check(self, intent: PaymentIntent, journal: PaymentAccountJournal, at: datetime) -> None:
        if intent.merchant_origin not in self.merchant_allowlist:
            raise PaymentGatewayError("MERCHANT_NOT_ALLOWLISTED", 403)
        if intent.category in self.restricted_mccs:
            raise PaymentGatewayError("RESTRICTED_MCC", 403)
        limits = self.limits.get(intent.currency)
        if limits is None or intent.amount_minor > limits.per_transaction:
            raise PaymentGatewayError("PER_TRANSACTION_LIMIT_EXCEEDED", 403)
        day = at.replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        if journal.reserved_spend(intent.currency, int(day.timestamp())) + intent.amount_minor > limits.daily:
            raise PaymentGatewayError("DAILY_LIMIT_EXCEEDED", 403)
        if journal.reserved_spend(intent.currency, int(month.timestamp())) + intent.amount_minor > limits.monthly:
            raise PaymentGatewayError("MONTHLY_LIMIT_EXCEEDED", 403)


@dataclass(frozen=True)
class PaymentAccess:
    source: str
    principal: str
    signed_approval: bytes = field(repr=False)


class NativePaymentApprovalVerifier(Protocol):
    def verify(
        self, *, principal: str, action: str, binding: bytes, evidence: bytes, now: int,
    ) -> int | None:
        """Verify authenticated, unexpired human approval over the exact binding.

        The native authority derives principal from its trusted session and
        returns the verified expiry as Unix seconds or None when refused.
        """
        ...


class PaymentStatus(str, Enum):
    UNKNOWN = "UNKNOWN"
    SUCCEEDED = "SUCCEEDED"
    DECLINED = "DECLINED"


@dataclass(frozen=True)
class PaymentRecord:
    intent: PaymentIntent
    idempotency_key: str
    effect_ref: str
    created_at: int
    approval_sha256: str
    verifiable_intent_sha256: str | None = None
    status: PaymentStatus = PaymentStatus.UNKNOWN
    provider_ref: str | None = None


@dataclass(frozen=True)
class DisputeRecord:
    order_ref: str
    effect_ref: str
    network: CardNetwork
    provider_ref: str
    approval_sha256: str
    verifiable_intent_sha256: str | None
    dispute_approval_sha256: str
    opened_at: int


class PaymentAccountJournal(Protocol):
    """Core-owned operations, isolated to one principal under a transaction."""

    def get_token(self, token_ref: str) -> NetworkTokenRecord | None: ...
    def get_payment(self, order_ref: str) -> PaymentRecord | None: ...
    def idempotency_key_used(self, key: str) -> bool: ...
    def nonce_used(self, nonce: str) -> bool: ...

    def reserved_spend(self, currency: str, since: int) -> int:
        """Sum same-currency UNKNOWN and SUCCEEDED records reserved since the
        inclusive UTC boundary, in integer minor units.
        """
        ...

    def save_payment(self, payment: PaymentRecord) -> None: ...
    def get_dispute(self, order_ref: str) -> DisputeRecord | None: ...
    def save_dispute(self, dispute: DisputeRecord) -> None: ...


class PaymentJournal(Protocol):
    def transaction(self, principal: str) -> AbstractContextManager[PaymentAccountJournal]:
        """Serialize reads and writes for this principal and durably commit on
        successful exit. Roll back on exception. Retain order/key/nonce and
        UNKNOWN across restarts. Transport calls must stay outside this scope.
        """
        ...


@dataclass(frozen=True)
class ProviderObservation:
    effect_ref: str
    status: PaymentStatus
    provider_ref: str | None = None
    amount_minor: int | None = None
    currency: str | None = None
    merchant_origin: str | None = None


NetworkAdapter = VisaVicAdapter | MastercardAgentPayAdapter


class DirectPaymentTransport(Protocol):
    """Trusted provider integration with TLS verification and redirect refusal.

    Use effect_ref as the stable provider-side idempotency identity, with a
    single submit attempt before authorized_until. Return observations only
    from authenticated provider responses bound to this effect, amount,
    currency and merchant. Only final, definitive success/decline can settle.
    Absence of a record is ambiguous.
    """

    def submit(
        self, adapter: NetworkAdapter, payment: PaymentRecord, token: NetworkTokenRecord,
        *, signed_approval: bytes, verifiable_intent: bytes | None, authorized_until: int,
    ) -> ProviderObservation: ...

    def readback(self, adapter: NetworkAdapter, payment: PaymentRecord) -> ProviderObservation: ...


def payment_approval_binding(intent: PaymentIntent, idempotency_key: str) -> bytes:
    return _json({"version": 1, "intent": asdict(intent), "idempotency_key": idempotency_key})


def order_approval_binding(order_ref: str) -> bytes:
    return _json({"version": 1, "order_ref": order_ref})


class MimiPaymentGateway:
    """Private entry points for native user approval and recovery."""

    ordinary_mcp_direct_call_allowed = False

    def __init__(
        self, *, journal: PaymentJournal, verifier: NativePaymentApprovalVerifier,
        policy: PaymentPolicy, visa: VisaVicAdapter | None = None,
        mastercard: MastercardAgentPayAdapter | None = None,
        transport: DirectPaymentTransport | None = None,
        visa_mcp_endpoint: str | None = None, visa_mcp_client: VisaAgentMcpClient | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self._journal = journal
        self._verifier = verifier
        self._policy = policy
        self._visa = visa if visa is not None else VisaVicAdapter(VisaVicConfig())
        self._mastercard = mastercard if mastercard is not None else MastercardAgentPayAdapter(MastercardAgentPayConfig())
        self._transport = transport
        self._visa_mcp_endpoint = visa_mcp_endpoint
        self._visa_mcp_client = visa_mcp_client
        self._clock = clock

    @staticmethod
    def _require_native(access: PaymentAccess | None) -> None:
        if (type(access) is not PaymentAccess or access.source != "native_user"
                or not _opaque_ref(access.principal)
                or type(access.signed_approval) is not bytes or not access.signed_approval):
            raise UserTakeoverRequired()

    def _authorize(self, access: PaymentAccess, action: str, binding: bytes, now: int) -> int:
        try:
            expires_at = self._verifier.verify(
                principal=access.principal, action=action, binding=binding,
                evidence=access.signed_approval, now=now,
            )
        except Exception:
            expires_at = None
        if type(expires_at) is not int or expires_at <= now:
            raise UserTakeoverRequired()
        return expires_at

    def list_visa_tools(self, access: PaymentAccess | None = None) -> tuple[Mapping[str, object], ...]:
        self._require_native(access)
        self._authorize(access, "visa.tools/list", _json({"version": 1}), int(self._clock()))
        if self._visa_mcp_endpoint is None or self._visa_mcp_client is None:
            raise PaymentGatewayError("WAIT_VISA_MCP_CONFIG", 503)
        return self._visa._list_tools(self._visa_mcp_endpoint, self._visa_mcp_client)

    def _adapter(self, intent: PaymentIntent) -> NetworkAdapter:
        adapter = self._visa if intent.network is CardNetwork.VISA else self._mastercard
        if adapter.config.environment != intent.environment:
            raise PaymentGatewayError("PAYMENT_NETWORK_ENVIRONMENT_MISMATCH", 403)
        adapter.require_ready()
        if self._transport is None:
            raise PaymentGatewayError("WAIT_PAYMENT_TRANSPORT", 503)
        return adapter

    def pay(
        self, intent: PaymentIntent, idempotency_key: str, *, access: PaymentAccess | None = None,
        verifiable_intent: bytes | None = None,
    ) -> PaymentRecord:
        self._require_native(access)
        if type(intent) is not PaymentIntent or type(idempotency_key) is not str:
            raise UserTakeoverRequired()
        now = int(self._clock())
        approved_until = self._authorize(
            access, "payment.submit", payment_approval_binding(intent, idempotency_key), now,
        )
        if not _opaque_ref(idempotency_key):
            raise PaymentGatewayError("INVALID_IDEMPOTENCY_KEY")
        expires_at = min(approved_until, intent.exp)
        if expires_at <= now:
            raise UserTakeoverRequired()
        if intent.network is CardNetwork.VISA and verifiable_intent is not None:
            raise PaymentGatewayError("UNEXPECTED_VERIFIABLE_INTENT")

        # Preserve a previously reserved effect even if readiness has changed.
        with self._journal.transaction(access.principal) as journal:
            previous = self._existing_payment(journal, intent, idempotency_key)
            if previous is not None:
                return previous

        adapter = self._adapter(intent)
        if intent.network is CardNetwork.MASTERCARD:
            self._mastercard.verify_verifiable_intent(
                verifiable_intent, intent, principal=access.principal, now=now,
            )

        with self._journal.transaction(access.principal) as journal:
            now = int(self._clock())
            if expires_at <= now:
                raise UserTakeoverRequired()
            previous = self._existing_payment(journal, intent, idempotency_key)
            if previous is not None:
                return previous
            at = datetime.fromtimestamp(now, timezone.utc)
            token = journal.get_token(intent.token_ref)
            if (token is None or token.token_ref != intent.token_ref
                    or token.network is not intent.network or not token.usable_at(at)):
                raise PaymentGatewayError("PAYMENT_TOKEN_UNAVAILABLE", 403)
            self._policy.check(intent, journal, at)
            payment = PaymentRecord(
                intent=intent, idempotency_key=idempotency_key, effect_ref=secrets.token_hex(16),
                created_at=now, approval_sha256=hashlib.sha256(access.signed_approval).hexdigest(),
                verifiable_intent_sha256=hashlib.sha256(verifiable_intent).hexdigest() if verifiable_intent else None,
            )
            journal.save_payment(payment)
        # The UNKNOWN reservation has committed. A crash or lost ACK at any
        # later point leaves the same effect for readback, with no resend.
        if expires_at <= int(self._clock()):
            raise UserTakeoverRequired()
        try:
            observation = self._transport.submit(
                adapter, payment, token, signed_approval=access.signed_approval,
                verifiable_intent=verifiable_intent, authorized_until=expires_at,
            )
        except Exception:
            observation = None
        return self._settle(access.principal, payment, observation)

    @staticmethod
    def _existing_payment(
        journal: PaymentAccountJournal, intent: PaymentIntent, key: str,
    ) -> PaymentRecord | None:
        previous = journal.get_payment(intent.order_ref)
        if previous is not None:
            if previous.idempotency_key == key and previous.intent == intent:
                return previous
            code = ("UNKNOWN_RECONCILIATION_REQUIRED_NEVER_DOUBLE_CHARGE"
                    if previous.status is PaymentStatus.UNKNOWN else "PAYMENT_ORDER_CONFLICT")
            raise PaymentGatewayError(code, 409)
        if journal.idempotency_key_used(key):
            raise PaymentGatewayError("IDEMPOTENCY_KEY_CONFLICT", 409)
        if journal.nonce_used(intent.nonce):
            raise PaymentGatewayError("PAYMENT_NONCE_REPLAY", 409)
        return None

    def reconcile(self, order_ref: str, *, access: PaymentAccess | None = None) -> PaymentRecord:
        self._require_native(access)
        if type(order_ref) is not str:
            raise UserTakeoverRequired()
        expires_at = self._authorize(
            access, "payment.reconcile", order_approval_binding(order_ref), int(self._clock()),
        )
        if not _opaque_ref(order_ref):
            raise PaymentGatewayError("INVALID_PAYMENT_REFERENCE")
        with self._journal.transaction(access.principal) as journal:
            payment = journal.get_payment(order_ref)
        if payment is None:
            raise PaymentGatewayError("PAYMENT_NOT_FOUND", 404)
        if payment.status is not PaymentStatus.UNKNOWN:
            return payment
        adapter = self._adapter(payment.intent)
        if expires_at <= int(self._clock()):
            raise UserTakeoverRequired()
        try:
            observation = self._transport.readback(adapter, payment)
        except Exception:
            observation = None
        return self._settle(access.principal, payment, observation)

    def _settle(
        self, principal: str, payment: PaymentRecord, observed: ProviderObservation | None,
    ) -> PaymentRecord:
        with self._journal.transaction(principal) as journal:
            current = journal.get_payment(payment.intent.order_ref)
            if current is None or current.effect_ref != payment.effect_ref:
                raise PaymentGatewayError("PAYMENT_RESERVATION_CHANGED", 409)
            if (current.status is PaymentStatus.UNKNOWN and type(observed) is ProviderObservation
                    and observed.effect_ref == current.effect_ref
                    and type(observed.status) is PaymentStatus
                    and observed.status in (PaymentStatus.SUCCEEDED, PaymentStatus.DECLINED)
                    and type(observed.amount_minor) is int
                    and observed.amount_minor == current.intent.amount_minor
                    and observed.currency == current.intent.currency
                    and observed.merchant_origin == current.intent.merchant_origin
                    and _opaque_ref(observed.provider_ref)):
                current = replace(current, status=observed.status, provider_ref=observed.provider_ref)
                journal.save_payment(current)
            return current

    def open_dispute(self, order_ref: str, *, access: PaymentAccess | None = None) -> DisputeRecord:
        self._require_native(access)
        if type(order_ref) is not str:
            raise UserTakeoverRequired()
        expires_at = self._authorize(
            access, "payment.dispute", order_approval_binding(order_ref), int(self._clock()),
        )
        if not _opaque_ref(order_ref):
            raise PaymentGatewayError("INVALID_PAYMENT_REFERENCE")
        with self._journal.transaction(access.principal) as journal:
            now = int(self._clock())
            if expires_at <= now:
                raise UserTakeoverRequired()
            payment = journal.get_payment(order_ref)
            if payment is None:
                raise PaymentGatewayError("PAYMENT_NOT_FOUND", 404)
            if payment.status is not PaymentStatus.SUCCEEDED:
                raise PaymentGatewayError("PAYMENT_NOT_DISPUTABLE", 409)
            existing = journal.get_dispute(order_ref)
            if existing is not None:
                return existing
            dispute = DisputeRecord(
                order_ref=order_ref, effect_ref=payment.effect_ref, network=payment.intent.network,
                provider_ref=payment.provider_ref, approval_sha256=payment.approval_sha256,
                verifiable_intent_sha256=payment.verifiable_intent_sha256,
                dispute_approval_sha256=hashlib.sha256(access.signed_approval).hexdigest(), opened_at=now,
            )
            journal.save_dispute(dispute)
            return dispute
