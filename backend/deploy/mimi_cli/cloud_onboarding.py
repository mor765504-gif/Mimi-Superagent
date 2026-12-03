"""CO01–CO03: Cloud Onboarding, BYO Mac/Server Import, & Monthly Cloud Buying Advisor.

Design invariants:
- Cloud computer is the user's own always-on environment — NOT self-rented or resold by Mimi.
- Local mode remains completely usable if the user skips cloud onboarding (`skip_onboarding()`).
- BYO Mac / BYO server import enforces strict SSH host-key pinning (`known_hosts` mismatch
  or untrusted host key MUST fail closed; never `StrictHostKeyChecking=no` / TOFU).
- Raw SSH private keys and secrets NEVER enter model context, logs, or persisted state.
- Idempotent installer & device pairing with pre-flight journal and rollback/cleanup on
  interrupted/failed installs.
- Monthly cloud buying advisor never hardcodes fake historical prices, never defaults to
  long-term lock-in, supports optional user-configured CPS referral disclosure without
  inventing tracking IDs, and blocks duplicate purchases when an order is `UNKNOWN` after
  timeout until explicitly reconciled.
- All onboarding, host import, and order state persists atomically across client restarts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import threading
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import parse_qsl, urlsplit

from adapters.plugin_gateway.security.device_attestation import DeviceAttestationRegistry
from .mac_confidential import (
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
    classify_security_tier,
)

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]

_HOST_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,252}$")
_USER_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9._-]{0,63}$")


class CloudOnboardingError(RuntimeError):
    """Structured error for CO01–CO03 onboarding operations."""

    code: str = "CO_ERROR"

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


class SSHHostKeyError(CloudOnboardingError):
    """Raised when SSH host-key pinning fails (missing, unpinned, or mismatched)."""


class DuplicatePurchaseBlockedError(CloudOnboardingError):
    """Raised when a duplicate cloud purchase is attempted while an order is UNKNOWN/pending."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_runner(
    argv: Sequence[str],
    *,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    raw = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class HostImportSpec:
    """User-supplied BYO Mac or BYO server import specification (no raw private key material)."""

    host: str
    username: str
    known_hosts_path: str | Path
    port: int = 22
    role: str = "byo_mac"  # "byo_mac" | "byo_server"
    ssh_identity_path: str | Path | None = None
    expected_host_key_sha256: str | None = None
    remote_install_dir: str = "~/.mimi-cloud"
    device_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.host, str) or not _HOST_RE.fullmatch(self.host.strip()):
            raise CloudOnboardingError("E_BAD_HOST", f"Invalid host: {self.host!r}")
        if not isinstance(self.username, str) or not _USER_RE.fullmatch(self.username.strip()):
            raise CloudOnboardingError("E_BAD_USERNAME", f"Invalid SSH username: {self.username!r}")
        if type(self.port) is not int or not (1 <= self.port <= 65535):
            raise CloudOnboardingError("E_BAD_PORT", f"Invalid SSH port: {self.port!r}")
        object.__setattr__(self, "host", self.host.strip())
        object.__setattr__(self, "username", self.username.strip())
        if self.role not in ("byo_mac", "byo_server"):
            raise CloudOnboardingError("E_BAD_ROLE", f"Invalid role: {self.role!r}")

    @property
    def host_target(self) -> str:
        return self.host.strip() if self.port == 22 else f"[{self.host.strip()}]:{self.port}"


def verify_ssh_host_key_pinning(
    spec: HostImportSpec,
    *,
    observed_host_key_sha256: str | None = None,
    runner: CommandRunner = _default_runner,
) -> dict[str, Any]:
    """Fail-closed SSH host-key verification against pinned `known_hosts` and optional fingerprint."""
    kh_path = Path(spec.known_hosts_path).expanduser().resolve()
    if not kh_path.is_file():
        raise SSHHostKeyError(
            "E_SSH_KNOWN_HOSTS_MISSING",
            f"Pinned known_hosts file missing: {kh_path}",
            details={"host": spec.host, "known_hosts_path": str(kh_path)},
        )

    proc = runner(["ssh-keygen", "-F", spec.host_target, "-f", str(kh_path)], timeout=8.0)
    matched_lines = [
        ln.strip()
        for ln in (proc.stdout or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if proc.returncode != 0 or not matched_lines:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_UNPINNED",
            f"Host {spec.host_target!r} has no pinned entry in {kh_path}; refusing TOFU connection",
            details={"host": spec.host_target, "known_hosts_path": str(kh_path)},
        )

    # Compute SHA256 fingerprint of pinned known_hosts entries
    fp_proc = runner(["ssh-keygen", "-l", "-f", str(kh_path), "-F", spec.host_target], timeout=8.0)
    fp_matches = re.findall(r"SHA256:[A-Za-z0-9+/=]+", (fp_proc.stdout or "") + "\n" + (proc.stdout or ""))
    if not fp_matches:
        # Fallback: compute from base64 key blob in matched known_hosts line
        parts = matched_lines[0].split()
        if len(parts) >= 3:
            import base64
            try:
                blob = base64.b64decode(parts[2])
                fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
                fp_matches = [fp]
            except Exception:
                fp_matches = []

    if not fp_matches:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_UNVERIFIED",
            f"Could not extract pinned host key fingerprint for {spec.host_target!r}",
        )

    if spec.expected_host_key_sha256 and set(fp_matches) != {spec.expected_host_key_sha256}:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_MISMATCH",
            f"Pinned host key fingerprint mismatch for {spec.host_target!r}",
            details={"expected": spec.expected_host_key_sha256, "pinned": fp_matches},
        )

    if observed_host_key_sha256 and observed_host_key_sha256 not in fp_matches:
        raise SSHHostKeyError(
            "E_SSH_HOST_KEY_MISMATCH",
            f"Remote SSH host key mismatch (possible MITM/reinstall) for {spec.host_target!r}",
            details={"observed": observed_host_key_sha256, "pinned": fp_matches},
        )

    return {
        "pinned": True,
        "host_target": spec.host_target,
        "fingerprints": fp_matches,
        "known_hosts_path": str(kh_path),
    }


def build_strict_ssh_argv(spec: HostImportSpec, remote_cmd: str) -> list[str]:
    """Construct SSH argv with strict host-key pinning (`StrictHostKeyChecking=yes`, no agent forwarding)."""
    kh_path = str(Path(spec.known_hosts_path).expanduser().resolve())
    argv = [
        "ssh", "-F", "/dev/null",
        "-o", "BatchMode=yes",
        "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "UpdateHostKeys=no",
        "-o", "StrictHostKeyChecking=yes",
        "-o", f"UserKnownHostsFile={kh_path}",
        "-o", "ForwardAgent=no",
        "-o", "ClearAllForwardings=yes",
        "-p", str(spec.port),
    ]
    if spec.ssh_identity_path is not None:
        argv.extend(["-i", str(Path(spec.ssh_identity_path).expanduser().resolve()), "-o", "IdentitiesOnly=yes"])
    argv.extend(["--", f"{spec.username}@{spec.host}"])
    argv.append(remote_cmd)
    return argv


# --- CO01/CO02: Cloud Buying Advisor (explicitly NOT self-rented) ---


@dataclass(frozen=True)
class CPSDisclosureConfig:
    """Optional user-configured CPS referral disclosure (never invents tracking IDs)."""

    enabled: bool = False
    provider: str = "tencent_cloud"
    tracking_id: str | None = None

    def disclosure_payload(self) -> dict[str, Any]:
        has_id = bool(self.enabled and self.tracking_id and self.tracking_id.strip())
        return {
            "cps_enabled": has_id,
            "provider": self.provider if has_id else None,
            "tracking_id": self.tracking_id.strip() if has_id else None,
            "disclosure": (
                f"Optional user-configured {self.provider} CPS referral link; "
                "Mimi does not rent servers, does not advance funds, does not promise renewal rebates, "
                "and does not alter natural cloud provider ranking."
                if has_id
                else "No CPS referral configured."
            ),
            "affects_ranking": False,
            "renewal_commission_promised": False,
        }


@dataclass(frozen=True)
class CloudSKUOption:
    """Cloud server specification candidate (no hardcoded stale historical prices)."""

    provider: str
    sku_id: str
    vcpu: int
    memory_gb: int
    region: str
    os_name: str
    arch: str
    billing_cycle: str  # "monthly"
    live_monthly_price: float | None  # None when offline / unquoted
    currency: str | None
    price_source: str  # "live_provider_quote" | "unquoted_offline"
    is_hardware_cvm: bool
    security_tier_estimate: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "sku_id": self.sku_id,
            "vcpu": self.vcpu,
            "memory_gb": self.memory_gb,
            "region": self.region,
            "os_name": self.os_name,
            "arch": self.arch,
            "billing_cycle": self.billing_cycle,
            "live_monthly_price": self.live_monthly_price,
            "currency": self.currency,
            "price_source": self.price_source,
            "is_hardware_cvm": self.is_hardware_cvm,
            "confidential_compute_verified": False,
            "security_tier_estimate": self.security_tier_estimate,
            "is_baseline_test_candidate_only": self.vcpu <= 2 and self.memory_gb <= 4,
            "notes": self.notes,
        }


