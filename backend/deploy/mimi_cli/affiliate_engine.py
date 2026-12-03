"""V18 Section 5 & 6: Unified Cross-Platform Affiliate & Cloud Execution Environment Coordinator.

Design invariants:
- Single unified engine driven by declarative `AffiliateProgramSpec` metadata; zero per-adapter
  duplicated commercial logic across domestic, international, SEA, Korea, global networks,
  delivery, ride, cloud PC, and future reserved (`travel`, `hotel`, `saas`) channels.
- Fail-closed commercial authorization: unconfigured/unapproved programs return
  `WAIT_COMMERCIAL_AUTH` (or `WAIT_REFERRAL` for `tencent_cloud_cps`) and NEVER fabricate
  commission rates or fake tracking links.
- Mimi Pure mode (`pure_mode=True`) strips all affiliate/tracking parameters, returns clean
  direct merchant URLs (`affiliate_applied=False`), and preserves identical natural organic
  offer ranking regardless of commission rates.
- Strict SQLite (`sqlite3`, WAL mode) ledger status separation:
  `ESTIMATED` vs `CONFIRMED` vs `SETTLED_PAID` vs `CLAWED_BACK`.
  Estimated commissions are NEVER presented as confirmed or paid; integer micro-units only.
- Section 5 Execution Environment convergence (`local_pc`, `byo_server`, `tencent_cloud_direct`)
  reuses `cloud_onboarding.py`, `official_services.py`, and `mac_confidential.py`:
  zero server reselling, no Mimi Cloud subscription, iOS third-party cloud promo gated behind
  `ios_cloud_promo_enabled=False` (`WAIT_APPLE_REVIEW_CONFIRMATION`), and ordinary VMs tagged
  `confidential_compute_verified=False` unless hardware attestation is verified.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
from typing import Any, Callable, Literal, Mapping, Protocol, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from deploy.mimi_cli.cloud_onboarding import (
    CPS_STATUS_WAIT_REFERRAL,
    CloudOnboardingError,
    CloudSKUOption,
    NEUTRAL_CLOUD_BUYING_ALTERNATIVES,
    TENCENT_NON_COMMISSION_OFFICIAL_URLS,
    TENCENT_PRODUCTS,
    TENCENT_REFERRAL_DISCLOSURE,
    TencentCPSReferral,
    build_tencent_cloud_advisor_plan,
    classify_tencent_region_channel,
)
from deploy.mimi_cli.mac_confidential import (
    TIER_GENERIC_VPS,
    TIER_HARDWARE_CVM,
    TIER_MAC_LOCAL_CONFIDENTIAL,
    TIER_UNVERIFIED,
)
from deploy.mimi_cli.official_services import (
    OfficialServicesConfigStore,
    is_commercial_surface_allowed,
)

# --- Status & Invariant Constants ---

LEDGER_STATUS_ESTIMATED = "ESTIMATED"
LEDGER_STATUS_CONFIRMED = "CONFIRMED"
LEDGER_STATUS_SETTLED_PAID = "SETTLED_PAID"
LEDGER_STATUS_CLAWED_BACK = "CLAWED_BACK"

VALID_LEDGER_STATUSES: frozenset[str] = frozenset(
    {
        LEDGER_STATUS_ESTIMATED,
        LEDGER_STATUS_CONFIRMED,
        LEDGER_STATUS_SETTLED_PAID,
        LEDGER_STATUS_CLAWED_BACK,
    }
)

AUTH_STATUS_AUTHORIZED = "AUTHORIZED"
AUTH_STATUS_WAIT_COMMERCIAL = "WAIT_COMMERCIAL_AUTH"
AUTH_STATUS_WAIT_REFERRAL = CPS_STATUS_WAIT_REFERRAL  # "WAIT_REFERRAL"
AUTH_STATUS_DISABLED_PURE = "DISABLED_BY_PURE_MODE"
AUTH_STATUS_UNSUPPORTED_REGION = "UNSUPPORTED_REGION"
AUTH_STATUS_SURFACE_DENIED = "COMMERCIAL_SURFACE_DENIED"

ONBOARDING_STATUSES = frozenset({
    "NOT_APPLIED", "APPLIED", "IN_REVIEW", "WAIT_COMMERCIAL_AUTH",
    "APPROVED", "REJECTED", "SUSPENDED",
})
EntityEligibility = Literal["individual_only", "enterprise_only", "both", "enterprise_for_high_api"]

TENCENT_PRODUCT_NAMES = {
    "cvm": "Cloud Virtual Machine (CVM)",
    "lighthouse": "Lighthouse",
    "cvd": "Cloud Virtual Desktop (CVD)",
}
TENCENT_CVD_PRODUCT_URLS = {
    "cn": "https://cloud.tencent.com/product/cvd",
    "intl": "https://intl.cloud.tencent.com/products/cvd",
}

IOS_CLOUD_PROMO_WAIT_STATUS = "WAIT_APPLE_REVIEW_CONFIRMATION"

# Never persist secret keys or raw user PII in SQLite auth metadata.
_FORBIDDEN_AUTH_FIELDS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "secret",
        "secret_key",
        "app_secret",
        "client_secret",
        "merchant_key",
        "private_key",
        "password",
        "access_token",
        "refresh_token",
        "bearer_token",
    }
)

# Generic affiliate/referral/UTM query parameters stripped in Pure mode or unapproved links.
GENERIC_AFFILIATE_PARAMS: frozenset[str] = frozenset(
    {
        "aff",
        "aff_id",
        "aff_short_key",
        "aff_sub",
        "aff_sub2",
        "af_click_lookback",
        "af_siteid",
        "aid",
        "ali_trackid",
        "ascsubtag",
        "awc",
        "awinaffid",
        "awinmid",
        "c",
        "campid",
        "cjevent",
        "click_id",
        "clickid",
        "clickref",
        "clicktrackinfo",
        "clk1",
        "cps",
        "cps_key",
        "cpssign",
        "cu",
        "customid",
        "customparameters",
        "duoduo_type",
        "from",
        "from_column",
        "invitecode",
        "irclickid",
        "irgwc",
        "jda_id",
        "laz_trackid",
        "linkcode",
        "linkid",
        "lptag",
        "mimi_attr",
        "mkcid",
        "mkevt",
        "mkrid",
        "mpid",
        "murl",
        "offer_id",
        "p",
        "pagekey",
        "pid",
        "promo",
        "promo_code",
        "raneaid",
        "ranmid",
        "ransiteid",
        "ref",
        "ref_",
        "refcode",
        "refer_page_name",
        "rid",
        "sid",
        "source",
        "spm",
        "sub_aff_id",
        "sub_id",
        "subid",
        "subid1",
        "subid2",
        "tag",
        "toolid",
        "traceid",
        "u1",
        "union_lens",
        "utm_campaign",
        "utm_content",
        "utm_medium",
        "utm_source",
        "utm_term",
        "via",
        "_x_ads_channel",
        "_x_ads_sub_channel",
    }
)

_REGION_DEFAULT_TENCENT_MAP: dict[str, str] = {
    "CN": "ap-shanghai",
    "HK": "ap-hongkong",
    "SG": "ap-singapore",
    "JP": "ap-tokyo",
    "KR": "ap-seoul",
    "US": "na-siliconvalley",
    "DE": "eu-frankfurt",
    "EU": "eu-frankfurt",
    "GLOBAL": "ap-singapore",
    "INTL": "ap-singapore",
}

_TENCENT_REFERRAL_PROGRAMS = frozenset({
    "tencent_cloud_cps", "tencent_cloud_intl_referral", "tencent_cloud_cvd",
})


class AffiliateError(RuntimeError):
    """Structured fail-closed error for affiliate & cloud environment operations."""

    def __init__(self, code: str, message: str, *, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def get_configurable_base_url(env_var: str = "MIMI_AFFILIATE_BASE_URL") -> str | None:
    """Return optional configured base URL from environment without hardcoding any domain."""
    raw = os.environ.get(env_var)
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise AffiliateError("E_INVALID_BASE_URL", f"{env_var} must be an HTTPS URL with valid hostname")
    return cleaned


def _parse_micros(
    *,
    amount_micros: int | None = None,
    amount: Decimal | str | int | None = None,
    allow_zero: bool = True,
    field_name: str = "amount",
) -> int:
    if isinstance(amount_micros, (float, bool)) or isinstance(amount, (float, bool)):
        raise AffiliateError(
            "E_FLOAT_CURRENCY_FORBIDDEN",
            f"Float or bool currency values are forbidden for {field_name}; use integer micros or Decimal/str",
        )
    if amount_micros is not None:
        if type(amount_micros) is not int or amount_micros < 0 or (not allow_zero and amount_micros == 0):
            raise AffiliateError(
                "E_INVALID_AMOUNT",
                f"{field_name}_micros must be a {'non-negative' if allow_zero else 'positive'} integer",
            )
        return amount_micros
    if amount is None:
        raise AffiliateError("E_INVALID_AMOUNT", f"{field_name} is required")
    try:
        dec = amount if isinstance(amount, Decimal) else Decimal(str(amount).strip())
    except (InvalidOperation, ValueError) as exc:
        raise AffiliateError("E_INVALID_AMOUNT", f"Invalid {field_name}: {amount!r}") from exc
    if not dec.is_finite() or dec < 0 or (not allow_zero and dec == 0):
        raise AffiliateError("E_INVALID_AMOUNT", f"Out-of-range {field_name}: {amount!r}")
    return int((dec * Decimal(1_000_000)).to_integral_value(rounding=ROUND_HALF_UP))


def _micros_to_decimal_str(micros: int) -> str:
    return str((Decimal(int(micros)) / Decimal(1_000_000)).quantize(Decimal("0.000001")))


# --- Declarative Section 6 Program Registry ---


@dataclass(frozen=True)
class AffiliateProgramSpec:
    """Declarative specification for a Section 6 affiliate/referral program or reserved slot."""

    program_id: str
    category: str
    display_name: str
    regions: tuple[str, ...]
    default_currency: str
    allowed_hosts: tuple[str, ...]
    tracking_params: tuple[str, ...]
    attribution_param: str
    multi_merchant: bool = False
    reserved: bool = False
    default_wait_status: str = AUTH_STATUS_WAIT_COMMERCIAL
    disclosure_text: str = "可能包含商业推广链接，不影响自然排序与无佣金直达。"
    entity_eligibility: EntityEligibility = "both"
    eligibility_note: str | None = None
    official_url: str | None = None
    redirect_hosts: tuple[str, ...] = ()

    def supports_region(self, region: str) -> bool:
        norm = str(region or "").strip().upper()
        if not norm:
            return False
        if "GLOBAL" in self.regions:
            return True
        if self.program_id in _TENCENT_REFERRAL_PROGRAMS:
            try:
                channel = classify_tencent_region_channel(
                    _REGION_DEFAULT_TENCENT_MAP.get(norm, norm.lower())
                )
                return channel.upper() in self.regions
            except CloudOnboardingError:
                return False
        return norm in self.regions

    def host_matches(self, host: str, extra_allowed_hosts: Sequence[str] = ()) -> bool:
        h = host.strip().lower()
        candidates = tuple(dict.fromkeys([*(x.lower() for x in self.allowed_hosts), *(x.lower() for x in extra_allowed_hosts)]))
        if not candidates:
            return self.multi_merchant
        return any(h == allowed or h.endswith(f".{allowed}") for allowed in candidates)

    def is_redirect_host(self, host: str) -> bool:
        return any(host == allowed or host.endswith(f".{allowed}") for allowed in self.redirect_hosts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "program_id": self.program_id,
            "category": self.category,
            "display_name": self.display_name,
            "regions": list(self.regions),
            "default_currency": self.default_currency,
            "allowed_hosts": list(self.allowed_hosts),
            "tracking_params": list(self.tracking_params),
            "attribution_param": self.attribution_param,
            "multi_merchant": self.multi_merchant,
            "reserved": self.reserved,
            "default_wait_status": self.default_wait_status,
            "disclosure_text": self.disclosure_text,
            "entity_eligibility": self.entity_eligibility,
            "eligibility_note": self.eligibility_note,
            "official_url": self.official_url,
            "redirect_hosts": list(self.redirect_hosts),
        }


_PROGRAM_SPECS: tuple[AffiliateProgramSpec, ...] = (
    # Domestic shopping (CN)
    AffiliateProgramSpec(
        program_id="taobao_union",
        category="domestic_shopping",
        display_name="淘宝联盟 (Taobao Union)",
        regions=("CN",),
        default_currency="CNY",
        allowed_hosts=("taobao.com", "tmall.com", "s.click.taobao.com", "uland.taobao.com"),
        tracking_params=("ali_trackid", "union_lens", "clk1", "pid", "spm", "utm_source", "mimi_attr"),
        attribution_param="mimi_attr",
        redirect_hosts=("s.click.taobao.com", "uland.taobao.com"),
    ),
    AffiliateProgramSpec(
        program_id="jd_union",
        category="domestic_shopping",
        display_name="京东联盟 (JD Union)",
        regions=("CN",),
        default_currency="CNY",
        allowed_hosts=("jd.com", "item.jd.com", "union-click.jd.com", "u.jd.com"),
        tracking_params=("utm_source", "utm_medium", "utm_campaign", "cu", "utm_term", "jda_id", "rid", "mimi_attr"),
        attribution_param="mimi_attr",
        redirect_hosts=("u.jd.com", "union-click.jd.com"),
        entity_eligibility="enterprise_for_high_api",
    ),
    AffiliateProgramSpec(
        program_id="pdd_jinbao",
        category="domestic_shopping",
        display_name="多多进宝 (Pinduoduo Jinbao)",
        regions=("CN",),
        default_currency="CNY",
        allowed_hosts=("yangkeduo.com", "pinduoduo.com", "mobile.yangkeduo.com", "p.pinduoduo.com"),
        tracking_params=("pid", "cpsSign", "duoduo_type", "customParameters", "utm_source", "mimi_attr"),
        attribution_param="customParameters",
        redirect_hosts=("p.pinduoduo.com",),
    ),
    # International shopping
    AffiliateProgramSpec(
        program_id="amazon_associates",
        category="international_shopping",
        display_name="Amazon Associates",
        regions=("US", "CA", "UK", "GB", "DE", "FR", "JP", "AU", "SG", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("amazon.com", "amazon.co.uk", "amazon.de", "amazon.co.jp", "amazon.ca", "amazon.com.au", "amazon.sg", "amzn.to"),
        tracking_params=("tag", "ascsubtag", "linkCode", "linkId", "ref", "ref_", "utm_source", "mimi_attr"),
        attribution_param="ascsubtag",
    ),
    AffiliateProgramSpec(
        program_id="ebay_epn",
        category="international_shopping",
        display_name="eBay Partner Network (EPN)",
        regions=("US", "UK", "GB", "DE", "AU", "CA", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("ebay.com", "ebay.co.uk", "ebay.de", "ebay.com.au", "ebay.ca", "rover.ebay.com"),
        tracking_params=("campid", "mkevt", "mkcid", "mkrid", "customid", "toolid", "utm_source", "mimi_attr"),
        attribution_param="customid",
    ),
    AffiliateProgramSpec(
        program_id="temu_affiliate",
        category="international_shopping",
        display_name="Temu Affiliate",
        regions=("US", "UK", "GB", "DE", "FR", "JP", "KR", "SG", "AU", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("temu.com", "share.temu.com"),
        tracking_params=("_x_ads_channel", "_x_ads_sub_channel", "aff_id", "refer_page_name", "utm_source", "mimi_attr"),
        attribution_param="mimi_attr",
    ),
    # SEA
    AffiliateProgramSpec(
        program_id="shopee_affiliate",
        category="sea_shopping",
        display_name="Shopee Affiliate",
        regions=("SG", "MY", "TH", "ID", "PH", "VN", "TW", "BR"),
        default_currency="USD",
        allowed_hosts=("shopee.sg", "shopee.com.my", "shopee.co.th", "shopee.co.id", "shopee.ph", "shopee.vn", "shope.ee"),
        tracking_params=("af_siteid", "pid", "c", "af_click_lookback", "sub_id", "utm_source", "mimi_attr"),
        attribution_param="sub_id",
    ),
    AffiliateProgramSpec(
        program_id="lazada_affiliate",
        category="sea_shopping",
        display_name="Lazada Affiliate",
        regions=("SG", "MY", "TH", "ID", "PH", "VN"),
        default_currency="USD",
        allowed_hosts=("lazada.sg", "lazada.com.my", "lazada.co.th", "lazada.co.id", "lazada.com.ph", "lazada.vn", "s.lazada.sg"),
        tracking_params=("aff_short_key", "clickTrackInfo", "laz_trackid", "sub_aff_id", "utm_source", "mimi_attr"),
        attribution_param="sub_aff_id",
    ),
    AffiliateProgramSpec(
        program_id="involve_asia",
        category="sea_shopping",
        display_name="Involve Asia",
        regions=("SG", "MY", "TH", "ID", "PH", "VN", "IN", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("involve.asia", "invl.io", "invol.co"),
        tracking_params=("aff_id", "offer_id", "aff_sub", "aff_sub2", "source", "utm_source", "mimi_attr"),
        attribution_param="aff_sub",
        multi_merchant=True,
    ),
    # Korea
    AffiliateProgramSpec(
        program_id="coupang_partners",
        category="korea_shopping",
        display_name="Coupang Partners",
        regions=("KR",),
        default_currency="KRW",
        allowed_hosts=("coupang.com", "link.coupang.com", "coupa.ng"),
        tracking_params=("lptag", "subid", "pageKey", "traceid", "utm_source", "mimi_attr"),
        attribution_param="subid",
    ),
    # Global networks
    AffiliateProgramSpec(
        program_id="awin",
        category="global_network",
        display_name="Awin",
        regions=("GLOBAL", "US", "UK", "GB", "DE", "FR", "AU", "CA", "SG"),
        default_currency="USD",
        allowed_hosts=("awin1.com", "tidd.ly"),
        tracking_params=("awc", "awinmid", "awinaffid", "clickref", "p", "utm_source", "mimi_attr"),
        attribution_param="clickref",
        multi_merchant=True,
        redirect_hosts=("awin1.com", "tidd.ly"),
    ),
    AffiliateProgramSpec(
        program_id="cj",
        category="global_network",
        display_name="CJ Affiliate",
        regions=("GLOBAL", "US", "UK", "GB", "DE", "FR", "AU", "CA"),
        default_currency="USD",
        allowed_hosts=("anrdoezrs.net", "dpbolvw.net", "jdoqocy.com", "kqzyfj.com", "tkqlhce.com", "cj.com"),
        tracking_params=("cjevent", "sid", "PID", "AID", "utm_source", "mimi_attr"),
        attribution_param="sid",
        multi_merchant=True,
        redirect_hosts=("anrdoezrs.net", "dpbolvw.net", "jdoqocy.com", "kqzyfj.com", "tkqlhce.com"),
    ),
    AffiliateProgramSpec(
        program_id="impact",
        category="global_network",
        display_name="impact.com",
        regions=("GLOBAL", "US", "UK", "GB", "DE", "SG", "AU", "CA"),
        default_currency="USD",
        allowed_hosts=("impact.com", "sjv.io", "evyy.net", "7eer.net"),
        tracking_params=("irclickid", "irgwc", "subId1", "subId2", "mpid", "utm_source", "mimi_attr"),
        attribution_param="subId1",
        multi_merchant=True,
        redirect_hosts=("sjv.io", "evyy.net", "7eer.net"),
    ),
    AffiliateProgramSpec(
        program_id="rakuten",
        category="global_network",
        display_name="Rakuten Advertising",
        regions=("GLOBAL", "US", "UK", "GB", "JP", "DE", "FR", "CA"),
        default_currency="USD",
        allowed_hosts=("click.linksynergy.com", "rakuten.com", "rakuten.co.jp", "hb.afl.rakuten.co.jp"),
        tracking_params=("ranMID", "ranEAID", "ranSiteID", "u1", "murl", "utm_source", "mimi_attr"),
        attribution_param="u1",
        multi_merchant=True,
    ),
    # Delivery
    AffiliateProgramSpec(
        program_id="foodpanda_affiliate",
        category="delivery",
        display_name="foodpanda Affiliate",
        regions=("SG", "MY", "TH", "PH", "TW", "HK", "PK", "BD", "DE", "AT"),
        default_currency="USD",
        allowed_hosts=(
            "foodpanda.sg",
            "foodpanda.my",
            "foodpanda.co.th",
            "foodpanda.ph",
            "foodpanda.com.tw",
            "foodpanda.hk",
            "foodpanda.com",
        ),
        tracking_params=("aff_id", "subid", "utm_source", "utm_medium", "utm_campaign", "mimi_attr"),
        attribution_param="subid",
    ),
    AffiliateProgramSpec(
        program_id="ubereats_affiliate",
        category="delivery",
        display_name="Uber Eats Affiliate (Impact CPA)",
        regions=("US", "CA", "UK", "GB", "JP", "AU", "FR", "DE", "TW", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("ubereats.com", "eats.uber.com"),
        tracking_params=("promo", "aff_id", "subid", "utm_source", "utm_medium", "utm_campaign", "mimi_attr"),
        attribution_param="subid",
        redirect_hosts=("sjv.io", "evyy.net", "7eer.net"),
    ),
    # Ride
    AffiliateProgramSpec(
        program_id="uber_affiliate",
        category="ride",
        display_name="Uber Affiliate (Impact CPA)",
        regions=("US", "CA", "UK", "GB", "SG", "JP", "AU", "FR", "DE", "KR", "GLOBAL"),
        default_currency="USD",
        allowed_hosts=("uber.com", "m.uber.com", "r.uber.com"),
        tracking_params=("promo", "aff_id", "subid", "utm_source", "utm_medium", "utm_campaign", "mimi_attr"),
        attribution_param="subid",
        redirect_hosts=("sjv.io", "evyy.net", "7eer.net"),
    ),
    # Cloud PC
    AffiliateProgramSpec(
        program_id="tencent_cloud_cps",
        category="cloud_pc",
        display_name="腾讯云 CPS 推广",
        regions=("CN", "INTL", "GLOBAL"),
        default_currency="CNY",
        allowed_hosts=("cloud.tencent.com", "intl.cloud.tencent.com"),
        tracking_params=("from", "cps_key", "inviteCode", "from_column", "utm_source", "mimi_attr"),
        attribution_param="mimi_attr",
        default_wait_status=AUTH_STATUS_WAIT_REFERRAL,
        disclosure_text=TENCENT_REFERRAL_DISCLOSURE,
        entity_eligibility="individual_only",
        eligibility_note="Mainland personal CPS requires a real-name verified individual. Enterprise partners require separate authorization.",
    ),
    AffiliateProgramSpec(
        "shopify_affiliate", "saas", "Shopify Affiliate Program", ("GLOBAL",), "USD",
        ("shopify.com",), (), "subId1",
        official_url="https://www.shopify.com/affiliates",
        eligibility_note="Application and Impact program approval required.",
        redirect_hosts=("sjv.io", "evyy.net", "7eer.net"),
    ),
    AffiliateProgramSpec(
        "shopify_collabs", "international_shopping", "Shopify Collabs", ("GLOBAL",), "USD",
        ("shopify.com", "myshopify.com"), (), "subid",
        entity_eligibility="individual_only",
        official_url="https://help.shopify.com/en/manual/promoting-marketing/collabs",
        eligibility_note="Creator access depends on the merchant's invitation or application process.",
    ),
    AffiliateProgramSpec(
        "partnerstack", "global_network", "PartnerStack", ("GLOBAL",), "USD",
        ("partnerstack.com",), (), "subid", multi_merchant=True,
        official_url="https://partnerstack.com/our-partner-program/partners-affiliate",
        eligibility_note="Marketplace campaigns may require separate advertiser approval.",
    ),
    AffiliateProgramSpec(
        "aliexpress_portals", "international_shopping", "AliExpress Portals", ("GLOBAL",), "USD",
        ("aliexpress.com",), ("aff_trace_key", "aff_platform"), "aff_sub",
        official_url="https://portals.aliexpress.com/",
        redirect_hosts=("s.click.aliexpress.com",),
    ),
    AffiliateProgramSpec(
        "1688_fenxiaoke", "domestic_shopping", "1688 分销客", ("CN",), "CNY",
        ("1688.com",), (), "subid",
        entity_eligibility="enterprise_only",
        eligibility_note="Verify enterprise eligibility and current API access with 1688.",
    ),
    AffiliateProgramSpec(
        "didi_cps", "ride", "滴滴出行 CPS", ("CN",), "CNY",
        ("didiglobal.com", "xiaojukeji.com"), (), "subid",
        entity_eligibility="enterprise_for_high_api",
        eligibility_note="Confirm campaign, applicant and API eligibility with the provider.",
    ),
    AffiliateProgramSpec(
        "amap_ride_cps", "ride", "高德打车 CPS", ("CN",), "CNY",
        ("amap.com",), (), "subid",
        eligibility_note="Confirm campaign and applicant eligibility with the provider.",
    ),
    AffiliateProgramSpec(
        "meituan_union", "delivery", "美团联盟", ("CN",), "CNY",
        ("meituan.com",), (), "subid",
        entity_eligibility="enterprise_only",
        official_url="https://union.meituan.com/",
        redirect_hosts=("dpurl.cn", "i.meituan.com"),
    ),
    AffiliateProgramSpec(
        "eleme_cps", "delivery", "饿了么 CPS", ("CN",), "CNY",
        ("ele.me", "eleme.cn"), (), "subid",
        eligibility_note="Confirm the authorized campaign and applicant eligibility.",
    ),
    AffiliateProgramSpec(
        "fliggy_cps", "travel", "飞猪 CPS", ("CN",), "CNY",
        ("fliggy.com", "feizhu.com"), (), "subid",
        eligibility_note="Confirm campaign and distribution eligibility with Fliggy.",
    ),
    AffiliateProgramSpec(
        "grab_affiliate", "ride", "Grab Affiliate", ("SG", "MY", "TH", "ID", "PH", "VN", "KH", "MM"), "USD",
        ("grab.com",), (), "subid",
        eligibility_note="Confirm country-specific campaign and applicant eligibility with Grab.",
    ),
    AffiliateProgramSpec(
        "alibaba_cloud_cps", "cloud_pc", "阿里云云大使 (Alibaba Cloud CPS)", ("CN",), "CNY",
        ("aliyun.com",), (), "subid",
        official_url="https://help.aliyun.com/zh/document_detail/126645.html",
        eligibility_note="Both individual and enterprise accounts require real-name verification.",
    ),
    AffiliateProgramSpec(
        "tencent_cloud_intl_referral", "cloud_pc", "Tencent Cloud International Referral", ("INTL",), "USD",
        ("intl.cloud.tencent.com", "tencentcloud.com"), (), "subid",
        default_wait_status=AUTH_STATUS_WAIT_REFERRAL,
        official_url="https://www.tencentcloud.com/act/pro/referral-2",
        eligibility_note="International referral credits and enterprise partner authorization are separate tracks.",
    ),
    AffiliateProgramSpec(
        "tencent_cloud_cvd", "cloud_pc", "腾讯云云桌面 (Cloud Virtual Desktop, CVD)", ("CN", "INTL"), "CNY",
        ("cloud.tencent.com", "intl.cloud.tencent.com", "tencentcloud.com"), (), "subid",
        default_wait_status=AUTH_STATUS_WAIT_REFERRAL,
        official_url=TENCENT_CVD_PRODUCT_URLS["cn"],
        eligibility_note="Confirm CVD referral availability separately from CVM and Lighthouse.",
    ),
    AffiliateProgramSpec(
        "digitalocean_referral", "cloud_pc", "DigitalOcean Referral Program", ("GLOBAL",), "USD",
        ("digitalocean.com",), ("refcode",), "subid",
        official_url="https://www.digitalocean.com/referral-program",
        eligibility_note="Account credit for eligible teams. Teams within an organization are excluded.",
    ),
    # Future reserved extensibility
    AffiliateProgramSpec(
        program_id="travel",
        category="travel",
        display_name="Travel Affiliate (Reserved)",
        regions=("GLOBAL", "CN", "US", "JP", "SG", "KR", "UK", "EU"),
        default_currency="USD",
        allowed_hosts=(),
        tracking_params=("aff_id", "subid", "aid", "sid", "utm_source", "mimi_attr"),
        attribution_param="subid",
        multi_merchant=True,
        reserved=True,
    ),
    AffiliateProgramSpec(
        program_id="hotel",
        category="hotel",
        display_name="Hotel Affiliate (Reserved)",
        regions=("GLOBAL", "CN", "US", "JP", "SG", "KR", "UK", "EU"),
        default_currency="USD",
        allowed_hosts=(),
        tracking_params=("aff_id", "subid", "aid", "label", "utm_source", "mimi_attr"),
        attribution_param="subid",
        multi_merchant=True,
        reserved=True,
    ),
    AffiliateProgramSpec(
        program_id="saas",
        category="saas",
        display_name="SaaS Affiliate (Reserved)",
        regions=("GLOBAL", "US", "CN", "SG", "UK", "EU"),
        default_currency="USD",
        allowed_hosts=(),
        tracking_params=("aff_id", "subid", "via", "ref", "utm_source", "mimi_attr"),
        attribution_param="subid",
        multi_merchant=True,
        reserved=True,
    ),
)

AFFILIATE_PROGRAMS: dict[str, AffiliateProgramSpec] = {spec.program_id: spec for spec in _PROGRAM_SPECS}


def validate_merchant_https_url(
    raw_url: str,
    *,
    spec: AffiliateProgramSpec | None = None,
    extra_allowed_hosts: Sequence[str] = (),
) -> tuple[str, str]:
    """Validate an HTTPS merchant/affiliate URL (no userinfo, traversal, non-443 port, or untrusted host)."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise AffiliateError("E_INVALID_URL", "URL must be a non-empty string")
    if any(ord(c) <= 32 or ord(c) == 127 for c in raw_url) or "\\" in raw_url:
        raise AffiliateError("E_INVALID_URL", "URL contains whitespace, control characters, or backslashes")
    try:
        parsed = urlsplit(raw_url)
    except ValueError as exc:
        raise AffiliateError("E_INVALID_URL", "Invalid URL") from exc
    if parsed.scheme.lower() != "https":
        raise AffiliateError("E_NON_HTTPS_URL", f"Only HTTPS URLs are permitted, got {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise AffiliateError("E_URL_USERINFO_FORBIDDEN", "Credentials/userinfo are forbidden in URL")
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        raise AffiliateError("E_INVALID_URL_HOST", f"Invalid hostname in URL: {raw_url!r}")
    try:
        port = parsed.port
    except ValueError as exc:
        raise AffiliateError("E_INVALID_URL", f"Invalid port in URL: {exc}") from exc
    if port not in (None, 443):
        raise AffiliateError("E_UNEXPECTED_PORT", f"Unexpected port {port!r} in URL")
    path = parsed.path or "/"
    if "/../" in f"/{path}/" or path.endswith("/..") or "\\" in path:
        raise AffiliateError("E_UNSAFE_URL_PATH", f"Unsafe path in URL: {path!r}")
    if spec is not None and not spec.host_matches(host, extra_allowed_hosts=extra_allowed_hosts):
        raise AffiliateError(
            "E_UNTRUSTED_MERCHANT_HOST",
            f"Host {host!r} is not allowed for program {spec.program_id!r}",
            details={"host": host, "program_id": spec.program_id},
        )
    return raw_url, host


def strip_affiliate_params(raw_url: str, *, program_id: str | None = None) -> str:
    """Strip affiliate, referral, and UTM tracking parameters while keeping organic query params intact."""
    validate_merchant_https_url(raw_url)
    parsed = urlsplit(raw_url)
    strip_keys = set(GENERIC_AFFILIATE_PARAMS)
    if program_id and program_id in AFFILIATE_PROGRAMS:
        strip_keys.update(k.lower() for k in AFFILIATE_PROGRAMS[program_id].tracking_params)
    kept_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.strip().lower() not in strip_keys and not k.strip().lower().startswith("utm_")
    ]
    new_query = urlencode(kept_pairs, doseq=True)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def _append_query_params(raw_url: str, params: Mapping[str, str]) -> str:
    parsed = urlsplit(raw_url)
    pairs = list(parse_qsl(parsed.query, keep_blank_values=True))
    existing_keys = {k for k, _ in pairs}
    for k, v in params.items():
        if k not in existing_keys:
            pairs.append((k, v))
            existing_keys.add(k)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(pairs, doseq=True), parsed.fragment))


class LinkTransformAdapter(Protocol):
    """Trusted server-side link transformer. Return None when a verified link is unavailable."""

    def transform(
        self, spec: AffiliateProgramSpec, clean_url: str, attribution_token: str,
        auth_config: Mapping[str, Any],
    ) -> str | None: ...


@dataclass(frozen=True)
class QueryParamLinkTransformAdapter:
    tracking_param: str

    def transform(
        self, spec: AffiliateProgramSpec, clean_url: str, attribution_token: str,
        auth_config: Mapping[str, Any],
    ) -> str:
        tracking_id = auth_config.get("tracking_id") or auth_config["partner_id"]
        return _append_query_params(clean_url, {
            self.tracking_param: tracking_id,
            spec.attribution_param: attribution_token,
        })


@dataclass(frozen=True)
class SignedApiLinkTransformAdapter:
    """Inject a provider client that signs the request with its server-side credentials."""

    generate_link: Callable[[str, str], str | None]

    def transform(
        self, spec: AffiliateProgramSpec, clean_url: str, attribution_token: str,
        auth_config: Mapping[str, Any],
    ) -> str | None:
        return self.generate_link(clean_url, attribution_token)


def build_tencent_product_advisor_plan(
    *,
    skus: Sequence[CloudSKUOption],
    product: str,
    region: str,
    referral: TencentCPSReferral | None = None,
    commercial_recommendations_enabled: bool = True,
    official_services_store: OfficialServicesConfigStore | None = None,
) -> dict[str, Any]:
    if product not in TENCENT_PRODUCT_NAMES:
        raise CloudOnboardingError("E_CPS_UNSUPPORTED_PRODUCT", f"Unsupported product: {product!r}")
    is_desktop = product == "cvd"
    plan = build_tencent_cloud_advisor_plan(
        skus=() if is_desktop else skus,
        product="cvm" if is_desktop else product,
        region=region,
        referral=None if is_desktop else referral,
        commercial_recommendations_enabled=commercial_recommendations_enabled,
        official_services_store=official_services_store,
    )
    if is_desktop:
        direct_url = TENCENT_CVD_PRODUCT_URLS[classify_tencent_region_channel(region)]
        plan["official_non_referral_url"] = direct_url
        plan["referral"]["official_direct_url"] = direct_url
    return {**plan, "product": product, "product_name": TENCENT_PRODUCT_NAMES[product]}