def build_monthly_cloud_recommendation(
    *,
    skus: Sequence[CloudSKUOption],
    cps: CPSDisclosureConfig | None = None,
) -> dict[str, Any]:
    """Produce a transparent monthly cloud buying recommendation (NOT self-rented)."""
    candidates = []
    for sku in skus:
        if sku.billing_cycle != "monthly":
            raise CloudOnboardingError(
                "E_LONG_TERM_LOCKIN_FORBIDDEN",
                f"Cloud advisor defaults strictly to monthly billing, got {sku.billing_cycle!r}",
            )
        # Never claim HARDWARE_CVM for low-cost/non-CVM VPS
        tier = TIER_GENERIC_VPS if not sku.is_hardware_cvm else TIER_UNVERIFIED
        item = sku.to_dict()
        item["security_tier_before_attestation"] = tier
        candidates.append(item)

    return {
        "self_rented": False,
        "payment_model": "user_direct_to_cloud_provider",
        "no_advance_funding": True,
        "default_billing_cycle": "monthly",
        "requires_user_final_payment": True,
        "cps_disclosure": (cps or CPSDisclosureConfig()).disclosure_payload(),
        "candidates": candidates,
    }


# --- BZ05 / BZ06: Tencent Cloud CPS Referral Validation, WAIT_REFERRAL & Confirmed Receipts ---

TENCENT_CPS_HOSTS: dict[str, str] = {
    "cn": "cloud.tencent.com",
    "intl": "intl.cloud.tencent.com",
}

TENCENT_CN_REGIONS: frozenset[str] = frozenset(
    {
        "ap-beijing",
        "ap-shanghai",
        "ap-guangzhou",
        "ap-chengdu",
        "ap-chongqing",
        "ap-nanjing",
        "ap-tianjin",
        "ap-shenzhen-fsi",
        "ap-shanghai-fsi",
        "ap-beijing-fsi",
    }
)

TENCENT_INTL_REGIONS: frozenset[str] = frozenset(
    {
        "ap-hongkong",
        "ap-singapore",
        "ap-tokyo",
        "ap-seoul",
        "ap-bangkok",
        "ap-mumbai",
        "ap-jakarta",
        "na-siliconvalley",
        "na-ashburn",
        "na-toronto",
        "eu-frankfurt",
        "sa-saopaulo",
    }
)

TENCENT_PRODUCTS: frozenset[str] = frozenset({"cvm", "lighthouse", "cvd"})

TENCENT_NON_COMMISSION_OFFICIAL_URLS: dict[tuple[str, str], str] = {
    ("cn", "cvm"): "https://cloud.tencent.com/product/cvm",
    ("cn", "lighthouse"): "https://cloud.tencent.com/product/lighthouse",
    ("cn", "cvd"): "https://cloud.tencent.com/product/cvd",
    ("intl", "cvd"): "https://intl.cloud.tencent.com/zh/document/product/1167/76076",
    ("intl", "cvm"): "https://intl.cloud.tencent.com/product/cvm",
    ("intl", "lighthouse"): "https://intl.cloud.tencent.com/product/lighthouse",
}

TENCENT_REFERRAL_DISCLOSURE = "腾讯云推广链接，可能获得佣金"
CPS_STATUS_WAIT_REFERRAL = "WAIT_REFERRAL"
CPS_STATUS_VERIFIED = "VERIFIED_REFERRAL"
CPS_STATUS_DISABLED = "DISABLED_BY_USER_OR_PURE"

_REDIRECT_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "redirect",
        "redirect_uri",
        "redirect_url",
        "url",
        "target",
        "next",
        "jump",
        "callback",
        "return_url",
        "goto",
    }
)

NEUTRAL_CLOUD_BUYING_ALTERNATIVES: tuple[dict[str, Any], ...] = (
    {
        "id": "tencent_cloud_non_referral_cn",
        "label": "腾讯云官方无返佣直连入口（中国站）",
        "provider": "tencent_cloud",
        "channel": "cn",
        "is_referral": False,
        "urls": {
            "cvm": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("cn", "cvm")],
            "lighthouse": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("cn", "lighthouse")],
            "cvd": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("cn", "cvd")],
        },
    },
    {
        "id": "tencent_cloud_non_referral_intl",
        "label": "腾讯云国际站官方无返佣直连入口",
        "provider": "tencent_cloud",
        "channel": "intl",
        "is_referral": False,
        "urls": {
            "cvm": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("intl", "cvm")],
            "lighthouse": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("intl", "lighthouse")],
            "cvd": TENCENT_NON_COMMISSION_OFFICIAL_URLS[("intl", "cvd")],
        },
    },
    {
        "id": "byo_mac",
        "label": "使用自己的 Mac (BYO Mac)",
        "provider": "byo_mac",
        "is_referral": False,
    },
    {
        "id": "byo_server",
        "label": "使用自己的服务器 (BYO Server)",
        "provider": "byo_server",
        "is_referral": False,
    },
    {
        "id": "other_clouds",
        "label": "其他云厂商（用户自主直接购买）",
        "provider": "other_clouds",
        "is_referral": False,
    },
)


def classify_tencent_region_channel(region: str) -> str:
    """Classify a Tencent Cloud region into `cn` or `intl` (fail closed on unknown region)."""
    if not isinstance(region, str) or not region.strip():
        raise CloudOnboardingError("E_CPS_UNSUPPORTED_REGION", f"Invalid region: {region!r}")
    reg = region.strip().lower()
    if reg in TENCENT_CN_REGIONS:
        return "cn"
    if reg in TENCENT_INTL_REGIONS:
        return "intl"
    raise CloudOnboardingError("E_CPS_UNSUPPORTED_REGION", f"Unsupported or unknown Tencent Cloud region: {region!r}")