# --- Unified Affiliate & Cloud Environment Coordinator ---


class AffiliateEngine:
    """Unified coordinator for Section 6 affiliate programs, SQLite ledger, Pure mode, and Section 5 Cloud Env."""

    def __init__(
        self,
        *,
        state_db_path: str | Path,
        official_services_store: OfficialServicesConfigStore | None = None,
        base_url: str | None = None,
        link_transforms: Mapping[str, LinkTransformAdapter] | None = None,
    ) -> None:
        self.state_db_path = Path(state_db_path).expanduser().resolve()
        self.state_db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.state_db_path.parent, 0o700)
        except OSError:
            pass
        self._official_services = official_services_store
        self._link_transforms: dict[str, LinkTransformAdapter] = {
            "amazon_associates": QueryParamLinkTransformAdapter("tag"),
            "ebay_epn": QueryParamLinkTransformAdapter("campid"),
            **(link_transforms or {}),
        }
        self._configured_base_url = base_url if base_url is not None else get_configurable_base_url()
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.state_db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            if not self.state_db_path.exists():
                fd = os.open(str(self.state_db_path), os.O_CREAT | os.O_RDWR, 0o600)
                os.close(fd)
            try:
                os.chmod(self.state_db_path, 0o600)
            except OSError:
                pass
            with closing(self._connect()) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS program_auth_configs (
                            program_id TEXT PRIMARY KEY,
                            approved INTEGER NOT NULL,
                            partner_id TEXT,
                            tracking_id TEXT,
                            tracking_param_name TEXT,
                            commission_bps INTEGER,
                            currency TEXT NOT NULL,
                            channel_type TEXT,
                            allowed_hosts_json TEXT NOT NULL,
                            tencent_referral_json TEXT,
                            updated_at TEXT NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS attributions (
                            attribution_token TEXT PRIMARY KEY,
                            idempotency_key TEXT,
                            principal TEXT NOT NULL,
                            profile TEXT NOT NULL,
                            program_id TEXT NOT NULL,
                            region TEXT NOT NULL,
                            target_url TEXT NOT NULL,
                            clean_url TEXT NOT NULL,
                            resolved_url TEXT NOT NULL,
                            status TEXT NOT NULL,
                            affiliate_applied INTEGER NOT NULL,
                            pure_mode INTEGER NOT NULL,
                            created_at TEXT NOT NULL
                        );

                        CREATE UNIQUE INDEX IF NOT EXISTS idx_attr_idem
                        ON attributions (principal, profile, idempotency_key)
                        WHERE idempotency_key IS NOT NULL;

                        CREATE TABLE IF NOT EXISTS commission_ledger (
                            entry_id TEXT PRIMARY KEY,
                            program_id TEXT NOT NULL,
                            order_ref TEXT NOT NULL,
                            attribution_token TEXT,
                            principal TEXT NOT NULL,
                            profile TEXT NOT NULL,
                            region TEXT NOT NULL,
                            currency TEXT NOT NULL,
                            order_amount_micros INTEGER NOT NULL,
                            commission_micros INTEGER NOT NULL,
                            commission_bps INTEGER,
                            status TEXT NOT NULL CHECK (status IN ('ESTIMATED', 'CONFIRMED', 'SETTLED_PAID', 'CLAWED_BACK')),
                            source TEXT NOT NULL,
                            receipt_id TEXT,
                            settlement_batch_id TEXT,
                            clawback_id TEXT UNIQUE,
                            clawback_reason TEXT,
                            clawed_back_micros INTEGER NOT NULL DEFAULT 0,
                            created_at TEXT NOT NULL,
                            confirmed_at TEXT,
                            settled_at TEXT,
                            clawed_back_at TEXT,
                            updated_at TEXT NOT NULL,
                            UNIQUE (program_id, order_ref)
                        );

                        CREATE TABLE IF NOT EXISTS settlement_batches (
                            batch_id TEXT PRIMARY KEY,
                            program_id TEXT NOT NULL,
                            currency TEXT NOT NULL,
                            reported_total_micros INTEGER NOT NULL,
                            matched_total_micros INTEGER NOT NULL,
                            clawback_total_micros INTEGER NOT NULL,
                            discrepancy_micros INTEGER NOT NULL,
                            status TEXT NOT NULL,
                            details_json TEXT NOT NULL,
                            reconciled_at TEXT NOT NULL
                        );

                        CREATE TABLE IF NOT EXISTS ledger_events (
                            event_id TEXT PRIMARY KEY,
                            entry_id TEXT NOT NULL,
                            from_status TEXT,
                            to_status TEXT NOT NULL,
                            amount_micros INTEGER NOT NULL,
                            reason TEXT NOT NULL,
                            metadata_json TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            FOREIGN KEY (entry_id) REFERENCES commission_ledger (entry_id)
                        );
                        """
                    )
                    # Serialize schema inspection and ALTER across engine instances.
                    conn.execute("BEGIN IMMEDIATE")
                    columns = {row["name"] for row in conn.execute("PRAGMA table_info(program_auth_configs)")}
                    if "onboarding_status" not in columns:
                        conn.execute("ALTER TABLE program_auth_configs ADD COLUMN onboarding_status TEXT")

    def _is_effective_pure_mode(self, *, pure_mode: bool = False, program_id: str | None = None) -> bool:
        if pure_mode:
            return True
        if self._official_services is None:
            return False
        snap = self._official_services.get_state_snapshot()
        if bool((snap.get("pure_mode") or {}).get("enabled")):
            return True
        eff = snap.get("effective_flags") or {}
        if not bool(eff.get("commercial_recommendations", True)):
            return True
        if program_id in _TENCENT_REFERRAL_PROGRAMS and not bool(eff.get("cloud_referral", True)):
            return True
        return False

    def _require_program(self, program_id: str) -> AffiliateProgramSpec:
        key = str(program_id or "").strip().lower()
        spec = AFFILIATE_PROGRAMS.get(key)
        if spec is None:
            raise AffiliateError("E_UNKNOWN_PROGRAM", f"Unsupported affiliate program: {program_id!r}")
        return spec

    def _get_auth_row(self, conn: sqlite3.Connection, program_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT * FROM program_auth_configs WHERE program_id = ?",
            (program_id,),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["approved"] = bool(data["approved"])
        if data["onboarding_status"] is None:
            data["onboarding_status"] = "APPROVED" if data["approved"] else "WAIT_COMMERCIAL_AUTH"
        data["allowed_hosts"] = json.loads(data.pop("allowed_hosts_json") or "[]")
        raw_t = data.pop("tencent_referral_json")
        data["tencent_referral"] = json.loads(raw_t) if raw_t else None
        return data

    def _program_auth_status(self, spec: AffiliateProgramSpec, auth_row: dict[str, Any] | None) -> str:
        if auth_row is None or not auth_row["approved"] or auth_row["onboarding_status"] != "APPROVED":
            return spec.default_wait_status
        if spec.program_id == "tencent_cloud_cps":
            t_ref = auth_row.get("tencent_referral") or {}
            if not (t_ref.get("enabled") and t_ref.get("referral_url") and t_ref.get("authorized_by_user")):
                return AUTH_STATUS_WAIT_REFERRAL
            return AUTH_STATUS_AUTHORIZED
        if spec.program_id == "tencent_cloud_cvd" or not (auth_row.get("partner_id") or auth_row.get("tracking_id")):
            return spec.default_wait_status
        return AUTH_STATUS_AUTHORIZED

    def _link_auth_status(self, spec: AffiliateProgramSpec, row: dict[str, Any] | None) -> str:
        if spec.program_id != "tencent_cloud_cps" and spec.program_id not in self._link_transforms:
            return spec.default_wait_status
        return self._program_auth_status(spec, row)

    def _auth_summary(self, spec: AffiliateProgramSpec, row: dict[str, Any] | None) -> dict[str, Any]:
        status = self._link_auth_status(spec, row)
        row = row or {}
        return {
            "program_id": spec.program_id,
            "onboarding_status": row.get("onboarding_status", "NOT_APPLIED"),
            "status": status,
            "approved": row.get("approved", False),
            "commission_bps": row.get("commission_bps") if status == AUTH_STATUS_AUTHORIZED else None,
            "currency": row.get("currency", spec.default_currency),
            "updated_at": row.get("updated_at"),
        }

    def get_program_auth(self, program_id: str) -> dict[str, Any]:
        spec = self._require_program(program_id)
        with self._lock, closing(self._connect()) as conn:
            return self._auth_summary(spec, self._get_auth_row(conn, spec.program_id))

    def _matching_tencent_referral(
        self, row: dict[str, Any] | None, *, product: str, region: str,
    ) -> TencentCPSReferral | None:
        spec = AFFILIATE_PROGRAMS["tencent_cloud_cps"]
        if self._program_auth_status(spec, row) != AUTH_STATUS_AUTHORIZED:
            return None
        data = row["tencent_referral"]
        if product not in TENCENT_PRODUCTS or (data["product"], data["region"]) != (product, region):
            return None
        return TencentCPSReferral(**{key: value for key, value in data.items() if key != "status"})

    def get_tencent_advisor_view(
        self,
        *,
        skus: Sequence[CloudSKUOption],
        product: str = "cvm",
        region: str = "ap-shanghai",
        commercial_recommendations_enabled: bool = True,
        official_services_store: OfficialServicesConfigStore | None = None,
    ) -> dict[str, Any]:
        with self._lock, closing(self._connect()) as conn:
            row = self._get_auth_row(conn, "tencent_cloud_cps")
        return build_tencent_product_advisor_plan(
            skus=skus, product=product, region=region,
            referral=self._matching_tencent_referral(row, product=product, region=region),
            commercial_recommendations_enabled=commercial_recommendations_enabled,
            official_services_store=official_services_store or self._official_services,
        )

    def configure_program_auth(
        self,
        program_id: str,
        *,
        approved: bool | None = None,
        onboarding_status: str | None = None,
        partner_id: str | None = None,
        tracking_id: str | None = None,
        tracking_param_name: str | None = None,
        commission_bps: int | None = None,
        currency: str | None = None,
        channel_type: str | None = None,
        allowed_hosts: Sequence[str] = (),
        tencent_referral: TencentCPSReferral | Mapping[str, Any] | None = None,
        resolved_redirect_url: str | None = None,
        extra_metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist non-secret commercial authorization metadata (fail closed if unapproved or missing IDs)."""
        spec = self._require_program(program_id)
        if approved is not None and type(approved) is not bool:
            raise AffiliateError("E_INVALID_APPROVAL", "approved must be a boolean")
        if onboarding_status is None:
            onboarding_status = (
                "APPROVED" if approved else "WAIT_COMMERCIAL_AUTH" if approved is False else "NOT_APPLIED"
            )
        if not isinstance(onboarding_status, str) or onboarding_status not in ONBOARDING_STATUSES:
            raise AffiliateError("E_INVALID_ONBOARDING_STATUS", "Unknown affiliate onboarding status")
        if approved is not None and approved != (onboarding_status == "APPROVED"):
            raise AffiliateError("E_INVALID_APPROVAL", "approved and onboarding_status disagree")
        approved = onboarding_status == "APPROVED"
        for field_name, value in (
            ("partner_id", partner_id), ("tracking_id", tracking_id),
            ("tracking_param_name", tracking_param_name), ("currency", currency), ("channel_type", channel_type),
            ("resolved_redirect_url", resolved_redirect_url),
        ):
            if value is not None and not isinstance(value, str):
                raise AffiliateError("E_INVALID_AUTH_FIELD", f"{field_name} must be a string")
        if not isinstance(allowed_hosts, (list, tuple)) or any(not isinstance(h, str) for h in allowed_hosts):
            raise AffiliateError("E_INVALID_AUTH_FIELD", "allowed_hosts must be an array of hostnames")
        if extra_metadata is not None and not isinstance(extra_metadata, Mapping):
            raise AffiliateError("E_INVALID_AUTH_FIELD", "extra_metadata must be an object")
        if extra_metadata:
            bad = sorted(k for k in extra_metadata if str(k).strip().lower() in _FORBIDDEN_AUTH_FIELDS)
            if bad:
                raise AffiliateError(
                    "E_FORBIDDEN_SECRET_FIELD",
                    f"Refusing to persist raw secret/credential fields: {', '.join(bad)}",
                )
        if commission_bps is not None:
            if type(commission_bps) is not int or not (0 <= commission_bps <= 10000):
                raise AffiliateError("E_INVALID_COMMISSION_BPS", "commission_bps must be an int in [0, 10000]")

        cur = (currency or spec.default_currency).strip().upper()
        cleaned_hosts = [str(h).strip().lower() for h in allowed_hosts if str(h).strip()]
        t_ref_dict: dict[str, Any] | None = None

        if spec.program_id == "tencent_cloud_cps":
            if tencent_referral is not None:
                if isinstance(tencent_referral, TencentCPSReferral):
                    ref_obj = tencent_referral
                else:
                    if not isinstance(tencent_referral, Mapping):
                        raise AffiliateError("E_INVALID_AUTH_FIELD", "tencent_referral must be an object")
                    for key, value in tencent_referral.items():
                        expected = str if key in {"referral_url", "product", "region", "channel_type"} else bool
                        if not (key == "referral_url" and value is None) and type(value) is not expected:
                            raise AffiliateError("E_INVALID_AUTH_FIELD", f"Invalid type for tencent_referral.{key}")
                    try:
                        ref_obj = TencentCPSReferral(**tencent_referral)
                    except TypeError:
                        raise AffiliateError("E_INVALID_AUTH_FIELD", "Unknown tencent_referral field") from None
                evaluated = ref_obj.evaluate(
                    commercial_recommendations_enabled=True,
                    resolved_redirect_url=resolved_redirect_url,
                )
                if approved and evaluated["status"] != "VERIFIED_REFERRAL":
                    raise AffiliateError("E_WAIT_REFERRAL", "Tencent Cloud CPS approval requires a verified referral URL")
                t_ref_dict = {
                    "enabled": ref_obj.enabled,
                    "referral_url": evaluated.get("referral_url"),
                    "product": ref_obj.product.strip().lower(),
                    "region": ref_obj.region.strip().lower(),
                    "channel_type": ref_obj.channel_type,
                    "authorized_by_user": ref_obj.authorized_by_user,
                    "real_name_verified_individual": ref_obj.real_name_verified_individual,
                    "partner_authorization_verified": ref_obj.partner_authorization_verified,
                    "status": evaluated["status"],
                }
                channel_type = ref_obj.channel_type
            elif approved:
                raise AffiliateError("E_WAIT_REFERRAL", "tencent_cloud_cps approval requires validated tencent_referral")
        elif approved:
            has_id = bool((partner_id and partner_id.strip()) or (tracking_id and tracking_id.strip()))
            if not has_id:
                raise AffiliateError(
                    "E_COMMERCIAL_AUTH_INCOMPLETE",
                    "Approved affiliate program requires non-empty partner_id or tracking_id",
                )

        now = _utc_now_iso()
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO program_auth_configs (
                        program_id, approved, partner_id, tracking_id, tracking_param_name,
                        commission_bps, currency, channel_type, allowed_hosts_json, tencent_referral_json, updated_at,
                        onboarding_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(program_id) DO UPDATE SET
                        approved = excluded.approved,
                        partner_id = excluded.partner_id,
                        tracking_id = excluded.tracking_id,
                        tracking_param_name = excluded.tracking_param_name,
                        commission_bps = excluded.commission_bps,
                        currency = excluded.currency,
                        channel_type = excluded.channel_type,
                        allowed_hosts_json = excluded.allowed_hosts_json,
                        tencent_referral_json = excluded.tencent_referral_json,
                        updated_at = excluded.updated_at,
                        onboarding_status = excluded.onboarding_status
                    """,
                    (
                        spec.program_id,
                        1 if approved else 0,
                        partner_id.strip() if isinstance(partner_id, str) and partner_id.strip() else None,
                        tracking_id.strip() if isinstance(tracking_id, str) and tracking_id.strip() else None,
                        tracking_param_name.strip() if isinstance(tracking_param_name, str) and tracking_param_name.strip() else None,
                        commission_bps,
                        cur,
                        channel_type,
                        json.dumps(cleaned_hosts),
                        json.dumps(t_ref_dict) if t_ref_dict is not None else None,
                        now,
                        onboarding_status,
                    ),
                )
                row = self._get_auth_row(conn, spec.program_id)
        return self._auth_summary(spec, row)

    def list_programs(
        self,
        *,
        category: str | None = None,
        region: str | None = None,
        include_reserved: bool = True,
        pure_mode: bool = False,
    ) -> list[dict[str, Any]]:
        """List all Section 6 programs with real-time authorization & Pure mode status."""
        cat_filter = category.strip().lower() if isinstance(category, str) and category.strip() else None
        reg_filter = region.strip() if isinstance(region, str) and region.strip() else None
        with self._lock, closing(self._connect()) as conn:
            auth_rows = {
                r["program_id"]: self._get_auth_row(conn, r["program_id"])
                for r in conn.execute("SELECT program_id FROM program_auth_configs").fetchall()
            }

        results: list[dict[str, Any]] = []
        for spec in _PROGRAM_SPECS:
            if not include_reserved and spec.reserved:
                continue
            if cat_filter and spec.category != cat_filter:
                continue
            if reg_filter and not spec.supports_region(reg_filter):
                continue
            auth_row = auth_rows.get(spec.program_id)
            summary = self._auth_summary(spec, auth_row)
            auth_status = summary["status"]
            eff_pure = self._is_effective_pure_mode(pure_mode=pure_mode, program_id=spec.program_id)
            effective_status = AUTH_STATUS_DISABLED_PURE if eff_pure else auth_status
            item = spec.to_dict()
            item.update(
                {
                    "auth_status": auth_status,
                    "onboarding_status": summary["onboarding_status"],
                    "effective_status": effective_status,
                    "authorized": auth_status == AUTH_STATUS_AUTHORIZED,
                    "pure_mode": eff_pure,
                    "commission_bps": None if eff_pure else summary["commission_bps"],
                }
            )
            results.append(item)
        return results

    def route_eligible_programs(
        self,
        *,
        region: str,
        category: str | None = None,
        merchant_url: str | None = None,
        surface: str | None = None,
        pure_mode: bool = False,
    ) -> dict[str, Any]:
        """Unified region + category + merchant host + surface eligibility router."""
        surface_allowed = True if surface is None else is_commercial_surface_allowed(surface)
        host = None
        if merchant_url:
            _, host = validate_merchant_https_url(merchant_url)

        programs = self.list_programs(category=category, region=region, include_reserved=True, pure_mode=pure_mode)
        eligible: list[dict[str, Any]] = []
        for p in programs:
            spec = AFFILIATE_PROGRAMS[p["program_id"]]
            if host is not None and not spec.host_matches(host):
                continue
            p_copy = dict(p)
            p_copy["surface_allowed"] = surface_allowed
            if not surface_allowed:
                p_copy["effective_status"] = AUTH_STATUS_SURFACE_DENIED
            eligible.append(p_copy)

        return {
            "region": str(region).strip().upper(),
            "category": category,
            "surface": surface,
            "surface_allowed": surface_allowed,
            "pure_mode": self._is_effective_pure_mode(pure_mode=pure_mode),
            "eligible_programs": eligible,
        }

    def resolve_link(
        self,
        *,
        program_id: str,
        target_url: str,
        region: str,
        principal: str = "owner",
        profile: str = "default",
        surface: str | None = None,
        pure_mode: bool = False,
        product: str = "cvm",
        resolved_redirect_url: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a merchant URL through the unified eligibility, Pure mode, fail-closed auth, and attribution pipeline."""
        spec = self._require_program(program_id)
        principal_clean = str(principal or "").strip()
        profile_clean = str(profile or "default").strip() or "default"
        if not principal_clean:
            raise AffiliateError("E_INVALID_PRINCIPAL", "principal must be non-empty")

        with self._lock, closing(self._connect()) as conn:
            auth_row = self._get_auth_row(conn, spec.program_id)
            existing = self._find_attribution_replay(conn, principal_clean, profile_clean, idempotency_key)

        extra_hosts = auth_row.get("allowed_hosts", []) if auth_row else []
        _, host = validate_merchant_https_url(target_url, spec=spec, extra_allowed_hosts=extra_hosts)
        if spec.is_redirect_host(host):
            raise AffiliateError("E_DIRECT_MERCHANT_URL_REQUIRED", "Supply the direct merchant URL")
        clean_url = strip_affiliate_params(target_url, program_id=spec.program_id)

        eff_pure = self._is_effective_pure_mode(pure_mode=pure_mode, program_id=spec.program_id)
        surface_allowed = True if surface is None else is_commercial_surface_allowed(surface)

        if not surface_allowed:
            return self._persist_resolution(
                principal=principal_clean,
                profile=profile_clean,
                program_id=spec.program_id,
                region=region,
                target_url=target_url,
                clean_url=clean_url,
                resolved_url=clean_url,
                status=AUTH_STATUS_SURFACE_DENIED,
                affiliate_applied=False,
                pure_mode=eff_pure,
                idempotency_key=idempotency_key,
                extra={
                    "tracking_stripped": clean_url != target_url,
                    "commission_bps": None,
                    "disclosure": "Commercial links are denied on this surface.",
                    "affects_ranking": False,
                },
            )

        if eff_pure:
            return self._persist_resolution(
                principal=principal_clean,
                profile=profile_clean,
                program_id=spec.program_id,
                region=region,
                target_url=target_url,
                clean_url=clean_url,
                resolved_url=clean_url,
                status=AUTH_STATUS_DISABLED_PURE,
                affiliate_applied=False,
                pure_mode=True,
                idempotency_key=idempotency_key,
                extra={
                    "tracking_stripped": True,
                    "commission_bps": None,
                    "disclosure": "Mimi Pure mode active: affiliate tracking stripped; natural ranking preserved.",
                    "affects_ranking": False,
                },
            )

        if not spec.supports_region(region):
            return self._persist_resolution(
                principal=principal_clean,
                profile=profile_clean,
                program_id=spec.program_id,
                region=region,
                target_url=target_url,
                clean_url=clean_url,
                resolved_url=clean_url,
                status=AUTH_STATUS_UNSUPPORTED_REGION,
                affiliate_applied=False,
                pure_mode=False,
                idempotency_key=idempotency_key,
                extra={
                    "tracking_stripped": False,
                    "commission_bps": None,
                    "disclosure": f"Region {region!r} is not supported by {spec.program_id}.",
                    "affects_ranking": False,
                },
            )

        auth_status = self._link_auth_status(spec, auth_row)
        resolution = None
        extra_out: dict[str, Any] = {}
        token = f"attr_{secrets.token_hex(12)}"
        if spec.program_id in {"tencent_cloud_cps", "tencent_cloud_cvd"}:
            t_reg = _REGION_DEFAULT_TENCENT_MAP.get(region.strip().upper(), region.strip().lower())
            channel = classify_tencent_region_channel(t_reg)
            prod = "cvd" if spec.program_id == "tencent_cloud_cvd" else product.strip().lower()
            official_direct = (
                TENCENT_CVD_PRODUCT_URLS[channel] if prod == "cvd"
                else TENCENT_NON_COMMISSION_OFFICIAL_URLS.get((channel, prod), clean_url)
            )
            extra_out.update({
                "official_direct_url": official_direct,
                "neutral_alternatives": list(NEUTRAL_CLOUD_BUYING_ALTERNATIVES),
                "auto_open_browser": False,
                "attribution_cookies": False,
                "background_redirect": False,
            })
            referral = (
                self._matching_tencent_referral(auth_row, product=prod, region=t_reg)
                if spec.program_id == "tencent_cloud_cps" else None
            )
            if referral is not None:
                verified = referral.evaluate(resolved_redirect_url=resolved_redirect_url)
                if existing is not None:
                    return self._replay_attribution(existing, spec.program_id, region, target_url, auth_row["updated_at"])
                resolution = _append_query_params(verified["referral_url"], {spec.attribution_param: token})
        elif auth_status == AUTH_STATUS_AUTHORIZED:
            if existing is not None:
                return self._replay_attribution(existing, spec.program_id, region, target_url, auth_row["updated_at"])
            try:
                result = self._link_transforms[spec.program_id].transform(spec, clean_url, token, auth_row)
                if result and result != clean_url:
                    _, redirect_host = validate_merchant_https_url(result)
                    if (
                        spec.is_redirect_host(redirect_host) if spec.redirect_hosts
                        else spec.host_matches(redirect_host)
                    ):
                        resolution = result
            except (AffiliateError, OSError):
                # Provider errors and unsafe URLs leave the clean destination usable.
                pass

        affiliate_applied = resolution is not None
        if affiliate_applied:
            extra_out.update({
                "commission_bps": auth_row["commission_bps"],
                "currency": auth_row["currency"],
                "disclosure": spec.disclosure_text,
            })
        else:
            auth_status = spec.default_wait_status
            extra_out.update({
                "commission_bps": None,
                "disclosure": f"Commercial authorization pending ({auth_status}).",
            })
        extra_out.update(tracking_stripped=clean_url != target_url, affects_ranking=False)
        return self._persist_resolution(
            principal=principal_clean,
            profile=profile_clean,
            program_id=spec.program_id,
            region=region,
            target_url=target_url,
            clean_url=clean_url,
            resolved_url=resolution or extra_out.get("official_direct_url", clean_url),
            status=auth_status,
            affiliate_applied=affiliate_applied,
            pure_mode=False,
            attribution_token=token if affiliate_applied else None,
            idempotency_key=idempotency_key,
            extra=extra_out,
            auth_updated_at=auth_row["updated_at"] if affiliate_applied else None,
        )

    @staticmethod
    def _find_attribution_replay(conn, principal, profile, idempotency_key):
        if idempotency_key is None:
            return None
        return conn.execute(
            "SELECT * FROM attributions WHERE principal = ? AND profile = ? AND idempotency_key = ?",
            (principal, profile, idempotency_key),
        ).fetchone()

    def _replay_attribution(self, row, program_id, region, target_url, auth_updated_at):
        spec = AFFILIATE_PROGRAMS[program_id]
        if (
            (row["program_id"], row["region"], row["target_url"]) != (program_id, region.strip().upper(), target_url)
            or row["created_at"] < auth_updated_at
            or (spec.redirect_hosts and not spec.is_redirect_host(urlsplit(row["resolved_url"]).hostname or ""))
        ):
            raise AffiliateError("E_ATTRIBUTION_KEY_CONFLICT", "Attribution key belongs to a different request or authorization")
        return self._attribution_row_to_dict(row, idempotent_replay=True)

    def _persist_resolution(
        self,
        *,
        principal: str,
        profile: str,
        program_id: str,
        region: str,
        target_url: str,
        clean_url: str,
        resolved_url: str,
        status: str,
        affiliate_applied: bool,
        pure_mode: bool,
        attribution_token: str | None = None,
        idempotency_key: str | None = None,
        extra: Mapping[str, Any] | None = None,
        auth_updated_at: str | None = None,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        if attribution_token is not None:
            with self._lock, closing(self._connect()) as conn:
                with conn:
                    inserted = conn.execute(
                        """
                        INSERT INTO attributions (
                            attribution_token, idempotency_key, principal, profile, program_id,
                            region, target_url, clean_url, resolved_url, status,
                            affiliate_applied, pure_mode, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(principal, profile, idempotency_key)
                        WHERE idempotency_key IS NOT NULL DO NOTHING
                        """,
                        (
                            attribution_token,
                            idempotency_key,
                            principal,
                            profile,
                            program_id,
                            region.strip().upper(),
                            target_url,
                            clean_url,
                            resolved_url,
                            status,
                            1 if affiliate_applied else 0,
                            1 if pure_mode else 0,
                            now,
                        ),
                    )
                    if not inserted.rowcount:
                        existing = self._find_attribution_replay(conn, principal, profile, idempotency_key)
                        return self._replay_attribution(existing, program_id, region, target_url, auth_updated_at)
        payload = {
            "attribution_token": attribution_token,
            "program_id": program_id,
            "region": region.strip().upper(),
            "target_url": target_url,
            "clean_url": clean_url,
            "resolved_url": resolved_url,
            "status": status,
            "affiliate_applied": affiliate_applied,
            "pure_mode": pure_mode,
            "created_at": now,
        }
        if extra:
            payload.update(extra)
        return payload

    @staticmethod
    def _attribution_row_to_dict(row: sqlite3.Row, *, idempotent_replay: bool = False) -> dict[str, Any]:
        return {
            "attribution_token": row["attribution_token"],
            "program_id": row["program_id"],
            "region": row["region"],
            "target_url": row["target_url"],
            "clean_url": row["clean_url"],
            "resolved_url": row["resolved_url"],
            "status": row["status"],
            "affiliate_applied": bool(row["affiliate_applied"]),
            "pure_mode": bool(row["pure_mode"]),
            "created_at": row["created_at"],
            "idempotent_replay": idempotent_replay,
        }

    def get_attribution(self, attribution_token: str) -> dict[str, Any] | None:
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM attributions WHERE attribution_token = ?",
                (attribution_token.strip(),),
            ).fetchone()
        return self._attribution_row_to_dict(row) if row is not None else None

    def list_attributions(
        self,
        *,
        principal: str | None = None,
        program_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if principal:
            clauses.append("principal = ?")
            args.append(principal.strip())
        if program_id:
            clauses.append("program_id = ?")
            args.append(program_id.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 500))
        args.append(lim)
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM attributions {where} ORDER BY created_at DESC LIMIT ?",
                args,
            ).fetchall()
        return [self._attribution_row_to_dict(r) for r in rows]

    # --- Natural Ranking & Pure Mode Guarantee ---

    def rank_offers(
        self,
        offers: Sequence[Mapping[str, Any]],
        *,
        pure_mode: bool = False,
    ) -> dict[str, Any]:
        """Rank offers strictly by organic relevance/rank (NEVER by commission rate).

        Guarantees identical ordering whether `pure_mode=True` or `pure_mode=False`.
        """
        eff_pure = self._is_effective_pure_mode(pure_mode=pure_mode)
        indexed = list(enumerate(offers))

        def _organic_key(pair: tuple[int, Mapping[str, Any]]) -> tuple[int, float, int]:
            idx, item = pair
            if "organic_rank" in item and item["organic_rank"] is not None:
                return (0, float(item["organic_rank"]), idx)
            if "relevance_score" in item and item["relevance_score"] is not None:
                return (1, -float(item["relevance_score"]), idx)
            return (2, float(idx), idx)

        indexed.sort(key=_organic_key)
        ranked: list[dict[str, Any]] = []
        for idx, item in indexed:
            entry = dict(item)
            raw_url = str(entry.get("url") or "")
            pid = entry.get("program_id")
            if raw_url:
                validate_merchant_https_url(raw_url)
                if eff_pure:
                    entry["url"] = strip_affiliate_params(raw_url, program_id=pid)
            if eff_pure:
                entry["affiliate_applied"] = False
                entry["tracking_stripped"] = True
                entry["commission_bps"] = None
                entry["pure_mode"] = True
            else:
                entry.setdefault("affiliate_applied", False)
                entry["pure_mode"] = False
            entry["natural_position"] = len(ranked) + 1
            ranked.append(entry)

        return {
            "pure_mode": eff_pure,
            "ranking_affected_by_commission": False,
            "identical_natural_order": True,
            "offers": ranked,
        }

    # --- Commission Ledger, Reconciliation & Clawback ---

    def record_commission_entry(
        self,
        *,
        program_id: str,
        order_ref: str,
        principal: str = "owner",
        profile: str = "default",
        region: str = "US",
        order_amount_micros: int | None = None,
        order_amount: Decimal | str | int | None = None,
        commission_micros: int | None = None,
        commission_amount: Decimal | str | int | None = None,
        currency: str | None = None,
        attribution_token: str | None = None,
        status: str = LEDGER_STATUS_ESTIMATED,
        source: str = "order_event",
        receipt_id: str | None = None,
    ) -> dict[str, Any]:
        """Record an affiliate commission ledger entry (ESTIMATED or CONFIRMED with verified receipt).

        Never permits creating SETTLED_PAID directly without settlement reconciliation, and never
        permits recording commissions for commercially unauthorized programs.
        """
        spec = self._require_program(program_id)
        order_ref_clean = str(order_ref or "").strip()
        if not order_ref_clean:
            raise AffiliateError("E_INVALID_ORDER_REF", "order_ref is required")
        if status not in (LEDGER_STATUS_ESTIMATED, LEDGER_STATUS_CONFIRMED):
            raise AffiliateError(
                "E_INVALID_INITIAL_LEDGER_STATUS",
                f"Initial ledger status must be ESTIMATED or CONFIRMED, got {status!r}",
            )
        if status == LEDGER_STATUS_CONFIRMED and (not isinstance(receipt_id, str) or not receipt_id.strip()):
            raise AffiliateError(
                "E_CONFIRMED_REQUIRES_RECEIPT",
                "CONFIRMED ledger entry requires a verified receipt_id; estimated entries cannot pose as confirmed",
            )

        with self._lock, closing(self._connect()) as conn:
            auth_row = self._get_auth_row(conn, spec.program_id)
            auth_status = self._program_auth_status(spec, auth_row)
            if auth_status != AUTH_STATUS_AUTHORIZED:
                raise AffiliateError(
                    "E_COMMERCIAL_AUTH_REQUIRED",
                    f"Cannot record commission while {spec.program_id} is {auth_status}",
                    details={"status": auth_status},
                )
            existing = conn.execute(
                "SELECT * FROM commission_ledger WHERE program_id = ? AND order_ref = ?",
                (spec.program_id, order_ref_clean),
            ).fetchone()
            if existing is not None:
                return self._ledger_row_to_dict(existing, idempotent_replay=True)

            ord_micros = _parse_micros(
                amount_micros=order_amount_micros,
                amount=order_amount,
                allow_zero=True,
                field_name="order_amount",
            )
            bps = auth_row.get("commission_bps") if auth_row else None
            if commission_micros is not None or commission_amount is not None:
                comm_micros = _parse_micros(
                    amount_micros=commission_micros,
                    amount=commission_amount,
                    allow_zero=True,
                    field_name="commission_amount",
                )
            elif bps is not None:
                comm_micros = int(
                    (Decimal(ord_micros) * Decimal(bps) / Decimal(10_000)).to_integral_value(rounding=ROUND_HALF_UP)
                )
            else:
                raise AffiliateError(
                    "E_COMMISSION_RULE_MISSING",
                    "No commission amount or configured commission_bps; refusing to fabricate commission rate",
                )

            cur = (currency or (auth_row or {}).get("currency") or spec.default_currency).strip().upper()
            now = _utc_now_iso()
            entry_id = f"led_{secrets.token_hex(10)}"
            confirmed_at = now if status == LEDGER_STATUS_CONFIRMED else None

            with conn:
                conn.execute(
                    """
                    INSERT INTO commission_ledger (
                        entry_id, program_id, order_ref, attribution_token, principal, profile,
                        region, currency, order_amount_micros, commission_micros, commission_bps,
                        status, source, receipt_id, created_at, confirmed_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        spec.program_id,
                        order_ref_clean,
                        attribution_token,
                        principal.strip(),
                        profile.strip() or "default",
                        region.strip().upper(),
                        cur,
                        ord_micros,
                        comm_micros,
                        bps,
                        status,
                        source,
                        receipt_id.strip() if receipt_id else None,
                        now,
                        confirmed_at,
                        now,
                    ),
                )
                self._append_ledger_event(
                    conn,
                    entry_id=entry_id,
                    from_status=None,
                    to_status=status,
                    amount_micros=comm_micros,
                    reason=source,
                    metadata={"order_ref": order_ref_clean, "receipt_id": receipt_id},
                )
                row = conn.execute("SELECT * FROM commission_ledger WHERE entry_id = ?", (entry_id,)).fetchone()
        return self._ledger_row_to_dict(row)

    def confirm_commission(
        self,
        entry_id: str,
        *,
        receipt_id: str,
        confirmed_micros: int | None = None,
    ) -> dict[str, Any]:
        """Promote an ESTIMATED commission to CONFIRMED using a verified network receipt."""
        if not isinstance(receipt_id, str) or not receipt_id.strip():
            raise AffiliateError("E_CONFIRMED_REQUIRES_RECEIPT", "receipt_id is required to confirm commission")
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM commission_ledger WHERE entry_id = ?", (entry_id.strip(),)).fetchone()
            if row is None:
                raise AffiliateError("E_LEDGER_ENTRY_NOT_FOUND", f"Unknown ledger entry: {entry_id!r}")
            if row["status"] == LEDGER_STATUS_CLAWED_BACK:
                raise AffiliateError("E_CLAWED_BACK_IMMUTABLE", "Cannot confirm a CLAWED_BACK ledger entry")
            if row["status"] == LEDGER_STATUS_SETTLED_PAID:
                return self._ledger_row_to_dict(row, idempotent_replay=True)
            if row["status"] == LEDGER_STATUS_CONFIRMED:
                return self._ledger_row_to_dict(row, idempotent_replay=True)

            next_micros = (
                _parse_micros(amount_micros=confirmed_micros, allow_zero=True, field_name="confirmed_micros")
                if confirmed_micros is not None
                else int(row["commission_micros"])
            )
            now = _utc_now_iso()
            with conn:
                conn.execute(
                    """
                    UPDATE commission_ledger
                    SET status = ?, commission_micros = ?, receipt_id = ?, confirmed_at = ?, updated_at = ?
                    WHERE entry_id = ?
                    """,
                    (LEDGER_STATUS_CONFIRMED, next_micros, receipt_id.strip(), now, now, row["entry_id"]),
                )
                self._append_ledger_event(
                    conn,
                    entry_id=row["entry_id"],
                    from_status=row["status"],
                    to_status=LEDGER_STATUS_CONFIRMED,
                    amount_micros=next_micros,
                    reason="network_receipt_confirmed",
                    metadata={"receipt_id": receipt_id.strip()},
                )
                updated = conn.execute("SELECT * FROM commission_ledger WHERE entry_id = ?", (row["entry_id"],)).fetchone()
        return self._ledger_row_to_dict(updated)

    def clawback_commission(
        self,
        *,
        clawback_id: str,
        entry_id: str | None = None,
        program_id: str | None = None,
        order_ref: str | None = None,
        reason: str = "refund",
        clawback_micros: int | None = None,
    ) -> dict[str, Any]:
        """Execute refund clawback (`CLAWED_BACK`) idempotently on an ESTIMATED, CONFIRMED, or SETTLED_PAID entry."""
        cb_id = str(clawback_id or "").strip()
        if not cb_id:
            raise AffiliateError("E_INVALID_CLAWBACK_ID", "clawback_id is required")

        with self._lock, closing(self._connect()) as conn:
            idem = conn.execute("SELECT * FROM commission_ledger WHERE clawback_id = ?", (cb_id,)).fetchone()
            if idem is not None:
                return self._ledger_row_to_dict(idem, idempotent_replay=True)

            if entry_id:
                row = conn.execute("SELECT * FROM commission_ledger WHERE entry_id = ?", (entry_id.strip(),)).fetchone()
            elif program_id and order_ref:
                row = conn.execute(
                    "SELECT * FROM commission_ledger WHERE program_id = ? AND order_ref = ?",
                    (program_id.strip().lower(), order_ref.strip()),
                ).fetchone()
            else:
                raise AffiliateError("E_INVALID_CLAWBACK_TARGET", "Provide entry_id or (program_id, order_ref)")

            if row is None:
                raise AffiliateError("E_LEDGER_ENTRY_NOT_FOUND", "Target ledger entry for clawback not found")
            if row["status"] == LEDGER_STATUS_CLAWED_BACK:
                raise AffiliateError(
                    "E_ALREADY_CLAWED_BACK",
                    f"Entry {row['entry_id']} already clawed back under {row['clawback_id']}",
                )

            full_comm = int(row["commission_micros"])
            cb_amount = (
                _parse_micros(amount_micros=clawback_micros, allow_zero=True, field_name="clawback_micros")
                if clawback_micros is not None
                else full_comm
            )
            if cb_amount > full_comm:
                raise AffiliateError(
                    "E_CLAWBACK_EXCEEDS_COMMISSION",
                    f"Clawback {cb_amount} exceeds original commission {full_comm}",
                )

            now = _utc_now_iso()
            with conn:
                conn.execute(
                    """
                    UPDATE commission_ledger
                    SET status = ?, clawback_id = ?, clawback_reason = ?, clawed_back_micros = ?,
                        clawed_back_at = ?, updated_at = ?
                    WHERE entry_id = ?
                    """,
                    (
                        LEDGER_STATUS_CLAWED_BACK,
                        cb_id,
                        str(reason or "refund").strip(),
                        cb_amount,
                        now,
                        now,
                        row["entry_id"],
                    ),
                )
                self._append_ledger_event(
                    conn,
                    entry_id=row["entry_id"],
                    from_status=row["status"],
                    to_status=LEDGER_STATUS_CLAWED_BACK,
                    amount_micros=-cb_amount,
                    reason=str(reason or "refund").strip(),
                    metadata={"clawback_id": cb_id},
                )
                updated = conn.execute("SELECT * FROM commission_ledger WHERE entry_id = ?", (row["entry_id"],)).fetchone()
        return self._ledger_row_to_dict(updated)

    def reconcile_settlement(
        self,
        *,
        batch_id: str,
        program_id: str,
        currency: str,
        items: Sequence[Mapping[str, Any]],
        reported_total_micros: int | None = None,
    ) -> dict[str, Any]:
        """Reconcile an external network settlement batch against SQLite ledger entries."""
        spec = self._require_program(program_id)
        bid = str(batch_id or "").strip()
        if not bid:
            raise AffiliateError("E_INVALID_BATCH_ID", "batch_id is required")
        cur = str(currency or spec.default_currency).strip().upper()

        with self._lock, closing(self._connect()) as conn:
            existing_batch = conn.execute(
                "SELECT * FROM settlement_batches WHERE batch_id = ?",
                (bid,),
            ).fetchone()
            if existing_batch is not None:
                data = dict(existing_batch)
                data["details"] = json.loads(data.pop("details_json"))
                data["idempotent_replay"] = True
                return data

            matched_total = 0
            clawback_total = 0
            unmatched: list[dict[str, Any]] = []
            settled_entries: list[str] = []
            clawed_entries: list[str] = []
            now = _utc_now_iso()

            with conn:
                for idx, item in enumerate(items):
                    action = str(item.get("action") or "SETTLE").strip().upper()
                    ent_id = item.get("entry_id")
                    ord_ref = item.get("order_ref")
                    amt = _parse_micros(
                        amount_micros=item.get("amount_micros"),
                        amount=item.get("amount"),
                        allow_zero=True,
                        field_name=f"items[{idx}].amount",
                    )

                    if ent_id:
                        row = conn.execute(
                            "SELECT * FROM commission_ledger WHERE entry_id = ? AND program_id = ?",
                            (str(ent_id).strip(), spec.program_id),
                        ).fetchone()
                    elif ord_ref:
                        row = conn.execute(
                            "SELECT * FROM commission_ledger WHERE program_id = ? AND order_ref = ?",
                            (spec.program_id, str(ord_ref).strip()),
                        ).fetchone()
                    else:
                        row = None

                    if row is None:
                        unmatched.append({"index": idx, "order_ref": ord_ref, "entry_id": ent_id, "reason": "not_found"})
                        continue
                    if row["currency"] != cur:
                        unmatched.append({"index": idx, "entry_id": row["entry_id"], "reason": "currency_mismatch"})
                        continue

                    if action == "CLAWBACK":
                        if row["status"] != LEDGER_STATUS_CLAWED_BACK:
                            cb_id = str(item.get("clawback_id") or f"cb_{bid}_{row['entry_id']}")
                            conn.execute(
                                """
                                UPDATE commission_ledger
                                SET status = ?, settlement_batch_id = ?, clawback_id = ?, clawback_reason = ?,
                                    clawed_back_micros = ?, clawed_back_at = ?, updated_at = ?
                                WHERE entry_id = ?
                                """,
                                (
                                    LEDGER_STATUS_CLAWED_BACK,
                                    bid,
                                    cb_id,
                                    str(item.get("reason") or "settlement_clawback"),
                                    amt,
                                    now,
                                    now,
                                    row["entry_id"],
                                ),
                            )
                            self._append_ledger_event(
                                conn,
                                entry_id=row["entry_id"],
                                from_status=row["status"],
                                to_status=LEDGER_STATUS_CLAWED_BACK,
                                amount_micros=-amt,
                                reason="settlement_clawback",
                                metadata={"batch_id": bid},
                            )
                        clawback_total += amt
                        clawed_entries.append(row["entry_id"])
                        continue

                    # SETTLE action: only CONFIRMED (or already SETTLED_PAID) may settle as paid;
                    # ESTIMATED entries require confirmation first and are flagged if unconfirmed.
                    if row["status"] == LEDGER_STATUS_CLAWED_BACK:
                        unmatched.append({"index": idx, "entry_id": row["entry_id"], "reason": "entry_clawed_back"})
                        continue
                    if row["status"] == LEDGER_STATUS_ESTIMATED:
                        unmatched.append({"index": idx, "entry_id": row["entry_id"], "reason": "unconfirmed_estimated"})
                        continue

                    if row["status"] == LEDGER_STATUS_CONFIRMED:
                        conn.execute(
                            """
                            UPDATE commission_ledger
                            SET status = ?, commission_micros = ?, settlement_batch_id = ?, settled_at = ?, updated_at = ?
                            WHERE entry_id = ?
                            """,
                            (LEDGER_STATUS_SETTLED_PAID, amt, bid, now, now, row["entry_id"]),
                        )
                        self._append_ledger_event(
                            conn,
                            entry_id=row["entry_id"],
                            from_status=LEDGER_STATUS_CONFIRMED,
                            to_status=LEDGER_STATUS_SETTLED_PAID,
                            amount_micros=amt,
                            reason="settlement_paid",
                            metadata={"batch_id": bid},
                        )
                    matched_total += amt
                    settled_entries.append(row["entry_id"])

                net_matched = matched_total - clawback_total
                rep_total = (
                    _parse_micros(amount_micros=reported_total_micros, allow_zero=True, field_name="reported_total_micros")
                    if reported_total_micros is not None
                    else net_matched
                )
                discrepancy = rep_total - net_matched
                batch_status = "RECONCILED" if discrepancy == 0 and not unmatched else "DISCREPANCY"
                details = {
                    "settled_entry_ids": settled_entries,
                    "clawback_entry_ids": clawed_entries,
                    "unmatched": unmatched,
                    "net_payable_micros": net_matched,
                }
                conn.execute(
                    """
                    INSERT INTO settlement_batches (
                        batch_id, program_id, currency, reported_total_micros, matched_total_micros,
                        clawback_total_micros, discrepancy_micros, status, details_json, reconciled_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid,
                        spec.program_id,
                        cur,
                        rep_total,
                        matched_total,
                        clawback_total,
                        discrepancy,
                        batch_status,
                        json.dumps(details),
                        now,
                    ),
                )

        return {
            "batch_id": bid,
            "program_id": spec.program_id,
            "currency": cur,
            "reported_total_micros": rep_total,
            "matched_total_micros": matched_total,
            "clawback_total_micros": clawback_total,
            "net_payable_micros": net_matched,
            "discrepancy_micros": discrepancy,
            "status": batch_status,
            "details": details,
            "reconciled_at": now,
            "idempotent_replay": False,
        }

    def get_ledger_summary(
        self,
        *,
        principal: str | None = None,
        program_id: str | None = None,
    ) -> dict[str, Any]:
        """Return ledger entries and strictly separated totals for ESTIMATED, CONFIRMED, SETTLED_PAID, CLAWED_BACK."""
        clauses: list[str] = []
        args: list[Any] = []
        if principal:
            clauses.append("principal = ?")
            args.append(principal.strip())
        if program_id:
            clauses.append("program_id = ?")
            args.append(program_id.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM commission_ledger {where} ORDER BY created_at DESC",
                args,
            ).fetchall()

        totals_by_status: dict[str, dict[str, int]] = {st: {} for st in sorted(VALID_LEDGER_STATUSES)}
        counts_by_status: dict[str, int] = {st: 0 for st in sorted(VALID_LEDGER_STATUSES)}
        entries: list[dict[str, Any]] = []

        for row in rows:
            item = self._ledger_row_to_dict(row)
            entries.append(item)
            st = item["status"]
            cur = item["currency"]
            counts_by_status[st] = counts_by_status.get(st, 0) + 1
            amt = item["clawed_back_micros"] if st == LEDGER_STATUS_CLAWED_BACK else item["commission_micros"]
            totals_by_status[st][cur] = totals_by_status[st].get(cur, 0) + int(amt)

        totals_decimal_by_status = {
            st: {cur: _micros_to_decimal_str(val) for cur, val in cur_map.items()}
            for st, cur_map in totals_by_status.items()
        }
        return {
            "entry_count": len(entries),
            "counts_by_status": counts_by_status,
            "totals_by_status": totals_by_status,
            "totals_decimal_by_status": totals_decimal_by_status,
            "estimated_is_not_confirmed": True,
            "estimated_is_not_paid": True,
            "confirmed_is_not_paid": True,
            "entries": entries,
        }

    def _append_ledger_event(
        self,
        conn: sqlite3.Connection,
        *,
        entry_id: str,
        from_status: str | None,
        to_status: str,
        amount_micros: int,
        reason: str,
        metadata: Mapping[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO ledger_events (
                event_id, entry_id, from_status, to_status, amount_micros, reason, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"evt_{secrets.token_hex(8)}",
                entry_id,
                from_status,
                to_status,
                int(amount_micros),
                reason,
                json.dumps(dict(metadata), sort_keys=True),
                _utc_now_iso(),
            ),
        )

    @staticmethod
    def _ledger_row_to_dict(row: sqlite3.Row, *, idempotent_replay: bool = False) -> dict[str, Any]:
        return {
            "entry_id": row["entry_id"],
            "program_id": row["program_id"],
            "order_ref": row["order_ref"],
            "attribution_token": row["attribution_token"],
            "principal": row["principal"],
            "profile": row["profile"],
            "region": row["region"],
            "currency": row["currency"],
            "order_amount_micros": int(row["order_amount_micros"]),
            "commission_micros": int(row["commission_micros"]),
            "commission_decimal": _micros_to_decimal_str(int(row["commission_micros"])),
            "commission_bps": row["commission_bps"],
            "status": row["status"],
            "source": row["source"],
            "receipt_id": row["receipt_id"],
            "settlement_batch_id": row["settlement_batch_id"],
            "clawback_id": row["clawback_id"],
            "clawback_reason": row["clawback_reason"],
            "clawed_back_micros": int(row["clawed_back_micros"]),
            "created_at": row["created_at"],
            "confirmed_at": row["confirmed_at"],
            "settled_at": row["settled_at"],
            "clawed_back_at": row["clawed_back_at"],
            "updated_at": row["updated_at"],
            "idempotent_replay": idempotent_replay,
        }

    # --- Section 5 Execution Environment Convergence Helper ---

    def build_execution_environments_convergence(
        self,
        *,
        platform: str = "macos",
        region: str = "ap-shanghai",
        product: str = "cvm",
        skus: Sequence[CloudSKUOption] | None = None,
        pure_mode: bool = False,
        ios_cloud_promo_enabled: bool = False,
        hardware_attestation_verified: bool = False,
        attestation_evidence: Mapping[str, Any] | None = None,
        tencent_referral: TencentCPSReferral | None = None,
    ) -> dict[str, Any]:
        """Build Section 5 ServerCompare / EnvironmentSetup convergence payload.

        Compares `local_pc`, `byo_server`, and `tencent_cloud_direct` with:
        - Official purchase/setup guidance (`build_tencent_cloud_advisor_plan`)
        - SSH install + paired remote task + disconnect recovery plan
        - Zero server reselling & no Mimi Cloud subscription
        - iOS third-party cloud promo entry gated behind `ios_cloud_promo_enabled=False`
          (`WAIT_APPLE_REVIEW_CONFIRMATION`)
        - Ordinary VMs tagged `confidential_compute_verified=False` unless hardware attestation is verified
        """
        plat = str(platform or "macos").strip().lower()
        eff_pure = self._is_effective_pure_mode(pure_mode=pure_mode, program_id="tencent_cloud_cps")

        is_ios = plat == "ios"
        if is_ios and not ios_cloud_promo_enabled:
            ios_promo_allowed = False
            ios_promo_status = IOS_CLOUD_PROMO_WAIT_STATUS
        elif eff_pure:
            ios_promo_allowed = False
            ios_promo_status = AUTH_STATUS_DISABLED_PURE
        else:
            ios_promo_allowed = True
            ios_promo_status = "ENABLED"

        # Hardware attestation is strictly required before claiming Confidential VM.
        cvm_verified = bool(
            hardware_attestation_verified
            and isinstance(attestation_evidence, Mapping)
            and bool(attestation_evidence.get("measurement"))
            and str(attestation_evidence.get("tee_type") or "").upper() in ("AMD_SEV_SNP", "INTEL_TDX")
        )
        vm_security_tier = TIER_HARDWARE_CVM if cvm_verified else TIER_GENERIC_VPS

        reg = str(region or "ap-shanghai").strip().lower()
        prod = str(product or "cvm").strip().lower()
        effective_skus = list(skus) if skus is not None else [
            CloudSKUOption(
                provider="tencent_cloud",
                sku_id="cvm.s5.small2" if prod == "cvm" else prod,
                vcpu=1,
                memory_gb=2,
                region=reg,
                os_name="Ubuntu 22.04",
                arch="x86_64",
                billing_cycle="monthly",
                live_monthly_price=None,
                currency=None,
                price_source="unquoted_offline",
                is_hardware_cvm=cvm_verified,
                security_tier_estimate=vm_security_tier,
                notes="Ordinary VM unless AMD SEV-SNP / Intel TDX hardware attestation is verified.",
            )
        ]

        # On iOS while gated, or in Pure mode, force commercial_recommendations_enabled=False for advisor plan.
        advisor_commercial_on = (not eff_pure) and (not is_ios or bool(ios_cloud_promo_enabled))
        advisor_options = {
            "skus": effective_skus,
            "product": prod,
            "region": reg,
            "commercial_recommendations_enabled": advisor_commercial_on,
        }
        if tencent_referral and (tencent_referral.product, tencent_referral.region) == (prod, reg):
            advisor_plan = build_tencent_product_advisor_plan(
                **advisor_options, referral=tencent_referral, official_services_store=self._official_services,
            )
        else:
            advisor_plan = self.get_tencent_advisor_view(**advisor_options)

        ssh_install_plan = {
            "idempotent": True,
            "remote_install_dir": "~/.mimi-cloud",
            "host_key_pinning": "strict_known_hosts_required",
            "tofu_allowed": False,
            "steps": [
                {"step": "verify_ssh_host_key_pinning", "fail_closed": True},
                {"step": "probe_remote_os_arch_and_disk_encryption", "fail_closed": True},
                {"step": "create_owned_install_dir_and_marker", "rollback_on_failure": True},
                {"step": "verify_remote_health_ok_probe", "requires_marker": "health_ok"},
            ],
        }
        paired_remote_task_plan = {
            "pairing_protocol": "device_attestation_key_pair",
            "requires_pinned_host": True,
            "lease_binding": "principal_profile_workspace",
            "supports_remote_task_handoff": True,
        }
        disconnect_recovery_plan = {
            "on_disconnect": "preserve_local_state_and_journal",
            "reconnect_steps": [
                "reverify_pinned_known_hosts_fingerprint",
                "recheck_remote_health_ok_marker",
                "resume_idempotent_task_from_sqlite_checkpoint",
                "reconcile_unknown_cloud_orders_before_retry",
            ],
            "duplicate_purchase_blocked_while_unknown": True,
            "rollback_unowned_paths_forbidden": True,
        }

        environments = [
            {
                "id": "local_pc",
                "label": "本机电脑 (Local PC / Mac)",
                "self_rented": False,
                "no_mimi_cloud_subscription": True,
                "zero_server_reselling": True,
                "always_on_when_host_off": False,
                "requires_purchase": False,
                "security_tier": TIER_MAC_LOCAL_CONFIDENTIAL if plat == "macos" else TIER_UNVERIFIED,
                "confidential_compute_verified": False,
                "requires_hardware_attestation": True,
                "confidential_vm_claim_allowed": False,
                "official_setup_guidance": {
                    "mode": "local_direct",
                    "skip_cloud_supported": True,
                    "description": "直接在用户自己的 Mac / PC 上运行，无需购买服务器或开通云订阅。",
                },
                "ssh_install_plan": None,
                "paired_remote_task_plan": None,
                "disconnect_recovery_plan": {
                    "on_disconnect": "local_resume_on_wake",
                    "always_on_when_host_off": False,
                },
            },
            {
                "id": "byo_server",
                "label": "自有服务器 / BYO Server",
                "self_rented": False,
                "no_mimi_cloud_subscription": True,
                "zero_server_reselling": True,
                "always_on_when_host_off": True,
                "requires_purchase": False,
                "security_tier": vm_security_tier,
                "confidential_compute_verified": cvm_verified,
                "requires_hardware_attestation": True,
                "confidential_vm_claim_allowed": cvm_verified,
                "official_setup_guidance": {
                    "mode": "byo_ssh_import",
                    "requires_known_hosts_pinning": True,
                    "raw_private_keys_stored": False,
                    "description": "导入用户自有 VPS/服务器，仅通过固定 known_hosts SSH 安装，不经由秘秘转售或托管。",
                },
                "ssh_install_plan": ssh_install_plan,
                "paired_remote_task_plan": paired_remote_task_plan,
                "disconnect_recovery_plan": disconnect_recovery_plan,
            },
            {
                "id": "tencent_cloud_direct",
                "label": "腾讯云直购 (Tencent Cloud Direct)",
                "self_rented": False,
                "no_mimi_cloud_subscription": True,
                "zero_server_reselling": True,
                "always_on_when_host_off": True,
                "requires_purchase": True,
                "payment_model": "user_direct_to_cloud_provider",
                "default_billing_cycle": "monthly",
                "security_tier": vm_security_tier,
                "confidential_compute_verified": cvm_verified,
                "requires_hardware_attestation": True,
                "confidential_vm_claim_allowed": cvm_verified,
                "official_setup_guidance": {
                    "official_non_referral_url": advisor_plan["official_non_referral_url"],
                    "referral": advisor_plan["referral"] if ios_promo_allowed else {
                        **advisor_plan["referral"],
                        "status": ios_promo_status,
                        "cps_active": False,
                        "referral_url": None,
                    },
                    "candidates": advisor_plan["candidates"],
                    "ios_promo_visible": ios_promo_allowed,
                },
                "ssh_install_plan": ssh_install_plan,
                "paired_remote_task_plan": paired_remote_task_plan,
                "disconnect_recovery_plan": disconnect_recovery_plan,
            },
        ]

        return {
            "platform": plat,
            "region": reg,
            "product": prod,
            "pure_mode": eff_pure,
            "zero_server_reselling": True,
            "no_mimi_cloud_subscription": True,
            "mimi_cloud_subscription_offered": False,
            "self_rented": False,
            "ios_cloud_promo_enabled": bool(ios_cloud_promo_enabled),
            "ios_cloud_promo_allowed": ios_promo_allowed,
            "ios_cloud_promo_status": ios_promo_status,
            "confidential_compute_verified": cvm_verified,
            "requires_hardware_attestation_for_cvm": True,
            "server_compare": {
                "view": "ServerCompare",
                "items": environments,
                "zero_server_reselling": True,
                "no_mimi_cloud_subscription": True,
            },
            "environment_setup": {
                "view": "EnvironmentSetup",
                "ssh_install_plan": ssh_install_plan,
                "paired_remote_task_plan": paired_remote_task_plan,
                "disconnect_recovery_plan": disconnect_recovery_plan,
                "advisor_plan": advisor_plan,
            },
            "environments": environments,
        }


__all__ = [
    "AFFILIATE_PROGRAMS",
    "AUTH_STATUS_AUTHORIZED",
    "AUTH_STATUS_DISABLED_PURE",
    "AUTH_STATUS_SURFACE_DENIED",
    "AUTH_STATUS_UNSUPPORTED_REGION",
    "AUTH_STATUS_WAIT_COMMERCIAL",
    "AUTH_STATUS_WAIT_REFERRAL",
    "AffiliateEngine",
    "AffiliateError",
    "AffiliateProgramSpec",
    "LinkTransformAdapter",
    "ONBOARDING_STATUSES",
    "QueryParamLinkTransformAdapter",
    "SignedApiLinkTransformAdapter",
    "GENERIC_AFFILIATE_PARAMS",
    "IOS_CLOUD_PROMO_WAIT_STATUS",
    "LEDGER_STATUS_CLAWED_BACK",
    "LEDGER_STATUS_CONFIRMED",
    "LEDGER_STATUS_ESTIMATED",
    "LEDGER_STATUS_SETTLED_PAID",
    "VALID_LEDGER_STATUSES",
    "get_configurable_base_url",
    "strip_affiliate_params",
    "validate_merchant_https_url",
]