def _validate_single_tencent_https_url(raw_url: str, *, expected_host: str | None = None) -> tuple[str, str, str, list[tuple[str, str]]]:
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise CloudOnboardingError("E_CPS_INVALID_URL", "Referral URL must be a non-empty string")
    if any(c in raw_url for c in (" ", "\t", "\r", "\n", "\x00")):
        raise CloudOnboardingError("E_CPS_INVALID_URL", "Referral URL contains invalid whitespace or control characters")
    parsed = urlsplit(raw_url)
    if parsed.scheme.lower() != "https":
        raise CloudOnboardingError(
            "E_CPS_NON_HTTPS",
            f"Tencent Cloud CPS referral URL must use HTTPS, got {parsed.scheme!r}",
        )
    if parsed.username is not None or parsed.password is not None:
        raise CloudOnboardingError("E_CPS_URL_USERINFO_FORBIDDEN", "Credentials/userinfo are forbidden in referral URL")
    host = (parsed.hostname or "").lower()
    if host not in ("cloud.tencent.com", "intl.cloud.tencent.com"):
        raise CloudOnboardingError(
            "E_CPS_UNTRUSTED_HOST",
            f"Untrusted referral host {host!r}; only cloud.tencent.com or intl.cloud.tencent.com allowed",
        )
    if expected_host is not None and host != expected_host:
        raise CloudOnboardingError(
            "E_CPS_REGION_MISMATCH",
            f"Referral host {host!r} does not match expected channel host {expected_host!r}",
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise CloudOnboardingError("E_CPS_INVALID_URL", f"Invalid URL port: {exc}") from exc
    if port not in (None, 443):
        raise CloudOnboardingError("E_CPS_UNEXPECTED_PORT", f"Unexpected port {port!r} in referral URL")
    path = parsed.path or "/"
    if "/../" in f"/{path}/" or path.endswith("/..") or "\\" in path:
        raise CloudOnboardingError("E_CPS_UNSAFE_PATH", f"Unsafe path in referral URL: {path!r}")
    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    return host, path, parsed.query, query_pairs


def validate_tencent_cps_url(
    url: str,
    *,
    product: str,
    region: str,
    authorized_by_user: bool = True,
    resolved_redirect_url: str | None = None,
) -> dict[str, Any]:
    """Validate a user-supplied/authorized Tencent Cloud CPS referral HTTPS URL.

    Enforces:
    - Explicit user/operator authorization (`authorized_by_user=True`).
    - Strict HTTPS + trusted Tencent Cloud host (`cloud.tencent.com` or `intl.cloud.tencent.com`).
    - Region-to-channel host matching and optional query `region=` matching.
    - Product matching (`cvm`, `lighthouse`, or `cvd`) across path/query hints.
    - Rejection of hijacked / off-domain redirects in query parameters or `resolved_redirect_url`.
    """
    if not authorized_by_user:
        raise CloudOnboardingError("E_CPS_UNAUTHORIZED_LINK", "CPS referral link must be explicitly user-authorized")
    if not isinstance(product, str) or product.strip().lower() not in TENCENT_PRODUCTS:
        raise CloudOnboardingError("E_CPS_UNSUPPORTED_PRODUCT", f"Unsupported product {product!r}")
    prod = product.strip().lower()
    channel = classify_tencent_region_channel(region)
    expected_host = TENCENT_CPS_HOSTS[channel]
    reg = region.strip().lower()

    host, path, _query, query_pairs = _validate_single_tencent_https_url(url, expected_host=expected_host)
    path_lower = path.lower()

    # Check product match against path & query hints
    other_products = TENCENT_PRODUCTS - {prod}
    for other in other_products:
        if re.search(rf"(?<![a-z0-9]){re.escape(other)}(?![a-z0-9])", path_lower):
            raise CloudOnboardingError(
                "E_CPS_PRODUCT_MISMATCH",
                f"Referral URL path {path!r} targets {other!r}, expected {prod!r}",
            )
    for qk, qv in query_pairs:
        qk_l = qk.strip().lower()
        qv_l = qv.strip().lower()
        if qk_l in ("product", "prod", "product_type") and qv_l and qv_l != prod:
            raise CloudOnboardingError(
                "E_CPS_PRODUCT_MISMATCH",
                f"Referral URL query {qk}={qv!r} does not match expected product {prod!r}",
            )
        if qk_l in ("region", "zone") and qv_l:
            if qk_l == "region" and qv_l != reg:
                raise CloudOnboardingError(
                    "E_CPS_REGION_MISMATCH",
                    f"Referral URL region {qv_l!r} does not match expected region {reg!r}",
                )
        # Reject hijacked / open redirect query params
        if qk_l in _REDIRECT_PARAM_KEYS or qv_l.startswith(("http://", "https://", "//")):
            if qv_l.startswith("//"):
                raise CloudOnboardingError("E_CPS_HIJACKED_REDIRECT", f"Protocol-relative redirect forbidden: {qv!r}")
            try:
                _validate_single_tencent_https_url(qv, expected_host=None)
            except CloudOnboardingError as exc:
                raise CloudOnboardingError(
                    "E_CPS_HIJACKED_REDIRECT",
                    f"Hijacked or off-domain redirect parameter {qk}={qv!r}: {exc}",
                ) from exc

    if resolved_redirect_url is not None:
        try:
            _validate_single_tencent_https_url(resolved_redirect_url, expected_host=expected_host)
        except CloudOnboardingError as exc:
            raise CloudOnboardingError(
                "E_CPS_HIJACKED_REDIRECT",
                f"Resolved redirect target failed verification ({resolved_redirect_url!r}): {exc}",
            ) from exc

    return {
        "valid": True,
        "url": url,
        "host": host,
        "channel": channel,
        "product": prod,
        "region": reg,
    }


@dataclass(frozen=True)
class TencentCPSReferral:
    """Validated Tencent Cloud CPS referral configuration (BZ05/BZ06).

    Never fabricates referral codes or fixed commission guarantees.
    Enforces `auto_open_browser=False`, `attribution_cookies=False`, `background_redirect=False`.
    """

    enabled: bool = False
    referral_url: str | None = None
    product: str = "cvm"
    region: str = "ap-shanghai"
    channel_type: str = "personal_cps"  # "personal_cps" | "enterprise_partner"
    authorized_by_user: bool = False
    real_name_verified_individual: bool = False
    partner_authorization_verified: bool = False
    auto_open_browser: bool = False
    attribution_cookies: bool = False
    background_redirect: bool = False
    replace_existing_links: bool = False

    def __post_init__(self) -> None:
        if self.auto_open_browser or self.attribution_cookies or self.background_redirect or self.replace_existing_links:
            raise CloudOnboardingError(
                "E_CPS_PROHIBITED_BEHAVIOR",
                "auto_open_browser, attribution_cookies, background_redirect, and replace_existing_links must all be False",
            )
        if self.channel_type not in ("personal_cps", "enterprise_partner"):
            raise CloudOnboardingError("E_CPS_INVALID_CHANNEL_TYPE", f"Invalid channel_type: {self.channel_type!r}")
        if self.product.strip().lower() not in TENCENT_PRODUCTS:
            raise CloudOnboardingError("E_CPS_UNSUPPORTED_PRODUCT", f"Unsupported product: {self.product!r}")
        classify_tencent_region_channel(self.region)

    def evaluate(
        self,
        *,
        commercial_recommendations_enabled: bool = True,
        resolved_redirect_url: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate referral state into VERIFIED_REFERRAL, WAIT_REFERRAL, or DISABLED_BY_USER_OR_PURE."""
        prod = self.product.strip().lower()
        reg = self.region.strip().lower()
        channel = classify_tencent_region_channel(reg)
        official_direct_url = TENCENT_NON_COMMISSION_OFFICIAL_URLS[(channel, prod)]

        base_safety = {
            "auto_open_browser": False,
            "attribution_cookies": False,
            "background_redirect": False,
            "replace_existing_links": False,
            "requires_user_click": True,
            "affects_ranking": False,
            "commission_guaranteed": False,
            "renewal_commission_promised": False,
            "fabricated_referral_code": False,
            "official_direct_url": official_direct_url,
            "product": prod,
            "product_name": {
                "cvm": "Tencent Cloud Virtual Machine",
                "lighthouse": "Tencent Cloud Lighthouse",
                "cvd": "Tencent Cloud Virtual Desktop (CVD)",  # Alibaba Wuying is a separate product.
            }[prod],
            "confidential_compute_verified": False,
            "neutral_alternatives": list(NEUTRAL_CLOUD_BUYING_ALTERNATIVES),
        }

        if not commercial_recommendations_enabled:
            return {
                **base_safety,
                "status": CPS_STATUS_DISABLED,
                "cps_active": False,
                "referral_url": None,
                "disclosure": "商业推荐或推广已关闭，仅提供官方无返佣直连入口与中立自建/其他云选项。",
            }

        if not self.enabled or not self.referral_url or not self.referral_url.strip():
            return {
                **base_safety,
                "status": CPS_STATUS_WAIT_REFERRAL,
                "cps_active": False,
                "referral_url": None,
                "disclosure": "未配置已授权腾讯云推广链接（WAIT_REFERRAL），仅提供官方无返佣直连入口与中立替代方案。",
            }

        if self.channel_type == "personal_cps" and not self.real_name_verified_individual:
            raise CloudOnboardingError(
                "E_CPS_INDIVIDUAL_REALNAME_REQUIRED",
                "Personal CPS requires a real-name verified individual applicant (enterprises/agents cannot apply for personal CPS)",
            )
        if self.channel_type == "enterprise_partner" and not self.partner_authorization_verified:
            raise CloudOnboardingError(
                "E_CPS_PARTNER_AUTH_REQUIRED",
                "Enterprise/partner channel requires verified official partner authorization",
            )

        validated = validate_tencent_cps_url(
            self.referral_url.strip(),
            product=prod,
            region=reg,
            authorized_by_user=self.authorized_by_user,
            resolved_redirect_url=resolved_redirect_url,
        )
        return {
            **base_safety,
            "status": CPS_STATUS_VERIFIED,
            "cps_active": True,
            "referral_url": validated["url"],
            "channel": validated["channel"],
            "channel_type": self.channel_type,
            "product": prod,
            "region": reg,
            "disclosure": TENCENT_REFERRAL_DISCLOSURE,
        }


def build_tencent_cloud_advisor_plan(
    *,
    skus: Sequence[CloudSKUOption],
    referral: TencentCPSReferral | None = None,
    product: str = "cvm",
    region: str = "ap-shanghai",
    commercial_recommendations_enabled: bool = True,
    official_services_store: Any | None = None,
    resolved_redirect_url: str | None = None,
    auto_open_browser: bool = False,
    attribution_cookies: bool = False,
    background_redirect: bool = False,
) -> dict[str, Any]:
    """Build BZ05/BZ06-compliant Tencent Cloud buying advisor payload.

    Enforces `auto_open_browser=False`, `attribution_cookies=False`, `background_redirect=False`,
    WAIT_REFERRAL fallback with non-commission official URLs & neutral alternatives, and
    respects `OfficialServicesConfigStore` / Mimi Pure disabled state.
    """
    if auto_open_browser or attribution_cookies or background_redirect:
        raise CloudOnboardingError(
            "E_CPS_PROHIBITED_BEHAVIOR",
            "auto_open_browser, attribution_cookies, and background_redirect must remain False",
        )

    recs_enabled = bool(commercial_recommendations_enabled)
    if official_services_store is not None:
        flags = official_services_store.effective_flags()
        recs_enabled = recs_enabled and bool(flags.get("commercial_recommendations", True)) and bool(
            flags.get("cloud_referral", True)
        )

    effective_referral = referral or TencentCPSReferral(enabled=False, product=product, region=region)
    cps_state = effective_referral.evaluate(
        commercial_recommendations_enabled=recs_enabled,
        resolved_redirect_url=resolved_redirect_url,
    )

    candidates = []
    for sku in skus:
        if sku.billing_cycle != "monthly":
            raise CloudOnboardingError(
                "E_LONG_TERM_LOCKIN_FORBIDDEN",
                f"Cloud advisor defaults strictly to monthly billing, got {sku.billing_cycle!r}",
            )
        item = sku.to_dict()
        item["security_tier_before_attestation"] = TIER_GENERIC_VPS if not sku.is_hardware_cvm else TIER_UNVERIFIED
        candidates.append(item)

    return {
        "self_rented": False,
        "payment_model": "user_direct_to_cloud_provider",
        "no_advance_funding": True,
        "no_default_renewal": True,
        "default_billing_cycle": "monthly",
        "requires_user_final_payment": True,
        "requires_user_click": True,
        "auto_open_browser": False,
        "attribution_cookies": False,
        "background_redirect": False,
        "commercial_recommendations_enabled": recs_enabled,
        "referral": cps_state,
        "official_non_referral_url": cps_state["official_direct_url"],
        "neutral_alternatives": cps_state["neutral_alternatives"],
        "candidates": candidates,
    }


# --- CO01-CO03: Persistent State & Onboarding Coordinator ---



def _remote_path(path: str) -> str:
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def _runtime_script(job_dir: str, job_id: str, operation: str) -> str:
    """Own only this installation's unit and private runtime directory."""
    unit = f"mimi-cloud-{job_id}"
    return f'root={_remote_path(job_dir)}\nunit={shlex.quote(unit)}\n' + {
        "install": _RUNTIME_INSTALL,
        "start": _RUNTIME_CHECK + 'service_start\nhealth\n',
        "stop": _RUNTIME_CHECK + 'service_stop\nassert_stopped\nprintf "stopped\\n"\n',
        "health": _RUNTIME_CHECK + 'health\n',
        "rollback": _RUNTIME_ROLLBACK,
    }[operation]


_RUNTIME_FUNCTIONS = r'''
service_pid() {
    case "$(uname -s)" in
        Linux) systemctl --user show --property=MainPID --value "$unit.service" ;;
        Darwin) launchctl print "gui/$(id -u)/$unit" | awk '$1=="pid" && $2=="=" {print $3}' ;;
    esac
}
service_start() {
    case "$(uname -s)" in
        Linux)
            systemctl --user enable --now "$root/$unit.service"
            ;;
        Darwin)
            domain="gui/$(id -u)"
            if ! launchctl print "$domain/$unit" >/dev/null 2>&1; then
                launchctl bootstrap "$domain" "$root/$unit.plist"
            fi
            launchctl kickstart "$domain/$unit"
            ;;
    esac
}
service_stop() {
    case "$(uname -s)" in
        Linux)
            fragment=$(systemctl --user show -p FragmentPath --value "$unit.service")
            if [ -n "$fragment" ]; then
                [ "$(readlink -f -- "$fragment")" = "$root/$unit.service" ] || return 1
                systemctl --user disable --now "$unit.service"
            fi
            ;;
        Darwin)
            domain="gui/$(id -u)"
            if launchctl print "$domain/$unit" >/dev/null 2>&1; then
                launchctl bootout "$domain/$unit"
            fi
            ;;
    esac
}
assert_stopped() {
    pid=$(service_pid) || pid=0
    [ "${pid:-0}" -eq 0 ]
}
health() {
    count=0
    while [ "$count" -lt 20 ]; do
        pid=$(service_pid) || pid=0
        if [ "${pid:-0}" -gt 1 ] && kill -0 "$pid" 2>/dev/null &&
           curl --noproxy '*' --max-time 2 --fail --silent http://127.0.0.1:18260/api/health |
             python3 -c 'import json,sys; r=json.load(sys.stdin); sys.exit(not (r.get("host")=="ready" and r.get("fixture") is False))' 2>/dev/null; then
            printf 'health_ok pid=%s provider=%s root=%s\n' "$pid" "$(cat "$root/compute-provider")" "$root"
            return
        fi
        count=$((count + 1))
        sleep 1
    done
    return 1
}
'''
_RUNTIME_CHECK = r'''
set -eu
[ -d "$root" ] && [ ! -L "$root" ] && [ "$(cat "$root/owner")" = "$unit" ]
root=$(cd "$root" && pwd -P)
''' + _RUNTIME_FUNCTIONS
_RUNTIME_INSTALL = r'''
set -eu
umask 077
release=$(cd "$HOME/.local/share/mimi-release" && pwd -P)
backend="$release"
if [ -d "$release/backend/deploy/mimi_cli" ]; then backend="$release/backend"; fi
export PYTHONPATH="$backend:$backend/core"
test -f "$release/frontend/server/app.py"
test -f "$backend/deploy/mimi_cli/mimi_harness.py"
test -f "$release/cloud-provider.json"
python="$release/.venv/bin/python"
if [ ! -x "$python" ]; then python=$(command -v python3); fi
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 12))'
command -v curl >/dev/null
case "$(uname -s)" in
    Linux) systemctl --user show-environment >/dev/null ;;
    Darwin) launchctl print "gui/$(id -u)" >/dev/null ;;
    *) exit 1 ;;
esac
if curl --noproxy '*' --max-time 2 --silent http://127.0.0.1:18260/ >/dev/null; then
    echo 'Mimi loopback port 18260 is already occupied' >&2
    exit 1
fi
mkdir -p "$(dirname "$root")"
mkdir "$root"
printf '%s\n' "$unit" > "$root/owner"
root=$(cd "$root" && pwd -P)
cd "$release"
"$python" -m deploy.mimi_cli.mimi_harness setup --state-root "$root/state" \
    --frontend-root "$release/frontend" --config "$root/state/config.json" >/dev/null
"$python" - "$root" "$release" "$unit" <<'PYTHON'
import json
import os
from pathlib import Path
import plistlib
import shlex
import stat
import sys

from deploy.mimi_cli.mimi_onboarding import Onboarding
from deploy.mimi_cli.install import _quote
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

root, release = map(Path, sys.argv[1:3])
unit = sys.argv[3]
state = root / "state"
config = state / "config.json"
settings = release / "cloud-provider.json"
info = settings.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
    raise SystemExit("Private cloud-provider.json required")
provider = json.loads(settings.read_text())
compute_provider = provider.pop("compute_provider", "byo_ssh")
if compute_provider not in ("byo_ssh", "tencent_cloud", "other_cloud"):
    raise SystemExit("Invalid compute_provider")
(root / "compute-provider").write_text(compute_provider)
if set(provider) != {"provider", "model", "credential"}:
    raise SystemExit("Invalid cloud-provider.json")
workspace = state / "workspace"
workspace.mkdir()
Onboarding(state, config).configure(dict(provider, workspace=str(workspace)))
key = ec.generate_private_key(ec.SECP256R1())
(state / "authority/cloud-device.pem").write_bytes(key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
(state / "authority/cloud-device.pub").write_bytes(key.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
argv = [sys.executable, "-m", "deploy.mimi_cli.mimi_harness", "start",
        "--state-root", str(state), "--frontend-root", str(release / "frontend"),
        "--config", str(config), "--port", "18260"]
if sys.platform == "darwin":
    with (root / (unit + ".plist")).open("xb") as stream:
        plistlib.dump(dict(Label=unit, WorkingDirectory=str(release),
                           ProgramArguments=argv, RunAtLoad=True,
                           EnvironmentVariables={"PYTHONPATH": os.environ["PYTHONPATH"]}), stream)
else:
    command = " ".join(_quote(arg) for arg in argv).replace("$", "$$")
    (root / (unit + ".service")).write_text(
        "[Unit]\nDescription=Mimi cloud runtime\n[Service]\nType=simple\nUMask=0077\n"
        "WorkingDirectory=" + _quote(release) + "\nEnvironment=" +
        _quote("PYTHONPATH=" + os.environ["PYTHONPATH"]) + "\nExecStart=" + command +
        "\nRestart=on-failure\n[Install]\nWantedBy=default.target\n")
PYTHON
''' + _RUNTIME_FUNCTIONS + 'service_start\n'

_RUNTIME_ROLLBACK = r'''
set -eu
if [ ! -e "$root" ] && [ ! -L "$root" ]; then exit 0; fi
[ -d "$root" ] && [ ! -L "$root" ] && [ "$(cat "$root/owner")" = "$unit" ]
root=$(cd "$root" && pwd -P)
''' + _RUNTIME_FUNCTIONS + r'''
service_stop
assert_stopped
# Retain the canonical runtime state and workspace for recovery.
case "$(uname -s)" in
    Linux) rm -f -- "$root/$unit.service" ;;
    Darwin) rm -f -- "$root/$unit.plist" ;;
    *) exit 1 ;;
esac
'''


def runtime_metrics(root: str, job_id: str) -> dict[str, Any]:
    """Snapshot actual CPU, available RAM, and filesystem accounting on the SSH target."""
    import shutil
    import sys
    import time

    def bsd_sysctl(name):
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", name], text=True).strip()

    def linux_cpu():
        return [int(n) for n in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]

    available = cpu_percent = None
    if sys.platform == "darwin":
        total = int(bsd_sysctl("hw.memsize"))
        memory = subprocess.check_output(["/usr/bin/vm_stat"], text=True)
        page = re.search(r"page size of (\d+) bytes", memory)
        counts = re.findall(r"^Pages (?:free|inactive|speculative):\s+(\d+)\.$", memory, re.M)
        if page and len(counts) == 3:
            available = min(total, int(page[1]) * sum(map(int, counts)))
        samples = subprocess.run(["/usr/bin/top", "-l", "2", "-n", "0"],
                                 capture_output=True, text=True, timeout=5, check=False)
        usage = re.findall(r"CPU usage: [^\n]*?([0-9.]+)% idle", samples.stdout)
        if samples.returncode == 0 and len(usage) >= 2:
            cpu_percent = round(100 - float(usage[-1]), 1)
    else:
        memory = dict((name, int(value.split()[0]) * 1024)
                      for name, value in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()))
        total, available = memory["MemTotal"], memory.get("MemAvailable")
        before = linux_cpu()
        time.sleep(.15)
        after = linux_cpu()
        elapsed = sum(after) - sum(before)
        if elapsed > 0:
            cpu_percent = round(100 * (1 - ((after[3] + after[4]) - (before[3] + before[4])) / elapsed), 1)
    disk = shutil.disk_usage(root)
    result = subprocess.run(["sh", "-c", f"unit=mimi-cloud-{shlex.quote(job_id)}\n" + _RUNTIME_FUNCTIONS + "service_pid"],
                            capture_output=True, text=True, timeout=5, check=False)
    pid = result.stdout.strip()
    seconds = None
    if result.returncode == 0 and pid.isdecimal() and int(pid) > 1:
        ps = subprocess.run(["ps", "-o", "etime=", "-p", pid], capture_output=True, text=True, timeout=5, check=False)
        elapsed = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", ps.stdout.strip())
        if ps.returncode == 0 and elapsed:
            days, hours, minutes, secs = (int(n or 0) for n in elapsed.groups())
            seconds = ((days * 24 + hours) * 60 + minutes) * 60 + secs
    # A socket is an observed display, not a readiness assertion about the WPE session.
    displays = [*Path("/tmp/.X11-unix").glob("X*"), *Path(f"/run/user/{os.getuid()}").glob("wayland-*")]
    return {"cpu_count": os.cpu_count(), "cpu_percent": cpu_percent,
            "memory_total_bytes": total, "memory_available_bytes": available,
            "disk_total_bytes": disk.total, "disk_used_bytes": disk.used,
            "runtime_uptime_seconds": seconds, "service_running": seconds is not None,
            "display_present": (sys.platform == "darwin" or any(path.is_socket() for path in displays)),
            "observed_at": _utc_now_iso()}


_REMOTE_BROWSER_OPS = frozenset({"open", "status", "frame", "takeover", "release", "renew", "input", "disconnect", "pointer-events"})


def serve_runtime_request() -> None:
    """SSH-side adapter to the canonical loopback Harness and its SessionDB/SSE routes."""
    import sys
    from .chat_cli import HostSessionClient
    from .mimi_run_control import normalize_run_status

    def send(value):
        print(json.dumps(value, ensure_ascii=False), flush=True)

    request = json.loads(sys.stdin.buffer.read(1024 * 1024 + 1))
    op = request["operation"]
    state = Path(sys.argv[1]) / "state"
    if op == "pair_key":
        send({"result": (state / "authority/cloud-device.pub").read_text()})
        return
    if op == "pair_signature":
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        challenge = base64.b64decode(request["challenge"], validate=True)
        if len(challenge) > 4096 or b"|mimi-cloud-pairing|" not in challenge:
            raise ValueError("invalid_cloud_pairing_challenge")
        key = serialization.load_pem_private_key((state / "authority/cloud-device.pem").read_bytes(), password=None)
        send({"result": base64.urlsafe_b64encode(key.sign(challenge, ec.ECDSA(hashes.SHA256()))).decode()})
        return
    client = HostSessionClient(state_root=state, timeout=90)
    client.authenticate()
    if op == "submit":
        session = client.create_session(title="Mimi managed remote task")
        sid = (session.get("session") or {}).get("id") or session.get("id")
        if not isinstance(sid, str) or not sid:
            raise ValueError("remote_session_missing")
        send({"session_id": sid})

        def event(frame):
            send({"session_id": sid, "run_id": frame["run_id"], "event": frame})

        run = client.submit_turn(sid, request["goal"], event_emitter=event)
        send({"result": {"session_id": sid, "run_id": run["run_id"],
                         "status": normalize_run_status(run["status"]), "plain_text": run["plain_text"]}})
    elif op == "read":
        sid, rid = request["session_id"], request["run_id"]
        snapshot = client.get_run(sid, rid)
        status = snapshot.get("canonical_status") or normalize_run_status(snapshot.get("status"), payload=snapshot)
        result = {"session_id": sid, "run_id": rid, "status": status}
        if status in ("completed", "cancelled", "failed"):
            result["plain_text"] = client.subscribe_run(sid, rid)["plain_text"]
        send({"result": result})
    elif op == "stop":
        send({"result": client.stop_run(request["session_id"], request["run_id"], request_key=request["stop_id"])})
    elif op in _REMOTE_BROWSER_OPS:
        body = request["body"]
        if op in ("open", "frame"):
            path = "/api/features/desktop_target/runtime_stream"
            body = {"session_id": request["session_id"], "operation": op, "body": body}
        else:
            path = "/api/features/browser_runtime/" + ("pointer/events" if op == "pointer-events" else op)
        status, value, _ = client._request_json("POST", path, body)
        send({"status": status, "result": value})
    else:
        raise ValueError("remote_operation_invalid")


class CloudOnboardingManager:
    """Manages BYO host import, idempotent install/rollback, cloud purchase orders, and restart recovery."""

    def __init__(
        self,
        *,
        state_path: str | Path,
        runner: CommandRunner = _default_runner,
        attestation_registry: DeviceAttestationRegistry | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self._runner = runner
        self._attestation = attestation_registry or DeviceAttestationRegistry()
        self._lock = threading.RLock()
        self._installing: set[str] = set()
        self._state: dict[str, Any] = {
            "schema": "mimi-cloud-onboarding/1",
            "mode": "unconfigured",  # "unconfigured" | "local_only_skipped" | "connected"
            "hosts": {},
            "install_jobs": {},
            "orders": {},
            "cps_referral": None,
            "cps_receipts": {},
            "updated_at": _utc_now_iso(),
        }
        if self.state_path.is_file():
            self._load_locked()

    def _load_locked(self) -> None:
        loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            self._state.update(loaded)
        self._state.setdefault("cps_referral", None)
        self._state.setdefault("cps_receipts", {})

    def _persist_locked(self) -> None:
        self._state["updated_at"] = _utc_now_iso()
        _atomic_write_json(self.state_path, self._state)

    def skip_onboarding(self) -> dict[str, Any]:
        """Allow user to skip remote onboarding while keeping local mode fully functional."""
        with self._lock:
            self._state["mode"] = "local_only_skipped"
            self._persist_locked()
            return {
                "mode": "local_only_skipped",
                "local_features_available": True,
                "always_on_when_host_off": False,
            }

    def get_state_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._state))

    # --- BYO Host Import, Idempotent Install & Rollback ---

    @staticmethod
    def _normalize_install_dir(remote_install_dir: str) -> str:
        raw = str(remote_install_dir or "").strip().rstrip("/")
        if (not re.fullmatch(r"(?:~/|/)[a-zA-Z0-9_. -]+(?:/[a-zA-Z0-9_. -]+)*", raw)
                or any(part in (".", "..") for part in raw.split("/"))):
            raise CloudOnboardingError(
                "E_UNSAFE_INSTALL_DIR",
                f"Unsafe remote_install_dir refused: {remote_install_dir!r}",
            )
        return raw

    @staticmethod
    def _is_safe_owned_path(path: str, install_dir: str) -> bool:
        if not isinstance(path, str):
            return False
        norm = path.strip().rstrip("/")
        if not norm or norm in ("/", "~", ".", "..", "$HOME"):
            return False
        if "/../" in f"/{norm}/" or norm.startswith("../") or norm.endswith("/.."):
            return False
        # Must be equal to the dedicated install_dir or strictly nested inside it (never a parent!)
        return norm == install_dir or norm.startswith(f"{install_dir}/")

    def _build_owned_rollback_cmd(
        self,
        install_dir: str,
        owned_paths: Sequence[str],
        *,
        requested_paths: Sequence[str] | None = None,
    ) -> tuple[str, list[str]]:
        owned_set = [p for p in owned_paths if self._is_safe_owned_path(p, install_dir)]
        targets = list(requested_paths) if requested_paths is not None else list(owned_set)
        for p in targets:
            if p not in owned_set or not self._is_safe_owned_path(p, install_dir):
                raise CloudOnboardingError(
                    "E_ROLLBACK_UNOWNED_PATH_FORBIDDEN",
                    f"Refusing to delete non-owned or parent path during rollback: {p!r}",
                    details={"path": p, "owned_paths": list(owned_set)},
                )
        file_targets = [p for p in targets if p.endswith("/.installed") or p != install_dir and not p.endswith("/state")]
        dir_targets = [p for p in targets if p not in file_targets]
        # Delete deepest directories first via rmdir (never rm -rf!).
        dir_targets.sort(key=len, reverse=True)
        cmds: list[str] = []
        if file_targets:
            cmds.append("rm -f " + " ".join(_remote_path(p) for p in file_targets))
        if dir_targets:
            cmds.append("rmdir " + " ".join(_remote_path(p) for p in dir_targets) + " 2>/dev/null || true")
        if not cmds:
            raise CloudOnboardingError("E_ROLLBACK_EMPTY_MANIFEST", "No owned paths recorded for rollback")
        return " && ".join(cmds), targets

    def rollback_install_job(
        self,
        spec: HostImportSpec,
        job_id: str,
        *,
        requested_paths: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Explicitly roll back ONLY paths recorded in the install job's owned_paths manifest."""
        with self._lock:
            job = self._state["install_jobs"].get(job_id)
            if job is None:
                raise CloudOnboardingError("E_JOB_NOT_FOUND", f"Unknown install job: {job_id!r}")
            install_dir = self._normalize_install_dir(job.get("remote_install_dir") or spec.remote_install_dir)
            owned_paths = list(job.get("owned_paths") or ())
            if job["host_key"] != self._host_key(spec):
                raise CloudOnboardingError("E_ROLLBACK_HOST_MISMATCH", "Install job belongs to a different host")
            if job_id in self._installing:
                raise CloudOnboardingError("E_INSTALL_IN_PROGRESS", "Install is still in progress")

        if owned_paths or requested_paths is not None or not job.get("runtime_dir"):
            cleanup_cmd, validated_targets = self._build_owned_rollback_cmd(
                install_dir, owned_paths, requested_paths=requested_paths,
            )
            if job.get("runtime_dir"):
                if validated_targets != owned_paths:
                    raise CloudOnboardingError("E_ROLLBACK_PARTIAL_RUNTIME", "Roll back the complete runtime unit")
                self._check_pin(spec, job)
                cleanup_cmd = _runtime_script(job["runtime_dir"], job_id, "rollback")
            result = self._runner(build_strict_ssh_argv(spec, cleanup_cmd), timeout=30.0)
            if result.returncode != 0:
                raise CloudOnboardingError("E_ROLLBACK_FAILED", f"Owned-path rollback failed (exit {result.returncode})")
        else:
            # The journal had not authorized a remote write before interruption.
            validated_targets = []
        with self._lock:
            job = self._state["install_jobs"][job_id]
            job["state"] = "rolled_back"
            job["rolled_back_paths"] = validated_targets
            job["finished_at"] = _utc_now_iso()
            host = self._state["hosts"].get(job["host_key"])
            if host and host.get("job_id") == job_id:
                host.update(status="rolled_back", install_complete=False, health_verified=False)
            self._persist_locked()
        return {"job_id": job_id, "state": "rolled_back", "rolled_back_paths": validated_targets}

    def verify_host_health(
        self,
        spec: HostImportSpec,
        *,
        health_probe_cmd: str,
    ) -> dict[str, Any]:
        """Execute a real remote health probe command requiring exit 0 and explicit `health_ok` marker."""
        if not isinstance(health_probe_cmd, str) or not health_probe_cmd.strip():
            raise CloudOnboardingError("E_INVALID_HEALTH_PROBE", "health_probe_cmd is required")
        res = self._runner(build_strict_ssh_argv(spec, health_probe_cmd), timeout=15.0)
        stdout = (res.stdout or "").strip()
        if res.returncode != 0 or "health_ok" not in stdout:
            raise CloudOnboardingError(
                "E_REMOTE_HEALTH_FAILED",
                f"Remote health probe failed (rc={res.returncode}): {stdout or (res.stderr or '').strip()}",
                details={"returncode": res.returncode, "stdout": stdout},
            )
        return {"healthy": True, "marker": "health_ok", "stdout": stdout}

    def import_and_install_host(
        self,
        spec: HostImportSpec,
        *,
        observed_host_key_sha256: str | None = None,
        device_public_key_pem: str | bytes | None = None,
        device_algorithm: str = "ecdsa-p256",
        workspace_id: str = "ws-cloud-default",
        principal: str = "owner",
        profile: str = "default",
        health_probe_cmd: str | None = None,
        require_health_ok: bool = False,
    ) -> dict[str, Any]:
        """Verify pinned SSH host key, probe remote capabilities, run idempotent install, and pair device.

        Rolls back ONLY paths recorded in this install job's owned_paths manifest if any step fails.
        """
        install_dir = self._normalize_install_dir(spec.remote_install_dir)
        pin_info = verify_ssh_host_key_pinning(
            spec,
            observed_host_key_sha256=observed_host_key_sha256,
            runner=self._runner,
        )
        host_key = self._host_key(spec)
        job_id = f"inst-{secrets.token_hex(8)}"

        with self._lock:
            existing = self._state["hosts"].get(host_key)
            if existing and existing.get("install_complete") and existing.get("job_id"):
                self._check_pin(spec, existing, pin_info=pin_info)
                return {
                    "status": "ready",
                    "idempotent_noop": True,
                    "already_installed": True,
                    "host_key": host_key,
                    "job_id": existing["job_id"],
                    "paired_device_id": existing.get("paired_device_id"),
                    "security_tier": existing.get("security_tier", TIER_UNVERIFIED),
                    "health_verified": bool(existing.get("health_verified", False)),
                    "pin_info": pin_info,
                }
            if any(job["host_key"] == host_key and job["state"] in ("in_progress", "rollback_failed")
                   for job in self._state["install_jobs"].values()):
                raise CloudOnboardingError("E_INSTALL_UNRECONCILED", "Previous install must be reconciled")
            runtime_dir = f"{install_dir}/{job_id}"
            self._state["install_jobs"][job_id] = {
                "job_id": job_id,
                "host_key": host_key,
                "remote_install_dir": install_dir,
                "runtime_dir": runtime_dir,
                "ssh_fingerprints": pin_info["fingerprints"],
                "state": "in_progress",
                "applied_steps": [],
                "owned_paths": [],
                "started_at": _utc_now_iso(),
            }
            self._persist_locked()
            self._installing.add(job_id)

        owned_paths: list[str] = []
        try:
            # Step 1: Probe remote OS / arch / security controls
            probe_cmd = "uname -s && uname -m && (fdesetup status 2>/dev/null || lsblk -o NAME,FSTYPE 2>/dev/null || true)"
            probe_res = self._runner(build_strict_ssh_argv(spec, probe_cmd), timeout=15.0)
            if probe_res.returncode != 0:
                raise CloudOnboardingError(
                    "E_REMOTE_PROBE_FAILED",
                    f"Remote capability probe failed: {probe_res.stderr.strip()}",
                )
            lines = [ln.strip() for ln in (probe_res.stdout or "").splitlines() if ln.strip()]
            if len(lines) < 2 or lines[0].lower() not in ("darwin", "linux"):
                raise CloudOnboardingError("E_REMOTE_OS_UNSUPPORTED", "Mimi remote runtime requires Linux or macOS")
            remote_os, remote_arch = (line.lower() for line in lines[:2])
            out_lower = (probe_res.stdout or "").lower()

            if remote_os == "darwin":
                tier_cls = classify_security_tier(
                    {
                        "os_name": "darwin",
                        "arch": remote_arch,
                        "filevault_enabled": "filevault is on" in out_lower,
                        "sip_enabled": "status: enabled" in out_lower,
                        "ssv_sealed": "snapshot sealed: yes" in out_lower,
                    },
                    host_kind="mac_local",
                )
            else:
                has_luks = "crypto_luks" in out_lower or "dm-crypt" in out_lower
                tier_cls = classify_security_tier(
                    {"os_name": "linux", "arch": remote_arch},
                    host_kind="generic_vps",
                    vps_disk_encrypted=has_luks,
                    vps_ssh_pinned=True,
                )

            suffix = "plist" if remote_os == "darwin" else "service"
            unit_path = f"{runtime_dir}/mimi-cloud-{job_id}.{suffix}"
            self._record_owned_paths(job_id, owned_paths, [unit_path])
            self._run_runtime(spec, job_id, runtime_dir, "install", timeout=300)
            self._record_job_step(job_id, "install_runtime")
            health = self._run_runtime(spec, job_id, runtime_dir, "health", timeout=65)
            if health_probe_cmd is not None:
                self.verify_host_health(spec, health_probe_cmd=health_probe_cmd)
            self._record_job_step(job_id, "verify_readiness")

            paired_device_id = None
            if device_public_key_pem is not None:
                paired_device_id = spec.device_id or f"dev-{job_id}"
                if self._attestation.get_device(paired_device_id) is not None:
                    raise CloudOnboardingError("E_REMOTE_PAIR_CONFLICT", "Remote device id is already registered")
                self._attestation.register_device(
                    device_id=paired_device_id,
                    principal=principal,
                    profile=profile,
                    workspace_id=workspace_id,
                    algorithm=device_algorithm,
                    public_key_pem=device_public_key_pem,
                    key_backing="keychain_software_fallback",
                    entitlement_verified=False,
                    label=host_key,
                )

            with self._lock:
                self._state["mode"] = "connected"
                self._state["hosts"][host_key] = {
                    "host_key": host_key,
                    "host": spec.host,
                    "port": spec.port,
                    "username": spec.username,
                    "role": spec.role,
                    "remote_os": remote_os,
                    "remote_arch": remote_arch,
                    "remote_install_dir": spec.remote_install_dir,
                    "security_tier": tier_cls.tier,
                    "security_classification": tier_cls.to_dict(),
                    "ssh_pinned": True,
                    "ssh_fingerprints": pin_info["fingerprints"],
                    "paired_device_id": paired_device_id,
                    "health_verified": True,
                    "job_id": job_id,
                    "runtime_dir": health["root"],
                    "service_pid": health["pid"],
                    "provider": health["provider"],
                    "confidential_compute_verified": False,
                    "owned_paths": list(owned_paths),
                    "install_complete": True,
                    "status": "ready",
                    "updated_at": _utc_now_iso(),
                }
                self._state["install_jobs"][job_id]["state"] = "completed"
                self._state["install_jobs"][job_id]["finished_at"] = _utc_now_iso()
                self._persist_locked()

            return {
                "status": "ready",
                "idempotent_noop": False,
                "already_installed": False,
                "host_key": host_key,
                "job_id": job_id,
                "security_tier": tier_cls.tier,
                "paired_device_id": paired_device_id,
                "health_verified": True,
                "service_pid": health["pid"],
                "owned_paths": list(owned_paths),
                "pin_info": pin_info,
            }

        except BaseException as exc:
            # Interrupted or failed install: roll back ONLY paths recorded in owned_paths manifest
            rollback_ok = True
            cleanup_errors: list[str] = []
            rolled_back_paths: list[str] = []
            if owned_paths:
                try:
                    self._check_pin(spec, {"ssh_fingerprints": pin_info["fingerprints"]})
                    cleanup_cmd = _runtime_script(runtime_dir, job_id, "rollback")
                    c_res = self._runner(build_strict_ssh_argv(spec, cleanup_cmd), timeout=30.0)
                    if c_res.returncode == 0:
                        rolled_back_paths = list(owned_paths)
                    if c_res.returncode != 0:
                        rollback_ok = False
                        cleanup_errors.append(c_res.stderr.strip() or f"rc={c_res.returncode}")
                except Exception as c_exc:
                    rollback_ok = False
                    cleanup_errors.append(str(c_exc))

            with self._lock:
                job = self._state["install_jobs"].get(job_id, {})
                job["state"] = "rolled_back" if rollback_ok else "rollback_failed"
                job["error"] = str(exc)
                job["cleanup_errors"] = cleanup_errors
                job["rolled_back_paths"] = rolled_back_paths
                job["finished_at"] = _utc_now_iso()
                self._state["install_jobs"][job_id] = job
                self._persist_locked()
            raise
        finally:
            with self._lock:
                self._installing.discard(job_id)

    @staticmethod
    def _host_key(spec: HostImportSpec) -> str:
        return f"{spec.username}@{spec.host}:{spec.port}"

    def _check_pin(self, spec: HostImportSpec, record: Mapping[str, Any], *, pin_info=None) -> None:
        pin = pin_info or verify_ssh_host_key_pinning(spec, runner=self._runner)
        if set(pin["fingerprints"]) != set(record.get("ssh_fingerprints", ())):
            raise SSHHostKeyError("E_SSH_HOST_KEY_MISMATCH", "Installed runtime's SSH pin changed")

    def installed_runtime(self, spec: HostImportSpec, job_id: str) -> dict[str, Any]:
        with self._lock:
            host = dict(self._state["hosts"].get(self._host_key(spec)) or {})
        if not host.get("install_complete") or not host.get("runtime_dir") or host.get("job_id") != job_id:
            raise CloudOnboardingError("E_RUNTIME_NOT_INSTALLED", "No verified Mimi runtime for this install job")
        return host

    def record_runtime_pairing(self, spec, job_id, device_id):
        with self._lock:
            host = self.installed_runtime(spec, job_id)
            self._state["hosts"][host["host_key"]]["paired_device_id"] = device_id
            self._persist_locked()

    def _run_runtime(self, spec, job_id, runtime_dir, operation, *, timeout):
        res = self._runner(build_strict_ssh_argv(spec, _runtime_script(runtime_dir, job_id, operation)), timeout=timeout)
        code = "E_REMOTE_HEALTH_FAILED" if operation == "health" else "E_REMOTE_" + operation.upper() + "_FAILED"
        if res.returncode != 0:
            raise CloudOnboardingError(code, f"Remote Mimi {operation} failed (SSH exit {res.returncode})")
        if operation in ("start", "health"):
            match = re.search(
                r"^health_ok pid=([1-9][0-9]+|[2-9]) provider=(byo_ssh|tencent_cloud|other_cloud) root=(/[^\r\n]+)$",
                res.stdout or "", re.M)
            if not match or not match[3].endswith("/" + job_id):
                raise CloudOnboardingError("E_REMOTE_HEALTH_FAILED", "Missing service PID and /api/health readback")
            return {"status": "running", "pid": int(match[1]), "provider": match[2], "root": match[3]}
        if operation == "stop" and "stopped" not in (res.stdout or "").splitlines():
            raise CloudOnboardingError(code, "Missing service stop readback")
        return {"status": "stopped"} if operation == "stop" else {}

    def control_runtime(self, spec: HostImportSpec, job_id: str, operation: str) -> dict[str, Any]:
        if operation not in ("start", "stop"):
            raise ValueError("Invalid service operation")
        with self._lock:
            host = self.installed_runtime(spec, job_id)
            self._check_pin(spec, host)
            result = self._run_runtime(spec, job_id, host["runtime_dir"], operation, timeout=70)
            self._state["hosts"][host["host_key"]].update(
                status=result["status"], service_pid=result.get("pid"),
                health_verified=operation == "start", updated_at=_utc_now_iso(),
            )
            self._persist_locked()
            return {k: v for k, v in result.items() if k in ("status", "pid")}

    @staticmethod
    def _runtime_python_command() -> str:
        return (
            'set -e; cd "$HOME/.local/share/mimi-release"; '
            'backend="$PWD"; if [ -d backend/deploy/mimi_cli ]; then backend="$PWD/backend"; fi; '
            'export PYTHONPATH="$backend:$backend/core"; '
            'python=.venv/bin/python; if [ ! -x "$python" ]; then python=python3; fi; '
        )

    def runtime_request_argv(self, spec: HostImportSpec, host: Mapping[str, Any]) -> list[str]:
        self._check_pin(spec, host)
        root = shlex.quote(host["runtime_dir"])
        return build_strict_ssh_argv(spec,
            self._runtime_python_command() + 'exec "$python" -c ' +
            shlex.quote("from deploy.mimi_cli.cloud_onboarding import serve_runtime_request; serve_runtime_request()") +
            f" {root}")

    def request_runtime(self, spec, host, request):
        data = json.dumps(request, ensure_ascii=False)
        if len(data.encode()) > 1024 * 1024:
            raise ValueError("remote_request_too_large")
        proc = subprocess.run(self.runtime_request_argv(spec, host), input=data,
                              capture_output=True, text=True, timeout=35, check=False)
        if proc.returncode:
            raise CloudOnboardingError("E_RUNTIME_REQUEST_FAILED", "Remote Mimi request unavailable")
        return json.loads(proc.stdout)

    def probe_runtime(self, spec: HostImportSpec, job_id: str) -> dict[str, Any]:
        host = self.installed_runtime(spec, job_id)
        self._check_pin(spec, host)
        root = shlex.quote(host["runtime_dir"])
        cmd = self._runtime_python_command() + 'exec "$python" -c ' + shlex.quote(
            "from deploy.mimi_cli.cloud_onboarding import runtime_metrics; import json,sys; "
            "print(json.dumps(runtime_metrics(sys.argv[1], sys.argv[2])))"
        ) + f" {root} {shlex.quote(job_id)}"
        res = self._runner(build_strict_ssh_argv(spec, cmd), timeout=15)
        if res.returncode:
            raise CloudOnboardingError("E_REMOTE_PROBE_FAILED", "Remote metrics unavailable")
        try:
            return json.loads(res.stdout)
        except ValueError:
            raise CloudOnboardingError("E_REMOTE_PROBE_FAILED", "Invalid remote metrics response") from None

    def _record_owned_paths(self, job_id: str, owned_paths: list[str], new_paths: Sequence[str]) -> None:
        with self._lock:
            job = self._state["install_jobs"][job_id]
            for p in new_paths:
                if p not in owned_paths:
                    owned_paths.append(p)
                if p not in job["owned_paths"]:
                    job["owned_paths"].append(p)
            self._persist_locked()

    def _record_job_step(self, job_id: str, step: str) -> None:
        with self._lock:
            job = self._state["install_jobs"][job_id]
            job["applied_steps"].append(step)
            self._persist_locked()

    # --- Cloud Purchase Advisor & Duplicate-Purchase Guard ---

    def create_purchase_intent(
        self,
        *,
        intent_key: str,
        provider: str,
        sku_id: str,
        region: str,
        billing_cycle: str = "monthly",
        cps: CPSDisclosureConfig | None = None,
    ) -> dict[str, Any]:
        """Create an idempotent cloud purchase intent awaiting user payment (never auto-buys)."""
        if billing_cycle != "monthly":
            raise CloudOnboardingError("E_LONG_TERM_LOCKIN_FORBIDDEN", "Only monthly billing is supported by default")

        with self._lock:
            # Guard against duplicate purchase if same intent_key is active or UNKNOWN
            for existing in self._state["orders"].values():
                if existing.get("intent_key") == intent_key:
                    state = existing.get("status")
                    if state == "UNKNOWN":
                        raise DuplicatePurchaseBlockedError(
                            "E_UNKNOWN_ORDER_RECONCILE_REQUIRED",
                            f"Order {existing['order_id']} for intent {intent_key!r} is UNKNOWN; "
                            "reconcile with provider before creating another purchase",
                            details={"existing_order": dict(existing)},
                        )
                    if state in ("AWAITING_USER_PAYMENT", "PENDING_READBACK", "CONFIRMED"):
                        return dict(existing)

            order_id = f"ord-{secrets.token_hex(8)}"
            order = {
                "order_id": order_id,
                "intent_key": intent_key,
                "provider": provider,
                "sku_id": sku_id,
                "region": region,
                "billing_cycle": billing_cycle,
                "status": "AWAITING_USER_PAYMENT",
                "requires_user_payment": True,
                "self_rented": False,
                "cps_disclosure": (cps or CPSDisclosureConfig()).disclosure_payload(),
                "created_at": _utc_now_iso(),
                "updated_at": _utc_now_iso(),
            }
            self._state["orders"][order_id] = order
            self._persist_locked()
            return dict(order)

    def submit_payment_readback(
        self,
        order_id: str,
        *,
        provider_probe: Callable[[str], Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Verify user-completed payment via provider readback; timeout/error marks UNKNOWN (blocks retry)."""
        with self._lock:
            order = self._state["orders"].get(order_id)
            if order is None:
                raise CloudOnboardingError("E_ORDER_NOT_FOUND", f"Unknown order_id {order_id!r}")
            order["status"] = "PENDING_READBACK"
            self._persist_locked()

        try:
            readback = provider_probe(order_id)
            provider_status = str(readback.get("status") or "").upper()
        except (TimeoutError, subprocess.TimeoutExpired, OSError, RuntimeError) as exc:
            with self._lock:
                order = self._state["orders"][order_id]
                order["status"] = "UNKNOWN"
                order["last_error"] = str(exc)
                order["updated_at"] = _utc_now_iso()
                self._persist_locked()
                return dict(order)

        with self._lock:
            order = self._state["orders"][order_id]
            if provider_status == "CONFIRMED":
                order["status"] = "CONFIRMED"
                order["instance_id"] = readback.get("instance_id")
            elif provider_status in ("FAILED", "CANCELLED"):
                order["status"] = provider_status
            else:
                order["status"] = "UNKNOWN"
            order["updated_at"] = _utc_now_iso()
            self._persist_locked()
            return dict(order)

    def reconcile_order(
        self,
        order_id: str,
        *,
        provider_probe: Callable[[str], Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Reconcile an UNKNOWN order against provider readback before permitting new purchase."""
        return self.submit_payment_readback(order_id, provider_probe=provider_probe)

    # --- BZ05 / BZ06: Tencent Cloud CPS Configuration, Advisor & Confirmed Receipt Accounting ---

    def configure_tencent_cps_referral(
        self,
        referral: TencentCPSReferral,
        *,
        resolved_redirect_url: str | None = None,
    ) -> dict[str, Any]:
        """Validate and persist a user-authorized Tencent Cloud CPS referral config (or WAIT_REFERRAL)."""
        evaluated = referral.evaluate(
            commercial_recommendations_enabled=True,
            resolved_redirect_url=resolved_redirect_url,
        )
        record = {
            "enabled": referral.enabled,
            "referral_url": evaluated.get("referral_url"),
            "product": referral.product.strip().lower(),
            "region": referral.region.strip().lower(),
            "channel_type": referral.channel_type,
            "authorized_by_user": referral.authorized_by_user,
            "real_name_verified_individual": referral.real_name_verified_individual,
            "partner_authorization_verified": referral.partner_authorization_verified,
            "status": evaluated["status"],
            "updated_at": _utc_now_iso(),
        }
        with self._lock:
            self._state["cps_referral"] = record
            self._persist_locked()
        return evaluated

    def get_tencent_advisor_view(
        self,
        *,
        skus: Sequence[CloudSKUOption],
        product: str = "cvm",
        region: str = "ap-shanghai",
        official_services_store: Any | None = None,
        commercial_recommendations_enabled: bool = True,
        resolved_redirect_url: str | None = None,
    ) -> dict[str, Any]:
        """Build the Tencent Cloud advisor view using persisted CPS referral state and Pure/settings state."""
        with self._lock:
            saved = self._state.get("cps_referral")
        referral: TencentCPSReferral | None = None
        if isinstance(saved, Mapping):
            referral = TencentCPSReferral(
                enabled=bool(saved.get("enabled", False)),
                referral_url=saved.get("referral_url"),
                product=str(saved.get("product") or product),
                region=str(saved.get("region") or region),
                channel_type=str(saved.get("channel_type") or "personal_cps"),
                authorized_by_user=bool(saved.get("authorized_by_user", False)),
                real_name_verified_individual=bool(saved.get("real_name_verified_individual", False)),
                partner_authorization_verified=bool(saved.get("partner_authorization_verified", False)),
            )
        return build_tencent_cloud_advisor_plan(
            skus=skus,
            referral=referral,
            product=product,
            region=region,
            commercial_recommendations_enabled=commercial_recommendations_enabled,
            official_services_store=official_services_store,
            resolved_redirect_url=resolved_redirect_url,
        )

    @staticmethod
    def _parse_micro_units(
        *,
        commission_amount_micros: int | None = None,
        commission_amount: Decimal | str | int | None = None,
    ) -> int:
        if isinstance(commission_amount_micros, float) or isinstance(commission_amount, float):
            raise CloudOnboardingError(
                "E_FLOAT_CURRENCY_FORBIDDEN",
                "Float commission values are forbidden; use integer micro-units or Decimal",
            )
        if commission_amount_micros is not None:
            if type(commission_amount_micros) is not int or commission_amount_micros < 0:
                raise CloudOnboardingError(
                    "E_INVALID_COMMISSION_AMOUNT",
                    f"commission_amount_micros must be a non-negative int, got {commission_amount_micros!r}",
                )
            return commission_amount_micros
        if commission_amount is None:
            raise CloudOnboardingError("E_INVALID_COMMISSION_AMOUNT", "Commission amount is required")
        try:
            dec = commission_amount if isinstance(commission_amount, Decimal) else Decimal(str(commission_amount).strip())
        except (InvalidOperation, ValueError) as exc:
            raise CloudOnboardingError("E_INVALID_COMMISSION_AMOUNT", f"Invalid commission amount: {commission_amount!r}") from exc
        if not dec.is_finite() or dec < 0:
            raise CloudOnboardingError("E_INVALID_COMMISSION_AMOUNT", f"Non-finite or negative commission amount: {commission_amount!r}")
        micros = int((dec * Decimal(1_000_000)).to_integral_value(rounding=ROUND_HALF_UP))
        return micros

    def record_confirmed_cps_receipt(
        self,
        *,
        receipt_id: str,
        order_id: str,
        channel_type: str = "personal_cps",
        commission_amount_micros: int | None = None,
        commission_amount: Decimal | str | int | None = None,
        currency: str = "CNY",
        receipt_source: str = "confirmed_cps_receipt",
        confirmed: bool = True,
        estimated_from_clicks: bool = False,
        settled_at: str | None = None,
        provider: str = "tencent_cloud",
    ) -> dict[str, Any]:
        """Record confirmed CPS commission ONLY from an actual CPS receipt (rejects click estimates)."""
        if not isinstance(receipt_id, str) or not receipt_id.strip():
            raise CloudOnboardingError("E_INVALID_RECEIPT_ID", "receipt_id must be a non-empty string")
        if not isinstance(order_id, str) or not order_id.strip():
            raise CloudOnboardingError("E_INVALID_ORDER_ID", "order_id must be a non-empty string")
        if channel_type not in ("personal_cps", "enterprise_partner"):
            raise CloudOnboardingError("E_CPS_INVALID_CHANNEL_TYPE", f"Invalid channel_type: {channel_type!r}")
        if estimated_from_clicks or not confirmed or receipt_source != "confirmed_cps_receipt":
            raise CloudOnboardingError(
                "E_CPS_CLICK_ESTIMATE_FORBIDDEN",
                "Only confirmed CPS receipts (`receipt_source='confirmed_cps_receipt'`, `confirmed=True`) may be recorded; "
                "click-estimate entries are strictly rejected",
            )
        if not isinstance(currency, str) or not currency.strip():
            raise CloudOnboardingError("E_INVALID_CURRENCY", "currency must be a non-empty string")

        micros = self._parse_micro_units(
            commission_amount_micros=commission_amount_micros,
            commission_amount=commission_amount,
        )
        rid = receipt_id.strip()
        cur = currency.strip().upper()
        entry = {
            "receipt_id": rid,
            "order_id": order_id.strip(),
            "provider": provider,
            "channel_type": channel_type,
            "commission_amount_micros": micros,
            "commission_decimal": str((Decimal(micros) / Decimal(1_000_000)).quantize(Decimal("0.000001"))),
            "currency": cur,
            "receipt_source": "confirmed_cps_receipt",
            "confirmed": True,
            "estimated_from_clicks": False,
            "settled_at": settled_at or _utc_now_iso(),
            "recorded_at": _utc_now_iso(),
        }

        with self._lock:
            existing = self._state["cps_receipts"].get(rid)
            if existing is not None:
                if (
                    existing.get("order_id") == entry["order_id"]
                    and existing.get("commission_amount_micros") == entry["commission_amount_micros"]
                    and existing.get("currency") == entry["currency"]
                ):
                    return dict(existing)
                raise CloudOnboardingError(
                    "E_CPS_RECEIPT_CONFLICT",
                    f"Receipt {rid!r} already exists with conflicting details",
                )
            self._state["cps_receipts"][rid] = entry
            self._persist_locked()
            return dict(entry)

    def get_confirmed_cps_summary(self) -> dict[str, Any]:
        """Return confirmed CPS commission totals per currency in exact micro-units & Decimal strings."""
        with self._lock:
            receipts = list(self._state.get("cps_receipts", {}).values())
        totals_micros: dict[str, int] = {}
        for item in receipts:
            cur = str(item.get("currency") or "CNY")
            totals_micros[cur] = totals_micros.get(cur, 0) + int(item.get("commission_amount_micros", 0))
        totals_decimal = {
            cur: str((Decimal(val) / Decimal(1_000_000)).quantize(Decimal("0.000001")))
            for cur, val in totals_micros.items()
        }
        return {
            "receipt_count": len(receipts),
            "totals_micros": totals_micros,
            "totals_decimal": totals_decimal,
            "receipts": [dict(r) for r in receipts],
        }


CloudOnboarding = CloudOnboardingManager

