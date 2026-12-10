"""Unified Mimi Life Engine (Delivery, Shopping, Ride) with PAY03/MGRS Gating & SQLite Persistence."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from http.client import HTTPException, HTTPSConnection
import json
import math
import os
import re
from pathlib import Path
import sqlite3
import tempfile
import threading
from typing import Any, Callable
import urllib.parse
import uuid

from deploy.mimi_cli.capabilities import _ISO_3166_ALPHA2
from deploy.mimi_cli.maps_routing import MapsRoutingService
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry
from deploy.mimi_cli.payment_sandbox import (
    CrossUserPaymentIsolationError,
    MGRSE3G12Violation,
    PAYMENT_PROVIDERS,
    PaymentSandboxError,
    PaymentSandboxService,
    SANDBOX_CARD_BRANDS,
    ServerAuthoritativeAmountMismatch,
    contains_sensitive_payment_fields,
)


LIFE_VERTICALS = ("delivery", "shopping", "ride")
ADAPTER_VERTICALS = (*LIFE_VERTICALS, "maps", "local_life")
DEFERRED_OFFICIAL_API_PENDING = "DEFERRED_OFFICIAL_API_PENDING"
WAIT_PLATFORM_AUTH = "WAIT_PLATFORM_AUTH"
WAIT_COMMERCIAL_AUTH = "WAIT_COMMERCIAL_AUTH"
SORT_MODES = ("organic", "price_asc", "price_desc", "eta_asc", "rating_desc")
FORBIDDEN_COMMISSION_SORT_MODES = frozenset({
    "commission",
    "commission_desc",
    "affiliate",
    "affiliate_rate",
    "sponsored",
    "bounty",
})
APPLE_MAP_ADAPTER_ID = "apple_maps"
SHOPIFY_MCP_HOST = "mcp.shop.com"
SHOPIFY_MCP_URL = f"https://{SHOPIFY_MCP_HOST}"
SHOPIFY_MCP_PROTOCOL = "2026-07-28"
SHOPIFY_ORDER_HELP_URL = "https://help.shop.app/en/shop/report-issue/getting-help-with-an-order"
SHOPIFY_RESPONSE_MAX_BYTES = 1024 * 1024

FULFILLMENT_TRANSITIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "delivery": {
        "CREATED": ("PAYMENT_PENDING", "WAIT_COMMERCIAL_AUTH", "WAIT_PLATFORM_AUTH", "CANCELLED"),
        "PAYMENT_PENDING": ("CONFIRMED", "CANCELLED"),
        "WAIT_COMMERCIAL_AUTH": ("CONFIRMED", "CANCELLED"),
        "WAIT_PLATFORM_AUTH": ("CONFIRMED", "CANCELLED"),
        "CONFIRMED": ("MERCHANT_PREPARING", "CANCELLED"),
        "MERCHANT_PREPARING": ("COURIER_ASSIGNED", "CANCELLED"),
        "COURIER_ASSIGNED": ("PICKED_UP", "CANCELLED"),
        "PICKED_UP": ("IN_TRANSIT", "CANCELLED"),
        "IN_TRANSIT": ("DELIVERED",),
        "DELIVERED": (),
        "CANCELLED": (),
    },
    "ride": {
        "CREATED": ("PAYMENT_PENDING", "WAIT_COMMERCIAL_AUTH", "WAIT_PLATFORM_AUTH", "CANCELLED"),
        "PAYMENT_PENDING": ("CONFIRMED", "CANCELLED"),
        "WAIT_COMMERCIAL_AUTH": ("CONFIRMED", "CANCELLED"),
        "WAIT_PLATFORM_AUTH": ("CONFIRMED", "CANCELLED"),
        "CONFIRMED": ("DRIVER_SEARCHING", "CANCELLED"),
        "DRIVER_SEARCHING": ("DRIVER_ASSIGNED", "CANCELLED"),
        "DRIVER_ASSIGNED": ("DRIVER_ARRIVING", "CANCELLED"),
        "DRIVER_ARRIVING": ("ON_TRIP", "CANCELLED"),
        "ON_TRIP": ("COMPLETED",),
        "COMPLETED": (),
        "CANCELLED": (),
    },
    "shopping": {
        "CREATED": ("PAYMENT_PENDING", "WAIT_COMMERCIAL_AUTH", "WAIT_PLATFORM_AUTH", "CANCELLED"),
        "PAYMENT_PENDING": ("CONFIRMED", "CANCELLED"),
        "WAIT_COMMERCIAL_AUTH": ("CONFIRMED", "CANCELLED"),
        "WAIT_PLATFORM_AUTH": ("CONFIRMED", "CANCELLED"),
        "CONFIRMED": ("PACKING", "CANCELLED"),
        "PACKING": ("SHIPPED", "CANCELLED"),
        "SHIPPED": ("IN_TRANSIT",),
        "IN_TRANSIT": ("DELIVERED",),
        "DELIVERED": (),
        "CANCELLED": (),
    },
}

DEFAULT_NEXT_STATE: dict[str, dict[str, str]] = {
    "delivery": {
        "CONFIRMED": "MERCHANT_PREPARING",
        "MERCHANT_PREPARING": "COURIER_ASSIGNED",
        "COURIER_ASSIGNED": "PICKED_UP",
        "PICKED_UP": "IN_TRANSIT",
        "IN_TRANSIT": "DELIVERED",
    },
    "ride": {
        "CONFIRMED": "DRIVER_SEARCHING",
        "DRIVER_SEARCHING": "DRIVER_ASSIGNED",
        "DRIVER_ASSIGNED": "DRIVER_ARRIVING",
        "DRIVER_ARRIVING": "ON_TRIP",
        "ON_TRIP": "COMPLETED",
    },
    "shopping": {
        "CONFIRMED": "PACKING",
        "PACKING": "SHIPPED",
        "SHIPPED": "IN_TRANSIT",
        "IN_TRANSIT": "DELIVERED",
    },
}

TERMINAL_FULFILLMENT_STATES = frozenset({"DELIVERED", "COMPLETED", "CANCELLED"})
COMPLETED_FULFILLMENT_STATES = frozenset({"DELIVERED", "COMPLETED"})
NON_CANCELLABLE_IN_FLIGHT_STATES = frozenset({"IN_TRANSIT", "ON_TRIP", "SHIPPED"})


class MimiLifeError(RuntimeError):
    """Base error for Mimi Life engine failures."""

    code: str = "MIMI_LIFE_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class CrossUserLifeIsolationError(PermissionError):
    code = "CROSS_USER_LIFE_ACCESS_DENIED"


class OrganicSortIntegrityError(ValueError):
    code = "ORGANIC_SORT_INTEGRITY_VIOLATION"


@dataclass(frozen=True)
class AdapterSpec:
    """Mimi Life routing policy for a first-party service or an official candidate."""

    adapter_id: str
    vertical: str
    region: str
    mode: str
    service_id: str
    credential_gate: str
    supported_verticals: tuple[str, ...] = ()

    def available_in(self, region: str, country_code: str | None) -> bool:
        if self.region == "country_specific":
            return country_code in _service_catalog.get_record(self.service_id)["supported_regions"]
        return self.region == region

    def to_dict(
        self,
        *,
        credentials_configured: bool,
        commercial_authorized: bool,
        search_bound: bool,
    ) -> dict[str, Any]:
        requires_commercial_auth = self.credential_gate == WAIT_COMMERCIAL_AUTH
        if self.credential_gate in (DEFERRED_OFFICIAL_API_PENDING, "READY_DIRECT_URL"):
            auth_state = self.credential_gate
        elif requires_commercial_auth and not commercial_authorized:
            auth_state = WAIT_COMMERCIAL_AUTH
        elif not credentials_configured:
            auth_state = WAIT_PLATFORM_AUTH
        else:
            # Credentials and partner approval do not install an official transaction adapter.
            auth_state = DEFERRED_OFFICIAL_API_PENDING

        return {
            "adapter_id": self.adapter_id,
            "service_id": self.service_id,
            "vertical": self.vertical,
            "supported_verticals": list(self.supported_verticals or (self.vertical,)),
            "region": self.region,
            "mode": self.mode,
            "credential_gate": self.credential_gate,
            "requires_commercial_auth": requires_commercial_auth,
            "credentials_configured": credentials_configured,
            "commercial_authorized": commercial_authorized,
            "live_ready": auth_state == "READY_DIRECT_URL",
            "search_ready": search_bound,
            "auth_state": auth_state,
            "fallback": None,
            "fallback_to_computer_use": False,
            "automation_fallback_allowed": False,
        }


_service_catalog = NativeServiceRegistry(include_incremental=True)

PINNED_ADAPTERS: tuple[AdapterSpec, ...] = (
    AdapterSpec("shopify_shop", "shopping", "overseas", "official_mcp", "shopify_shop", WAIT_PLATFORM_AUTH),
    AdapterSpec("1688_utp", "shopping", "cn_mainland", "official_api_candidate", "alibaba_1688", WAIT_COMMERCIAL_AUTH),
    AdapterSpec("didi_official_skill", "ride", "cn_mainland", "official_skill", "didi", WAIT_COMMERCIAL_AUTH),
    AdapterSpec("amap_ride", "ride", "cn_mainland", "official_api_candidate", "amap", WAIT_COMMERCIAL_AUTH),
    AdapterSpec("amap", "maps", "cn_mainland", "official_mcp", "amap", WAIT_COMMERCIAL_AUTH, LIFE_VERTICALS),
    AdapterSpec("google_maps", "maps", "overseas", "official_url", "google_maps", "READY_DIRECT_URL", LIFE_VERTICALS),
    AdapterSpec("apple_maps", "maps", "overseas", "official_url", "apple_maps", "READY_DIRECT_URL", LIFE_VERTICALS),
    AdapterSpec("meituan", "local_life", "cn_mainland", "official_mcp_candidate", "meituan", WAIT_COMMERCIAL_AUTH),
    *(
        AdapterSpec(adapter_id, "delivery", "country_specific", "official_api_candidate",
                    adapter_id, DEFERRED_OFFICIAL_API_PENDING)
        for adapter_id in ("foodpanda", "grabfood", "uber_eats", "meituan_waimai", "taobao_shangou", "jd_waimai")
    ),
)

ADAPTER_REGISTRY: dict[str, AdapterSpec] = {spec.adapter_id: spec for spec in PINNED_ADAPTERS}


def _resolve_region(
    region: str | None = None,
    *,
    city: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> tuple[str | None, str | None]:
    supplied = str(region or "").strip()
    alias = supplied.lower().replace("-", "_").replace(" ", "_")
    if alias in ("cn", "chn", "china", "mainland_china", "cn_mainland", "中国", "中国大陆"):
        return "cn_mainland", "CN"
    if alias in ("overseas", "international", "global"):
        return "overseas", None
    if supplied.upper() in _ISO_3166_ALPHA2:
        return "overseas", supplied.upper()
    if (lat is not None or lng is not None) and not _is_finite_coord(lat, lng):
        raise MimiLifeError("invalid_coordinates", code="INVALID_COORDINATES")
    location = supplied or str(city or "").strip()
    if location or _is_finite_coord(lat, lng):
        result = MapsRoutingService.classify_destination(location, lat=lat, lng=lng)
        if result["reason"] not in ("default_overseas", "cn_text_heuristic"):
            return result["region"], "CN" if result["region"] == "cn_mainland" else None
    return None, None


@dataclass
class Cart:
    """Server-authoritative unified cart across delivery, shopping, and ride."""

    cart_id: str
    principal: str
    profile: str
    currency: str | None
    items: list[dict[str, Any]]
    coupon_code: str | None
    subtotal_minor: int
    discount_minor: int
    coupon_discount_minor: int
    fees_minor: int
    total_minor: int
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cart_id": self.cart_id,
            "principal": self.principal,
            "profile": self.profile,
            "currency": self.currency,
            "items": list(self.items),
            "coupon_code": self.coupon_code,
            "subtotal_minor": self.subtotal_minor,
            "discount_minor": self.discount_minor,
            "coupon_discount_minor": self.coupon_discount_minor,
            "fees_minor": self.fees_minor,
            "total_minor": self.total_minor,
            "item_count": sum(int(i["quantity"]) for i in self.items),
            "updated_at": self.updated_at,
        }


@dataclass
class Cancellation:
    """Structured order cancellation record."""

    cancellation_id: str
    order_id: str
    reason: str
    cancelled_by: str
    cancellation_fee_minor: int
    previous_fulfillment_status: str
    cancelled_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cancellation_id": self.cancellation_id,
            "order_id": self.order_id,
            "reason": self.reason,
            "cancelled_by": self.cancelled_by,
            "cancellation_fee_minor": self.cancellation_fee_minor,
            "previous_fulfillment_status": self.previous_fulfillment_status,
            "cancelled_at": self.cancelled_at,
        }


@dataclass
class RefundStatus:
    """Structured refund status record linked to payment sandbox or gate."""

    refund_id: str
    order_id: str
    status: str
    refund_amount_minor: int
    currency: str
    payment_refund_ref: str | None
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "refund_id": self.refund_id,
            "order_id": self.order_id,
            "status": self.status,
            "refund_amount_minor": self.refund_amount_minor,
            "currency": self.currency,
            "payment_refund_ref": self.payment_refund_ref,
            "updated_at": self.updated_at,
        }


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_finite_coord(lat: Any, lng: Any) -> bool:
    return (
        isinstance(lat, (int, float))
        and not isinstance(lat, bool)
        and isinstance(lng, (int, float))
        and not isinstance(lng, bool)
        and math.isfinite(lat)
        and math.isfinite(lng)
        and -90.0 <= float(lat) <= 90.0
        and -180.0 <= float(lng) <= 180.0
    )


def _tracking_kind_for_vertical(vertical: str) -> str:
    if vertical == "ride":
        return "ride_tracking"
    if vertical == "delivery":
        return "delivery_tracking"
    return "shopping_tracking"


def _compute_offer_final_minor(
    base_price_minor: int,
    discount_minor: int,
    coupon_discount_minor: int,
    fee_minor: int,
) -> int:
    net_item = max(0, int(base_price_minor) - int(discount_minor) - int(coupon_discount_minor))
    return net_item + max(0, int(fee_minor))


def _default_sandbox_offers() -> list[dict[str, Any]]:
    """Reference sandbox offers (explicitly marked sandbox_reference, never live merchant claims)."""
    return [
        {
            "offer_id": "offer-del-meituan-bento",
            "vertical": "delivery",
            "adapter_id": "meituan_waimai",
            "region": "cn_mainland",
            "merchant_id": "m-mt-bento",
            "merchant_name": "匠心便当 (中关村店)",
            "title": "照烧鸡排双拼便当套餐",
            "description": "热食外卖配送，含米饭与例汤",
            "currency": "CNY",
            "base_price_minor": 4200,
            "discount_minor": 600,
            "coupon_code": "LUNCH5",
            "coupon_discount_minor": 500,
            "delivery_or_service_fee_minor": 400,
            "eta_minutes": 28,
            "rating": 4.8,
            "relevance_score": 0.96,
            "distance_km": 1.8,
            "commission_rate_bps": 150,
            "specs": {
                "cuisine": "Bento",
                "min_order_minor": 2000,
                "packaging_fee_minor": 200,
                "delivery_time_window": "25-35 min",
            },
            "destination_label": "北京海淀区中关村大街1号",
            "lat": 39.9834,
            "lng": 116.3168,
        },
        {
            "offer_id": "offer-shop-shopify-kbd",
            "vertical": "shopping",
            "adapter_id": "shopify_shop",
            "region": "international",
            "merchant_id": "m-shopify-kbd",
            "merchant_name": "KeyCraft Studio",
            "title": "KeyCraft 75% Mechanical Keyboard",
            "description": "Hot-swappable aluminum gasket mechanical keyboard",
            "currency": "USD",
            "base_price_minor": 14900,
            "discount_minor": 1500,
            "coupon_code": "KEY10",
            "coupon_discount_minor": 1000,
            "delivery_or_service_fee_minor": 0,
            "eta_minutes": 2880,
            "rating": 4.9,
            "relevance_score": 0.95,
            "distance_km": None,
            "commission_rate_bps": 200,
            "specs": {
                "sku": "KC-75-ALU",
                "brand": "KeyCraft",
                "variant": "Silver / Tactile",
                "stock_qty": 24,
                "shipping_method": "express_parcel",
            },
            "destination_label": "Seattle Warehouse",
            "lat": 47.6062,
            "lng": -122.3321,
        },
        {
            "offer_id": "offer-ride-didi-express",
            "vertical": "ride",
            "adapter_id": "didi_official_skill",
            "region": "cn_mainland",
            "merchant_id": "m-didi-cn",
            "merchant_name": "滴滴快车",
            "title": "快车舒适出行 (国贸 -> 首都机场T3)",
            "description": "实时估价含优惠券抵扣",
            "currency": "CNY",
            "base_price_minor": 9800,
            "discount_minor": 800,
            "coupon_code": "RIDE10",
            "coupon_discount_minor": 1000,
            "delivery_or_service_fee_minor": 0,
            "eta_minutes": 4,
            "rating": 4.9,
            "relevance_score": 0.97,
            "distance_km": 26.5,
            "commission_rate_bps": 100,
            "specs": {
                "vehicle_type": "express_sedan",
                "pickup": "北京国贸CBD",
                "dropoff": "北京首都国际机场T3",
                "estimated_distance_km": 26.5,
                "surge_multiplier": 1.0,
            },
            "destination_label": "北京首都国际机场T3",
            "lat": 40.0799,
            "lng": 116.6031,
        },
    ]


class MimiLifeService:
    """Unified Mimi Life Engine covering delivery, shopping, and ride under one model."""

    def __init__(
        self,
        *,
        state_db_path: str | Path | None = None,
        payment_sandbox: PaymentSandboxService | None = None,
        credential_provider: Callable[[str], bool] | None = None,
        commercial_auth_provider: Callable[[str], bool] | None = None,
        base_url_provider: Callable[[str], str | None] | None = None,
        apple_maps_base_url: str | None = None,
        clock: Callable[[], datetime] | None = None,
        seed_sandbox_catalog: bool = False,
        quote_ttl_seconds: int = 300,
    ) -> None:
        if state_db_path is None:
            base = os.environ.get("MIMI_V18_STATE_ROOT")
            root = Path(base).expanduser().resolve() if base else Path(tempfile.gettempdir()) / "mimi-v18-life"
            self.state_db_path: str | Path = root / "mimi_life.sqlite3"
        elif str(state_db_path) == ":memory:":
            self.state_db_path = ":memory:"
        else:
            self.state_db_path = Path(state_db_path).expanduser().resolve()

        self._clock = clock or _utc_now
        self._quote_ttl_seconds = max(30, int(quote_ttl_seconds))
        self._credential_provider = credential_provider
        self._commercial_auth_provider = commercial_auth_provider
        self._base_url_provider = base_url_provider
        self._sandbox_enabled = seed_sandbox_catalog
        self._apple_maps_base_url = (
            apple_maps_base_url
            or os.environ.get("MIMI_APPLE_MAPS_BASE_URL")
            or "https://maps.apple.com"
        ).rstrip("/")
        self._lock = threading.RLock()
        self._mem_conn: sqlite3.Connection | None = None

        if self.state_db_path != ":memory:":
            Path(self.state_db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

        if payment_sandbox is not None:
            self._payment_sandbox = payment_sandbox
        elif self.state_db_path == ":memory:":
            self._payment_sandbox = PaymentSandboxService(clock=self._clock, quote_ttl_seconds=self._quote_ttl_seconds)
        else:
            parent = Path(self.state_db_path).parent
            self._payment_sandbox = PaymentSandboxService(
                state_db_path=parent / "payment_sandbox.sqlite3",
                signing_key_path=parent / "payment_sandbox_hmac.key",
                clock=self._clock,
                quote_ttl_seconds=self._quote_ttl_seconds,
            )

        if seed_sandbox_catalog:
            self._seed_catalog_if_empty()

    @property
    def payment_sandbox(self) -> PaymentSandboxService:
        return self._payment_sandbox

    def close(self) -> None:
        with self._lock:
            if self._mem_conn is not None:
                self._mem_conn.close()
                self._mem_conn = None

    def _connect(self) -> sqlite3.Connection:
        if self.state_db_path == ":memory:":
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
                self._mem_conn.execute("PRAGMA foreign_keys=ON")
            return self._mem_conn
        conn = sqlite3.connect(str(self.state_db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        ddl = """
        CREATE TABLE IF NOT EXISTS catalog_offers (
            offer_id TEXT PRIMARY KEY,
            vertical TEXT NOT NULL,
            adapter_id TEXT NOT NULL,
            region TEXT NOT NULL,
            merchant_id TEXT NOT NULL,
            merchant_name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            currency TEXT NOT NULL,
            base_price_minor INTEGER NOT NULL,
            discount_minor INTEGER NOT NULL DEFAULT 0,
            coupon_code TEXT,
            coupon_discount_minor INTEGER NOT NULL DEFAULT 0,
            delivery_or_service_fee_minor INTEGER NOT NULL DEFAULT 0,
            final_price_minor INTEGER NOT NULL,
            eta_minutes INTEGER,
            rating REAL NOT NULL DEFAULT 4.5,
            relevance_score REAL NOT NULL DEFAULT 0.5,
            distance_km REAL,
            commission_rate_bps INTEGER NOT NULL DEFAULT 0,
            specs_json TEXT NOT NULL,
            destination_label TEXT,
            lat REAL,
            lng REAL,
            catalog_mode TEXT NOT NULL DEFAULT 'sandbox_reference',
            availability TEXT NOT NULL DEFAULT 'available',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS addresses (
            address_id TEXT PRIMARY KEY,
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            label TEXT NOT NULL,
            recipient_name TEXT NOT NULL,
            contact_ref TEXT NOT NULL,
            country_code TEXT NOT NULL,
            city TEXT NOT NULL,
            line1 TEXT NOT NULL,
            line2 TEXT,
            postal_code TEXT,
            lat REAL,
            lng REAL,
            is_default INTEGER NOT NULL DEFAULT 0,
            map_provider TEXT NOT NULL DEFAULT 'apple_maps',
            apple_maps_url TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_life_addresses_scope
            ON addresses (principal, profile);

        CREATE TABLE IF NOT EXISTS carts (
            cart_id TEXT NOT NULL,
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            coupon_code TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (principal, profile, cart_id)
        );

        CREATE TABLE IF NOT EXISTS cart_items (
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            cart_id TEXT NOT NULL,
            offer_id TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            PRIMARY KEY (principal, profile, cart_id, offer_id),
            FOREIGN KEY (principal, profile, cart_id)
                REFERENCES carts (principal, profile, cart_id)
                ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS checkout_quotes (
            quote_id TEXT PRIMARY KEY,
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            cart_id TEXT NOT NULL,
            currency TEXT NOT NULL,
            server_total_minor INTEGER NOT NULL,
            items_json TEXT NOT NULL,
            address_json TEXT,
            adapter_gates_json TEXT NOT NULL,
            pay03_handoff_json TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS life_orders (
            order_id TEXT PRIMARY KEY,
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            vertical TEXT NOT NULL,
            adapter_id TEXT NOT NULL,
            execution_mode TEXT NOT NULL,
            order_status TEXT NOT NULL,
            fulfillment_status TEXT NOT NULL,
            tracking_kind TEXT NOT NULL,
            currency TEXT NOT NULL,
            subtotal_minor INTEGER NOT NULL,
            discount_minor INTEGER NOT NULL,
            coupon_discount_minor INTEGER NOT NULL,
            fees_minor INTEGER NOT NULL,
            total_minor INTEGER NOT NULL,
            items_json TEXT NOT NULL,
            address_json TEXT,
            payment_order_id TEXT,
            payment_provider TEXT,
            payment_status TEXT NOT NULL,
            platform_gate_status TEXT NOT NULL,
            fallback_channel TEXT,
            live_executed INTEGER NOT NULL DEFAULT 0,
            eta_minutes INTEGER,
            map_handoff_json TEXT NOT NULL,
            pay03_handoff_json TEXT NOT NULL,
            cancellation_json TEXT,
            refund_status_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_life_orders_scope
            ON life_orders (principal, profile, order_id);

        CREATE TABLE IF NOT EXISTS order_tracking_events (
            event_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            vertical TEXT NOT NULL,
            tracking_kind TEXT NOT NULL,
            from_state TEXT,
            to_state TEXT NOT NULL,
            note TEXT NOT NULL,
            location_label TEXT,
            lat REAL,
            lng REAL,
            eta_minutes INTEGER,
            map_handoff_json TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES life_orders (order_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_life_tracking_order
            ON order_tracking_events (order_id, occurred_at);
        """
        if self.state_db_path == ":memory:":
            conn = self._connect()
            with conn:
                conn.executescript(ddl)
            return
        with closing(self._connect()) as conn, conn:
            conn.executescript(ddl)
        try:
            os.chmod(self.state_db_path, 0o600)
        except OSError:
            pass

    def _seed_catalog_if_empty(self) -> None:
        with self._lock:
            sql = "SELECT COUNT(*) FROM catalog_offers"
            if self.state_db_path == ":memory:":
                count = int(self._connect().execute(sql).fetchone()[0])
            else:
                with closing(self._connect()) as conn:
                    count = int(conn.execute(sql).fetchone()[0])
            if count == 0:
                for raw in _default_sandbox_offers():
                    self.upsert_offer(raw, catalog_mode="sandbox_reference")

    # ------------------------------------------------------------------
    # Sole Map Choice: Apple Maps URL Handoff
    # ------------------------------------------------------------------

    def build_map_handoff(
        self,
        *,
        destination: str | None = None,
        origin: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        label: str | None = None,
        region: str | None = None,
    ) -> dict[str, Any]:
        """Build a region-appropriate official map handoff."""
        resolved, _ = _resolve_region(region, city=destination or origin, lat=lat, lng=lng)
        if resolved != "overseas":
            return {
                "map_provider": "amap" if resolved == "cn_mainland" else None,
                "sole_map_choice": False,
                "map_url": None,
                "auth_state": self.get_adapter_status("amap")["auth_state"] if resolved else "REGION_REQUIRED",
                "destination": destination or label,
                "origin": origin,
                "lat": lat,
                "lng": lng,
            }
        params: dict[str, str] = {}
        clean_dest = str(destination or "").strip()
        clean_orig = str(origin or "").strip()
        clean_label = str(label or "").strip()
        if clean_orig and clean_dest:
            params["saddr"] = clean_orig
            params["daddr"] = clean_dest
        elif _is_finite_coord(lat, lng):
            params["ll"] = f"{float(lat)},{float(lng)}"
            if clean_label or clean_dest:
                params["q"] = clean_label or clean_dest
        elif clean_dest or clean_label:
            params["q"] = clean_dest or clean_label
        else:
            params["q"] = "Current Location"
        url = f"{self._apple_maps_base_url}/?{urllib.parse.urlencode(params)}"
        return {
            "map_provider": APPLE_MAP_ADAPTER_ID,
            "sole_map_choice": False,
            "map_url": url,
            "destination": clean_dest or clean_label or None,
            "origin": clean_orig or None,
            "lat": float(lat) if _is_finite_coord(lat, lng) else None,
            "lng": float(lng) if _is_finite_coord(lat, lng) else None,
        }

    # ------------------------------------------------------------------
    # Pinned Section 1 Adapter Registry & Honest Credential Gating
    # ------------------------------------------------------------------

    def _resolve_adapter_base_url(self, adapter_id: str) -> str | None:
        if callable(self._base_url_provider):
            val = self._base_url_provider(adapter_id)
            if isinstance(val, str) and val.strip():
                return val.strip().rstrip("/")
        if adapter_id == APPLE_MAP_ADAPTER_ID:
            return self._apple_maps_base_url
        env_key = f"MIMI_LIFE_BASE_URL_{adapter_id.upper()}"
        val = os.environ.get(env_key, "").strip()
        return val.rstrip("/") if val else None

    def _has_credentials(self, adapter_id: str) -> bool:
        if callable(self._credential_provider):
            return bool(self._credential_provider(adapter_id))
        env_key = f"MIMI_LIFE_CREDENTIAL_{adapter_id.upper()}"
        return bool(os.environ.get(env_key, "").strip())

    def _has_commercial_auth(self, adapter_id: str) -> bool:
        if callable(self._commercial_auth_provider):
            return bool(self._commercial_auth_provider(adapter_id))
        env_key = f"MIMI_LIFE_COMMERCIAL_AUTH_{adapter_id.upper()}"
        return os.environ.get(env_key, "").strip().lower() in ("1", "true", "approved", "yes")

    def get_adapter_status(self, adapter_id: str) -> dict[str, Any]:
        spec = ADAPTER_REGISTRY.get(str(adapter_id or "").strip())
        if spec is None:
            raise MimiLifeError(f"unknown_adapter:{adapter_id}", code="UNKNOWN_ADAPTER")
        creds = self._has_credentials(spec.adapter_id)
        comm = self._has_commercial_auth(spec.adapter_id)
        shopify_bound = spec.adapter_id == "shopify_shop" and (
            self._resolve_adapter_base_url(spec.adapter_id) == SHOPIFY_MCP_URL
        )
        status = spec.to_dict(credentials_configured=creds, commercial_authorized=comm, search_bound=shopify_bound)
        record = _service_catalog.get_record(spec.service_id)
        status["name"] = record["name"]
        status["service_id"] = record["service_id"]
        status["supported_regions"] = record["supported_regions"]
        if spec.vertical == "local_life":
            status["name"] = f"{record['name']}本地生活"
        status["base_url"] = {
            "shopify_shop": SHOPIFY_MCP_URL if shopify_bound else None,
            "apple_maps": self._apple_maps_base_url,
            "google_maps": "https://www.google.com/maps",
        }.get(spec.adapter_id)
        return status

    def list_adapters(
        self,
        *,
        vertical: str | None = None,
        region: str | None = None,
        city: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
    ) -> dict[str, Any]:
        clean_v = str(vertical).strip().lower() if vertical else None
        if clean_v and clean_v not in ADAPTER_VERTICALS:
            raise MimiLifeError(f"unsupported_vertical:{clean_v}", code="INVALID_VERTICAL")
        resolved, country_code = _resolve_region(region, city=city, lat=lat, lng=lng)
        inventory = region is None and city is None and lat is None and lng is None
        items = [
            self.get_adapter_status(spec.adapter_id)
            for spec in PINNED_ADAPTERS
            if (not clean_v or spec.vertical == clean_v or clean_v in spec.supported_verticals)
            and (inventory or (resolved and spec.available_in(resolved, country_code)))
        ]
        return {
            "region": resolved,
            "country_code": country_code,
            "scope": "inventory" if inventory else "local",
            "sole_map_choice": None,
            "fallback_adapter": None,
            "automation_fallback_allowed": False,
            "total": len(items),
            "adapters": items,
        }

    # ------------------------------------------------------------------
    # Unified Catalog Search & Offer Comparison (Zero Commission Bias)
    # ------------------------------------------------------------------

    def upsert_offer(
        self,
        offer: dict[str, Any],
        *,
        catalog_mode: str = "sandbox_reference",
    ) -> dict[str, Any]:
        vertical = str(offer.get("vertical") or "").strip().lower()
        if vertical not in LIFE_VERTICALS:
            raise MimiLifeError(f"invalid_offer_vertical:{vertical}", code="INVALID_VERTICAL")
        adapter_id = str(offer.get("adapter_id") or "").strip()
        if adapter_id not in ADAPTER_REGISTRY:
            raise MimiLifeError(f"unknown_adapter:{adapter_id}", code="UNKNOWN_ADAPTER")
        if not self._sandbox_enabled or catalog_mode != "sandbox_reference":
            raise MimiLifeError("sandbox_catalog_disabled", code="SANDBOX_ONLY_MODE")
        if ADAPTER_REGISTRY[adapter_id].vertical != vertical:
            raise MimiLifeError("offer_vertical_does_not_match_adapter", code="INVALID_VERTICAL")

        offer_id = str(offer.get("offer_id") or f"offer-{uuid.uuid4().hex[:12]}").strip()
        base_price = int(offer["base_price_minor"])
        discount = int(offer.get("discount_minor", 0))
        coupon_discount = int(offer.get("coupon_discount_minor", 0))
        fee = int(offer.get("delivery_or_service_fee_minor", 0))
        if base_price < 0 or discount < 0 or coupon_discount < 0 or fee < 0:
            raise MimiLifeError("negative_price_or_discount_forbidden", code="INVALID_OFFER_PRICE")
        final_price = _compute_offer_final_minor(base_price, discount, coupon_discount, fee)
        created_at = str(offer.get("created_at") or self._clock().isoformat())

        lat = offer.get("lat")
        lng = offer.get("lng")
        params = (
            offer_id,
            vertical,
            adapter_id,
            str(offer.get("region") or ADAPTER_REGISTRY[adapter_id].region),
            str(offer.get("merchant_id") or f"m-{adapter_id}"),
            str(offer.get("merchant_name") or adapter_id),
            str(offer["title"]),
            str(offer.get("description") or ""),
            str(offer.get("currency") or "USD").upper(),
            base_price,
            discount,
            str(offer["coupon_code"]).strip() if offer.get("coupon_code") else None,
            coupon_discount,
            fee,
            final_price,
            int(offer["eta_minutes"]) if offer.get("eta_minutes") is not None else None,
            float(offer.get("rating", 4.5)),
            float(offer.get("relevance_score", 0.5)),
            float(offer["distance_km"]) if offer.get("distance_km") is not None else None,
            int(offer.get("commission_rate_bps", 0)),
            json.dumps(offer.get("specs") or {}, ensure_ascii=False),
            str(offer["destination_label"]) if offer.get("destination_label") else None,
            float(lat) if _is_finite_coord(lat, lng) else None,
            float(lng) if _is_finite_coord(lat, lng) else None,
            catalog_mode,
            str(offer.get("availability") or "available"),
            created_at,
        )
        sql = """
        INSERT INTO catalog_offers (
            offer_id, vertical, adapter_id, region, merchant_id, merchant_name,
            title, description, currency, base_price_minor, discount_minor,
            coupon_code, coupon_discount_minor, delivery_or_service_fee_minor,
            final_price_minor, eta_minutes, rating, relevance_score, distance_km,
            commission_rate_bps, specs_json, destination_label, lat, lng,
            catalog_mode, availability, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(offer_id) DO UPDATE SET
            vertical = excluded.vertical,
            adapter_id = excluded.adapter_id,
            region = excluded.region,
            merchant_id = excluded.merchant_id,
            merchant_name = excluded.merchant_name,
            title = excluded.title,
            description = excluded.description,
            currency = excluded.currency,
            base_price_minor = excluded.base_price_minor,
            discount_minor = excluded.discount_minor,
            coupon_code = excluded.coupon_code,
            coupon_discount_minor = excluded.coupon_discount_minor,
            delivery_or_service_fee_minor = excluded.delivery_or_service_fee_minor,
            final_price_minor = excluded.final_price_minor,
            eta_minutes = excluded.eta_minutes,
            rating = excluded.rating,
            relevance_score = excluded.relevance_score,
            distance_km = excluded.distance_km,
            commission_rate_bps = excluded.commission_rate_bps,
            specs_json = excluded.specs_json,
            destination_label = excluded.destination_label,
            lat = excluded.lat,
            lng = excluded.lng,
            catalog_mode = excluded.catalog_mode,
            availability = excluded.availability
        """
        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    conn.execute(sql, params)
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute(sql, params)
        return self.get_offer(offer_id)  # type: ignore[return-value]

    def _offer_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        adapter_state = self.get_adapter_status(row["adapter_id"])
        specs = json.loads(row["specs_json"])
        origin = specs.get("pickup") if row["vertical"] == "ride" else None
        destination = specs.get("dropoff") if row["vertical"] == "ride" else row["destination_label"]
        map_handoff = self.build_map_handoff(
            destination=destination,
            origin=origin,
            lat=row["lat"],
            lng=row["lng"],
            label=row["merchant_name"],
            region=row["region"],
        )
        total_savings = int(row["discount_minor"]) + int(row["coupon_discount_minor"])
        return {
            "offer_id": row["offer_id"],
            "vertical": row["vertical"],
            "adapter_id": row["adapter_id"],
            "region": row["region"],
            "merchant_id": row["merchant_id"],
            "merchant_name": row["merchant_name"],
            "title": row["title"],
            "description": row["description"],
            "currency": row["currency"],
            "base_price_minor": int(row["base_price_minor"]),
            "discount_minor": int(row["discount_minor"]),
            "coupon_code": row["coupon_code"],
            "coupon_discount_minor": int(row["coupon_discount_minor"]),
            "total_savings_minor": total_savings,
            "delivery_or_service_fee_minor": int(row["delivery_or_service_fee_minor"]),
            "final_price_minor": int(row["final_price_minor"]),
            "eta_minutes": row["eta_minutes"],
            "rating": float(row["rating"]),
            "relevance_score": float(row["relevance_score"]),
            "distance_km": row["distance_km"],
            "commission_rate_bps": int(row["commission_rate_bps"]),
            "specs": specs,
            "availability": row["availability"],
            "catalog_mode": row["catalog_mode"],
            "auth_state": adapter_state["auth_state"],
            "fallback": adapter_state["fallback"],
            "live_ready": adapter_state["live_ready"],
            "map_handoff": map_handoff,
        }

    def get_offer(self, offer_id: str) -> dict[str, Any] | None:
        clean_id = str(offer_id or "").strip()
        if not clean_id:
            return None
        sql = "SELECT * FROM catalog_offers WHERE offer_id = ? LIMIT 1"
        with self._lock:
            if self.state_db_path == ":memory:":
                row = self._connect().execute(sql, (clean_id,)).fetchone()
            else:
                with closing(self._connect()) as conn:
                    row = conn.execute(sql, (clean_id,)).fetchone()
        if (row is None or not self._sandbox_enabled or row["catalog_mode"] != "sandbox_reference"
                or row["adapter_id"] not in ADAPTER_REGISTRY
                or ADAPTER_REGISTRY[row["adapter_id"]].vertical != row["vertical"]):
            return None
        return self._offer_row_to_dict(row)

    def search_offers(
        self,
        *,
        query: str | None = None,
        vertical: str | None = None,
        region: str | None = None,
        city: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        adapter_id: str | None = None,
        sort_by: str = "organic",
        max_price_minor: int | None = None,
        coupon_only: bool = False,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search unified offers with organic sorting NEVER distorted by commission/affiliate rate."""
        clean_sort = str(sort_by or "organic").strip().lower()
        if clean_sort in FORBIDDEN_COMMISSION_SORT_MODES:
            raise OrganicSortIntegrityError("commission_biased_sorting_forbidden")
        if clean_sort not in SORT_MODES:
            raise MimiLifeError(f"unsupported_sort_mode:{clean_sort}", code="INVALID_SORT_MODE")

        clean_v = str(vertical).strip().lower() if vertical else None
        if clean_v and clean_v not in LIFE_VERTICALS:
            raise MimiLifeError(f"unsupported_vertical:{clean_v}", code="INVALID_VERTICAL")

        clean_adapter = str(adapter_id).strip() if adapter_id else None
        if clean_adapter and clean_adapter not in ADAPTER_REGISTRY:
            raise MimiLifeError(f"unknown_adapter:{clean_adapter}", code="UNKNOWN_ADAPTER")

        catalog = self.list_adapters(vertical=clean_v, region=region, city=city, lat=lat, lng=lng)
        resolved = catalog["region"]
        adapters = [
            item for item in catalog["adapters"]
            if resolved and (not clean_adapter or item["adapter_id"] == clean_adapter)
        ]
        service_adapters = [item for item in adapters if item["vertical"] in LIFE_VERTICALS]
        if query is not None and not isinstance(query, str):
            raise MimiLifeError("query_must_be_text", code="INVALID_QUERY")
        query_text = (query or "").strip()
        if contains_sensitive_payment_fields(query_text):
            raise MimiLifeError("sensitive_payment_data_forbidden_in_search", code="SENSITIVE_PAYMENT_FIELD_FORBIDDEN")
        offers: list[dict[str, Any]] = []
        warnings: list[str] = []
        if not resolved:
            status = "REGION_REQUIRED"
        elif not service_adapters:
            status = "ADAPTER_UNAVAILABLE_IN_REGION"
        else:
            gates = {item["auth_state"] for item in service_adapters}
            status = next(iter(gates)) if len(gates) == 1 else "OFFICIAL_SERVICES_GATED"
            if clean_v == "delivery":
                status = DEFERRED_OFFICIAL_API_PENDING
            if any(item["search_ready"] for item in service_adapters) and query_text:
                if not catalog["country_code"]:
                    status = "COUNTRY_REQUIRED"
                else:
                    try:
                        offers, warnings = self._search_shopify(query_text, catalog["country_code"], limit)
                    except (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError):
                        status = "UNVERIFIED"
                    else:
                        status = "OK"
            elif self._sandbox_enabled:
                offers = self._search_sandbox_offers(query_text, service_adapters, resolved)
                if offers:
                    status = "SANDBOX_REFERENCE"

        if max_price_minor is not None:
            offers = [item for item in offers if item["final_price_minor"] <= int(max_price_minor)]
        if coupon_only:
            offers = [item for item in offers if item["discount_minor"] or item["coupon_discount_minor"]]

        # Organic sort key strictly excludes commission_rate_bps.
        if clean_sort == "organic":
            offers.sort(
                key=lambda o: (
                    -float(o["_query_match_score"]),
                    -float(o["relevance_score"]),
                    int(o["final_price_minor"]),
                    int(o["eta_minutes"]) if o["eta_minutes"] is not None else 999999,
                    -float(o["rating"] or 0),
                    str(o["offer_id"]),
                )
            )
        elif clean_sort == "price_asc":
            offers.sort(key=lambda o: (int(o["final_price_minor"]), -float(o["relevance_score"]), str(o["offer_id"])))
        elif clean_sort == "price_desc":
            offers.sort(key=lambda o: (-int(o["final_price_minor"]), -float(o["relevance_score"]), str(o["offer_id"])))
        elif clean_sort == "eta_asc":
            offers.sort(
                key=lambda o: (
                    int(o["eta_minutes"]) if o["eta_minutes"] is not None else 999999,
                    int(o["final_price_minor"]),
                    str(o["offer_id"]),
                )
            )
        elif clean_sort == "rating_desc":
            offers.sort(key=lambda o: (-float(o["rating"] or 0), int(o["final_price_minor"]), str(o["offer_id"])))

        bounded = offers[: max(1, min(100, int(limit)))]
        for item in bounded:
            item.pop("_query_match_score", None)

        return {
            "sort_by": clean_sort,
            "organic_sort_guaranteed": True,
            "commission_distorted": False,
            "region": resolved,
            "country_code": catalog["country_code"],
            "status": status,
            "warnings": warnings,
            "adapters": adapters,
            "fallback": None,
            "automation_fallback_allowed": False,
            "sole_map_choice": None,
            "total": len(bounded),
            "offers": bounded,
        }

    @staticmethod
    def _search_shopify(
        query: str, country_code: str, limit: int,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Call Shopify's public, stateless Shop MCP search with an explicit buyer market."""
        tool = "search_catalog"
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": tool,
                "arguments": {"catalog": {
                    "query": query,
                    "context": {"address_country": country_code},
                    "pagination": {"limit": max(1, min(50, int(limit)))},
                }},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": SHOPIFY_MCP_PROTOCOL,
                    "io.modelcontextprotocol/clientInfo": {"name": "Mimi Life", "version": "18"},
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        # Fixed TLS host. HTTPSConnection neither follows redirects nor sends browser cookies.
        with closing(HTTPSConnection(SHOPIFY_MCP_HOST, timeout=5)) as connection:
            connection.request("POST", "/", body=json.dumps(request).encode("utf-8"), headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": SHOPIFY_MCP_PROTOCOL,
                "Mcp-Method": "tools/call",
                "Mcp-Name": tool,
            })
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("shopify_mcp_http_error")
            raw = response.read(SHOPIFY_RESPONSE_MAX_BYTES + 1)
        if len(raw) > SHOPIFY_RESPONSE_MAX_BYTES:
            raise ValueError("shopify_mcp_response_too_large")
        message = json.loads(raw)
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or message.get("id") != 1 or "error" in message):
            raise ValueError("invalid_shopify_mcp_response")
        result = message["result"]
        if not isinstance(result, dict) or result.get("isError"):
            raise ValueError("shopify_mcp_tool_error")
        document = result["structuredContent"]
        products = document["products"]
        if not isinstance(products, list):
            raise ValueError("invalid_shopify_products")
        warnings = [
            item["content"] for item in document.get("messages", [])
            if item["type"] == "warning" and isinstance(item["content"], str)
        ]
        offers = []
        for product in products[:50]:
            for variant in product["variants"][:1]:
                if variant["availability"]["available"] is not True:
                    continue
                price = variant["price"]["amount"]
                currency = variant["price"]["currency"]
                offer_id, title, seller = variant["id"], product["title"], variant["seller"]["name"]
                if (type(price) is not int or price < 0 or not isinstance(currency, str)
                        or not re.fullmatch(r"[A-Z]{3}", currency)
                        or not all(isinstance(value, str) and value.strip() for value in (offer_id, title, seller))):
                    raise ValueError("invalid_shopify_offer")
                offers.append({
                    "offer_id": offer_id,
                    "title": title,
                    "merchant_name": seller,
                    "currency": currency,
                    "base_price_minor": price,
                    "final_price_minor": price,
                    "discount_minor": 0,
                    "coupon_discount_minor": 0,
                    "eta_minutes": None,
                    "rating": None,
                    "relevance_score": 0,
                    "vertical": "shopping",
                    "region": "overseas",
                    "adapter_id": "shopify_shop",
                    "catalog_mode": "official_mcp",
                    "live_ready": False,
                    "fallback": None,
                    "_query_match_score": 1.0,
                })
        return offers, warnings

    def _search_sandbox_offers(
        self, query: str, adapters: list[dict[str, Any]], region: str,
    ) -> list[dict[str, Any]]:
        adapter_ids = {item["adapter_id"]: item["vertical"] for item in adapters}
        sql = "SELECT * FROM catalog_offers WHERE catalog_mode = 'sandbox_reference' AND availability != 'unavailable'"
        with self._lock:
            if self.state_db_path == ":memory:":
                rows = self._connect().execute(sql).fetchall()
            else:
                with closing(self._connect()) as conn:
                    rows = conn.execute(sql).fetchall()
        tokens = query.lower().split()
        offers = []
        for row in rows:
            if adapter_ids.get(row["adapter_id"]) != row["vertical"] or _resolve_region(row["region"])[0] != region:
                continue
            item = self._offer_row_to_dict(row)
            haystack = " ".join((item["title"], item["description"], item["merchant_name"],
                                 item["vertical"], item["adapter_id"],
                                 json.dumps(item["specs"], ensure_ascii=False))).lower()
            hits = sum(token in haystack for token in tokens)
            if not tokens or hits:
                item["_query_match_score"] = hits / len(tokens) if tokens else 1.0
                offers.append(item)
        return offers

    def compare_offers(self, offer_ids: list[str]) -> dict[str, Any]:
        """Compare offers across prices, discounts, coupons, ETAs, and honest auth gates."""
        if not isinstance(offer_ids, list) or not offer_ids:
            raise MimiLifeError("offer_ids_required", code="INVALID_COMPARE_REQUEST")
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_id in offer_ids:
            oid = str(raw_id or "").strip()
            if not oid or oid in seen:
                continue
            seen.add(oid)
            offer = self.get_offer(oid)
            if offer is None:
                raise MimiLifeError(f"offer_not_found:{oid}", code="OFFER_NOT_FOUND")
            base_plus_fee = offer["base_price_minor"] + offer["delivery_or_service_fee_minor"]
            savings = offer["total_savings_minor"]
            effective_pct = round((savings / base_plus_fee) * 100.0, 2) if base_plus_fee > 0 else 0.0
            items.append({
                "offer_id": offer["offer_id"],
                "vertical": offer["vertical"],
                "adapter_id": offer["adapter_id"],
                "merchant_name": offer["merchant_name"],
                "title": offer["title"],
                "currency": offer["currency"],
                "base_price_minor": offer["base_price_minor"],
                "discount_minor": offer["discount_minor"],
                "coupon_code": offer["coupon_code"],
                "coupon_discount_minor": offer["coupon_discount_minor"],
                "total_savings_minor": savings,
                "effective_discount_pct": effective_pct,
                "delivery_or_service_fee_minor": offer["delivery_or_service_fee_minor"],
                "final_price_minor": offer["final_price_minor"],
                "eta_minutes": offer["eta_minutes"],
                "rating": offer["rating"],
                "specs": offer["specs"],
                "auth_state": offer["auth_state"],
                "fallback": offer["fallback"],
            })

        if not items:
            raise MimiLifeError("offer_ids_required", code="INVALID_COMPARE_REQUEST")

        # Organic price/savings/ETA comparison (never commission-biased).
        items.sort(key=lambda x: (x["final_price_minor"], -x["total_savings_minor"], x["offer_id"]))
        best_net = min(items, key=lambda x: (x["final_price_minor"], x["offer_id"]))
        best_savings = max(items, key=lambda x: (x["total_savings_minor"], -x["final_price_minor"]))
        with_eta = [x for x in items if x["eta_minutes"] is not None]
        fastest_eta = min(with_eta, key=lambda x: (int(x["eta_minutes"]), x["final_price_minor"])) if with_eta else None

        return {
            "commission_distorted": False,
            "best_net_price_offer_id": best_net["offer_id"],
            "best_savings_offer_id": best_savings["offer_id"],
            "fastest_eta_offer_id": fastest_eta["offer_id"] if fastest_eta else None,
            "comparisons": items,
        }

    # ------------------------------------------------------------------
    # Unified Address Book
    # ------------------------------------------------------------------

    def add_address(
        self,
        *,
        principal: str,
        profile: str,
        label: str,
        recipient_name: str,
        contact_ref: str,
        country_code: str,
        city: str,
        line1: str,
        line2: str | None = None,
        postal_code: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        is_default: bool = False,
    ) -> dict[str, Any]:
        clean_p = str(principal or "").strip()
        clean_prof = str(profile or "").strip()
        if not clean_p or not clean_prof:
            raise MimiLifeError("principal_and_profile_required", code="INVALID_PRINCIPAL")
        clean_line1 = str(line1 or "").strip()
        clean_city = str(city or "").strip()
        if not clean_line1 or not clean_city:
            raise MimiLifeError("address_city_and_line1_required", code="INVALID_ADDRESS")
        if (lat is None) != (lng is None):
            raise MimiLifeError("lat_and_lng_must_be_paired", code="INVALID_ADDRESS")
        if lat is not None and not _is_finite_coord(lat, lng):
            raise MimiLifeError("invalid_coordinates", code="INVALID_ADDRESS")

        addr_id = f"addr-{uuid.uuid4().hex[:12]}"
        now_iso = self._clock().isoformat()
        full_dest = ", ".join(p for p in (clean_line1, clean_city, str(country_code or "").strip()) if p)
        handoff = self.build_map_handoff(destination=full_dest, lat=lat, lng=lng, label=label, region=country_code)

        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                if is_default:
                    conn.execute(
                        "UPDATE addresses SET is_default = 0 WHERE principal = ? AND profile = ?",
                        (clean_p, clean_prof),
                    )
                conn.execute(
                    """
                    INSERT INTO addresses (
                        address_id, principal, profile, label, recipient_name, contact_ref,
                        country_code, city, line1, line2, postal_code, lat, lng,
                        is_default, map_provider, apple_maps_url, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        addr_id,
                        clean_p,
                        clean_prof,
                        str(label or "Default").strip(),
                        str(recipient_name or "").strip(),
                        str(contact_ref or "").strip(),
                        str(country_code or "").strip().upper(),
                        clean_city,
                        clean_line1,
                        str(line2).strip() if line2 else None,
                        str(postal_code).strip() if postal_code else None,
                        float(lat) if lat is not None else None,
                        float(lng) if lng is not None else None,
                        1 if is_default else 0,
                        handoff["map_provider"] or "",
                        handoff["map_url"] or "",
                        now_iso,
                        now_iso,
                    ),
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)
        return self.get_address(principal=clean_p, profile=clean_prof, address_id=addr_id)  # type: ignore[return-value]

    def _address_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        region, _ = _resolve_region(row["country_code"], city=row["city"], lat=row["lat"], lng=row["lng"])
        map_provider = "amap" if region == "cn_mainland" else APPLE_MAP_ADAPTER_ID if region else None
        return {
            "address_id": row["address_id"],
            "principal": row["principal"],
            "profile": row["profile"],
            "label": row["label"],
            "recipient_name": row["recipient_name"],
            "contact_ref": row["contact_ref"],
            "country_code": row["country_code"],
            "city": row["city"],
            "line1": row["line1"],
            "line2": row["line2"],
            "postal_code": row["postal_code"],
            "lat": row["lat"],
            "lng": row["lng"],
            "is_default": bool(row["is_default"]),
            "map_provider": map_provider,
            "apple_maps_url": (row["apple_maps_url"] or None) if map_provider == APPLE_MAP_ADAPTER_ID else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_addresses(self, *, principal: str, profile: str) -> list[dict[str, Any]]:
        sql = """
        SELECT * FROM addresses
        WHERE principal = ? AND profile = ?
        ORDER BY is_default DESC, created_at ASC
        """
        with self._lock:
            if self.state_db_path == ":memory:":
                rows = self._connect().execute(sql, (principal, profile)).fetchall()
            else:
                with closing(self._connect()) as conn:
                    rows = conn.execute(sql, (principal, profile)).fetchall()
        return [self._address_row_to_dict(r) for r in rows]

    def get_address(self, *, principal: str, profile: str, address_id: str) -> dict[str, Any] | None:
        sql = "SELECT * FROM addresses WHERE address_id = ? LIMIT 1"
        with self._lock:
            if self.state_db_path == ":memory:":
                row = self._connect().execute(sql, (str(address_id or "").strip(),)).fetchone()
            else:
                with closing(self._connect()) as conn:
                    row = conn.execute(sql, (str(address_id or "").strip(),)).fetchone()
        if row is None:
            return None
        if row["principal"] != principal or row["profile"] != profile:
            raise CrossUserPaymentIsolationError("cross_user_address_access_denied")
        return self._address_row_to_dict(row)

    def delete_address(self, *, principal: str, profile: str, address_id: str) -> bool:
        existing = self.get_address(principal=principal, profile=profile, address_id=address_id)
        if existing is None:
            return False
        sql = "DELETE FROM addresses WHERE address_id = ? AND principal = ? AND profile = ?"
        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    conn.execute(sql, (address_id, principal, profile))
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute(sql, (address_id, principal, profile))
        return True

    # ------------------------------------------------------------------
    # Server-Authoritative Unified Cart & Checkout Quotes
    # ------------------------------------------------------------------

    def _ensure_cart_row(self, conn: sqlite3.Connection, principal: str, profile: str, cart_id: str) -> None:
        now_iso = self._clock().isoformat()
        conn.execute(
            """
            INSERT OR IGNORE INTO carts (cart_id, principal, profile, coupon_code, updated_at)
            VALUES (?, ?, ?, NULL, ?)
            """,
            (cart_id, principal, profile, now_iso),
        )

    def _compute_cart(self, principal: str, profile: str, cart_id: str = "default") -> Cart:
        with self._lock:
            def _load(conn: sqlite3.Connection) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
                c_row = conn.execute(
                    "SELECT * FROM carts WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (principal, profile, cart_id),
                ).fetchone()
                i_rows = conn.execute(
                    """
                    SELECT ci.offer_id, ci.quantity, ci.added_at, co.*
                    FROM cart_items ci
                    JOIN catalog_offers co ON co.offer_id = ci.offer_id
                    WHERE ci.principal = ? AND ci.profile = ? AND ci.cart_id = ?
                    ORDER BY ci.added_at ASC, ci.offer_id ASC
                    """,
                    (principal, profile, cart_id),
                ).fetchall()
                return c_row, i_rows

            if self.state_db_path == ":memory:":
                cart_row, item_rows = _load(self._connect())
            else:
                with closing(self._connect()) as conn:
                    cart_row, item_rows = _load(conn)

        items: list[dict[str, Any]] = []
        subtotal_minor = 0
        discount_minor = 0
        coupon_discount_minor = 0
        fees_minor = 0
        currency: str | None = None
        applied_coupon = cart_row["coupon_code"] if cart_row is not None else None

        for row in item_rows:
            spec = ADAPTER_REGISTRY.get(row["adapter_id"])
            if not self._sandbox_enabled or spec is None or spec.vertical != row["vertical"]:
                continue
            qty = int(row["quantity"])
            row_currency = str(row["currency"]).upper()
            if currency is None:
                currency = row_currency
            base_unit = int(row["base_price_minor"])
            disc_unit = int(row["discount_minor"])
            fee_unit = int(row["delivery_or_service_fee_minor"])

            line_coupon_unit = 0
            if row["coupon_code"] and (applied_coupon is None or applied_coupon == row["coupon_code"]):
                line_coupon_unit = int(row["coupon_discount_minor"])

            line_subtotal = base_unit * qty
            line_discount = disc_unit * qty
            line_coupon = min(max(0, line_subtotal - line_discount), line_coupon_unit * qty)
            line_fees = fee_unit
            line_total = max(0, line_subtotal - line_discount - line_coupon) + line_fees

            subtotal_minor += line_subtotal
            discount_minor += line_discount
            coupon_discount_minor += line_coupon
            fees_minor += line_fees

            items.append({
                "offer_id": row["offer_id"],
                "vertical": row["vertical"],
                "adapter_id": row["adapter_id"],
                "region": row["region"],
                "merchant_id": row["merchant_id"],
                "merchant_name": row["merchant_name"],
                "title": row["title"],
                "currency": row_currency,
                "quantity": qty,
                "unit_price_minor": base_unit,
                "unit_discount_minor": disc_unit,
                "coupon_code": row["coupon_code"] if line_coupon > 0 else None,
                "line_coupon_discount_minor": line_coupon,
                "line_fee_minor": line_fees,
                "line_total_minor": line_total,
                "specs": json.loads(row["specs_json"]),
            })

        total_minor = max(0, subtotal_minor - discount_minor - coupon_discount_minor) + fees_minor
        updated_at = cart_row["updated_at"] if cart_row is not None else self._clock().isoformat()
        return Cart(
            cart_id=cart_id,
            principal=principal,
            profile=profile,
            currency=currency,
            items=items,
            coupon_code=applied_coupon,
            subtotal_minor=subtotal_minor,
            discount_minor=discount_minor,
            coupon_discount_minor=coupon_discount_minor,
            fees_minor=fees_minor,
            total_minor=total_minor,
            updated_at=updated_at,
        )

    def get_cart(self, *, principal: str, profile: str, cart_id: str = "default") -> dict[str, Any]:
        return self._compute_cart(principal, profile, cart_id).to_dict()

    def add_to_cart(
        self,
        *,
        principal: str,
        profile: str,
        offer_id: str,
        quantity: int = 1,
        cart_id: str = "default",
        claimed_unit_price_minor: int | None = None,
    ) -> dict[str, Any]:
        qty = int(quantity)
        if qty <= 0:
            raise MimiLifeError("quantity_must_be_positive", code="INVALID_CART_QUANTITY")
        offer = self.get_offer(offer_id)
        if offer is None:
            raise MimiLifeError(f"offer_not_found:{offer_id}", code="OFFER_NOT_FOUND")
        if claimed_unit_price_minor is not None and int(claimed_unit_price_minor) != int(offer["base_price_minor"]):
            raise ServerAuthoritativeAmountMismatch(
                f"claimed_unit_price={claimed_unit_price_minor} != server_unit_price={offer['base_price_minor']}"
            )

        now_iso = self._clock().isoformat()
        with self._lock:
            existing_cart = self._compute_cart(principal, profile, cart_id)
            if existing_cart.currency is not None and existing_cart.currency != offer["currency"]:
                raise MimiLifeError("mixed_currency_cart_unsupported", code="MIXED_CURRENCY_CART")

            def _write(conn: sqlite3.Connection) -> None:
                self._ensure_cart_row(conn, principal, profile, cart_id)
                conn.execute(
                    """
                    INSERT INTO cart_items (principal, profile, cart_id, offer_id, quantity, added_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(principal, profile, cart_id, offer_id) DO UPDATE SET
                        quantity = cart_items.quantity + excluded.quantity
                    """,
                    (principal, profile, cart_id, offer["offer_id"], qty, now_iso),
                )
                conn.execute(
                    "UPDATE carts SET updated_at = ? WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (now_iso, principal, profile, cart_id),
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)
        return self.get_cart(principal=principal, profile=profile, cart_id=cart_id)

    def remove_from_cart(
        self,
        *,
        principal: str,
        profile: str,
        offer_id: str,
        cart_id: str = "default",
    ) -> dict[str, Any]:
        now_iso = self._clock().isoformat()
        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(
                    "DELETE FROM cart_items WHERE principal = ? AND profile = ? AND cart_id = ? AND offer_id = ?",
                    (principal, profile, cart_id, offer_id),
                )
                conn.execute(
                    "UPDATE carts SET updated_at = ? WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (now_iso, principal, profile, cart_id),
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)
        return self.get_cart(principal=principal, profile=profile, cart_id=cart_id)

    def clear_cart(self, *, principal: str, profile: str, cart_id: str = "default") -> dict[str, Any]:
        now_iso = self._clock().isoformat()
        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(
                    "DELETE FROM cart_items WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (principal, profile, cart_id),
                )
                conn.execute(
                    "UPDATE carts SET coupon_code = NULL, updated_at = ? WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (now_iso, principal, profile, cart_id),
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)
        return self.get_cart(principal=principal, profile=profile, cart_id=cart_id)

    def apply_coupon(
        self,
        *,
        principal: str,
        profile: str,
        coupon_code: str | None,
        cart_id: str = "default",
    ) -> dict[str, Any]:
        clean_code = str(coupon_code).strip() if coupon_code else None
        now_iso = self._clock().isoformat()
        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                self._ensure_cart_row(conn, principal, profile, cart_id)
                conn.execute(
                    "UPDATE carts SET coupon_code = ?, updated_at = ? WHERE principal = ? AND profile = ? AND cart_id = ?",
                    (clean_code, now_iso, principal, profile, cart_id),
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)
        return self.get_cart(principal=principal, profile=profile, cart_id=cart_id)

    def quote_cart(
        self,
        *,
        principal: str,
        profile: str,
        cart_id: str = "default",
        address_id: str | None = None,
        payment_provider: str = "stripe",
        sandbox_mode: bool = True,
    ) -> dict[str, Any]:
        if sandbox_mode and not self._sandbox_enabled:
            raise MimiLifeError("sandbox_checkout_disabled", code="SANDBOX_ONLY_MODE")
        cart = self._compute_cart(principal, profile, cart_id)
        if not cart.items:
            raise MimiLifeError("cart_is_empty", code="EMPTY_CART")
        if payment_provider not in PAYMENT_PROVIDERS:
            raise PaymentSandboxError(f"unsupported_payment_provider:{payment_provider}", code="UNSUPPORTED_PROVIDER")

        address = (
            self.get_address(principal=principal, profile=profile, address_id=address_id)
            if address_id
            else None
        )
        if address_id and address is None:
            raise MimiLifeError(f"address_not_found:{address_id}", code="ADDRESS_NOT_FOUND")

        adapter_gates = {
            item["adapter_id"]: self.get_adapter_status(item["adapter_id"])
            for item in cart.items
        }
        quote_id = f"quote-{uuid.uuid4().hex[:12]}"
        now = self._clock()
        expires_at = (now + timedelta(seconds=self._quote_ttl_seconds)).isoformat()
        pay03_handoff = {
            "handoff_protocol": "PAY03",
            "ready": sandbox_mode is True,
            "fallback": None,
            "provider": payment_provider,
            "amount_minor": cart.total_minor,
            "currency": cart.currency or "USD",
            "sandbox_mode": bool(sandbox_mode),
            "user_takeover_required": True,
            "model_self_approval_blocked": True,
            "supported_providers": list(PAYMENT_PROVIDERS),
            "supported_card_brands": list(SANDBOX_CARD_BRANDS),
        }

        with self._lock:
            sql = """
            INSERT INTO checkout_quotes (
                quote_id, principal, profile, cart_id, currency, server_total_minor,
                items_json, address_json, adapter_gates_json, pay03_handoff_json, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            params = (
                quote_id,
                principal,
                profile,
                cart_id,
                cart.currency or "USD",
                cart.total_minor,
                json.dumps(cart.items, ensure_ascii=False),
                json.dumps(address, ensure_ascii=False) if address else None,
                json.dumps(adapter_gates, ensure_ascii=False),
                json.dumps(pay03_handoff, ensure_ascii=False),
                expires_at,
                now.isoformat(),
            )
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    conn.execute(sql, params)
            else:
                with closing(self._connect()) as conn, conn:
                    conn.execute(sql, params)

        return {
            "quote_id": quote_id,
            "cart": cart.to_dict(),
            "address": address,
            "server_total_minor": cart.total_minor,
            "currency": cart.currency or "USD",
            "adapter_gates": adapter_gates,
            "pay03_handoff": pay03_handoff,
            "expires_at": expires_at,
        }

    # ------------------------------------------------------------------
    # MGRS-Gated Order Creation, PAY03 Payment Sandbox Handoff & Tracking
    # ------------------------------------------------------------------

    @staticmethod
    def _enforce_user_actor(*, actor: str, user_authenticated: bool, model_approved: bool = False) -> None:
        if model_approved is True or str(actor or "").strip().lower() != "user":
            raise MGRSE3G12Violation("MGRS_E3_G12: model self-approval forbidden; authenticated user takeover required")
        if user_authenticated is not True:
            raise MGRSE3G12Violation("MGRS_E3_G12: authenticated user session required")

    @staticmethod
    def _build_sandbox_line_items(items: list[dict[str, Any]], total_minor: int) -> list[dict[str, Any]]:
        """Build exact integer PaymentSandboxService line items summing to server total_minor."""
        sandbox_items: list[dict[str, Any]] = []
        running = 0
        for it in items:
            qty = int(it["quantity"])
            line_total = int(it["line_total_minor"])
            unit, rem = divmod(line_total, qty)
            if rem == 0:
                sandbox_items.append({
                    "sku": it["offer_id"],
                    "title": it["title"],
                    "quantity": qty,
                    "unit_price_minor": unit,
                })
            else:
                if qty > 1:
                    sandbox_items.append({
                        "sku": it["offer_id"],
                        "title": it["title"],
                        "quantity": qty - 1,
                        "unit_price_minor": unit,
                    })
                sandbox_items.append({
                    "sku": f"{it['offer_id']}-adj",
                    "title": f"{it['title']} (net)",
                    "quantity": 1,
                    "unit_price_minor": unit + rem,
                })
            running += line_total

        if running != total_minor:
            diff = total_minor - running
            if diff > 0:
                sandbox_items.append({
                    "sku": "service-fee-adj",
                    "title": "Service Fee",
                    "quantity": 1,
                    "unit_price_minor": diff,
                })
        return sandbox_items

    def _insert_tracking_event(
        self,
        conn: sqlite3.Connection,
        *,
        order_id: str,
        vertical: str,
        tracking_kind: str,
        from_state: str | None,
        to_state: str,
        note: str,
        location_label: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        eta_minutes: int | None = None,
    ) -> dict[str, Any]:
        event_id = f"trk-{uuid.uuid4().hex[:12]}"
        occurred_at = self._clock().isoformat()
        map_handoff = self.build_map_handoff(
            destination=location_label,
            lat=lat,
            lng=lng,
            label=location_label,
        )
        conn.execute(
            """
            INSERT INTO order_tracking_events (
                event_id, order_id, vertical, tracking_kind, from_state, to_state,
                note, location_label, lat, lng, eta_minutes, map_handoff_json, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                order_id,
                vertical,
                tracking_kind,
                from_state,
                to_state,
                note,
                location_label,
                float(lat) if _is_finite_coord(lat, lng) else None,
                float(lng) if _is_finite_coord(lat, lng) else None,
                eta_minutes,
                json.dumps(map_handoff, ensure_ascii=False),
                occurred_at,
            ),
        )
        return {
            "event_id": event_id,
            "order_id": order_id,
            "vertical": vertical,
            "tracking_kind": tracking_kind,
            "from_state": from_state,
            "to_state": to_state,
            "note": note,
            "location_label": location_label,
            "lat": float(lat) if _is_finite_coord(lat, lng) else None,
            "lng": float(lng) if _is_finite_coord(lat, lng) else None,
            "eta_minutes": eta_minutes,
            "map_handoff": map_handoff,
            "occurred_at": occurred_at,
        }

    def create_order(
        self,
        *,
        principal: str,
        profile: str,
        cart_id: str = "default",
        offer_id: str | None = None,
        quantity: int = 1,
        address_id: str | None = None,
        payment_provider: str = "stripe",
        execution_mode: str = "sandbox",
        claimed_total_minor: int | None = None,
        actor: str = "user",
        user_authenticated: bool = True,
        model_approved: bool = False,
        clear_cart_after: bool = True,
    ) -> dict[str, Any]:
        """Create a server-authoritative unified Mimi Life order with MGRS & PAY03 handoff."""
        self._enforce_user_actor(
            actor=actor,
            user_authenticated=user_authenticated,
            model_approved=model_approved,
        )
        clean_mode = str(execution_mode or "sandbox").strip().lower()
        if clean_mode not in ("sandbox", "live"):
            raise MimiLifeError(f"invalid_execution_mode:{clean_mode}", code="INVALID_EXECUTION_MODE")
        if clean_mode == "sandbox" and not self._sandbox_enabled:
            raise MimiLifeError("sandbox_checkout_disabled", code="SANDBOX_ONLY_MODE")
        if payment_provider not in PAYMENT_PROVIDERS:
            raise PaymentSandboxError(f"unsupported_payment_provider:{payment_provider}", code="UNSUPPORTED_PROVIDER")

        effective_cart_id = cart_id
        if offer_id:
            if cart_id == "default":
                effective_cart_id = f"instant-{uuid.uuid4().hex[:8]}"
            self.add_to_cart(
                principal=principal,
                profile=profile,
                offer_id=offer_id,
                quantity=quantity,
                cart_id=effective_cart_id,
            )

        cart = self._compute_cart(principal, profile, effective_cart_id)
        if not cart.items:
            raise MimiLifeError("cart_is_empty", code="EMPTY_CART")
        if claimed_total_minor is not None and int(claimed_total_minor) != cart.total_minor:
            raise ServerAuthoritativeAmountMismatch(
                f"claimed_total={claimed_total_minor} != server_total={cart.total_minor}"
            )

        address = (
            self.get_address(principal=principal, profile=profile, address_id=address_id)
            if address_id
            else None
        )
        if address_id and address is None:
            raise MimiLifeError(f"address_not_found:{address_id}", code="ADDRESS_NOT_FOUND")

        primary = cart.items[0]
        vertical = primary["vertical"]
        adapter_id = primary["adapter_id"]
        adapter_status = self.get_adapter_status(adapter_id)
        tracking_kind = _tracking_kind_for_vertical(vertical)
        currency = cart.currency or "USD"

        eta_vals = [
            int(o["eta_minutes"])
            for it in cart.items
            if (o := self.get_offer(it["offer_id"])) is not None and o.get("eta_minutes") is not None
        ]
        eta_minutes = max(eta_vals) if eta_vals else None

        dest_label = (
            f"{address['line1']}, {address['city']}"
            if address
            else (primary["specs"].get("dropoff") if vertical == "ride" else primary["merchant_name"])
        )
        orig_label = primary["specs"].get("pickup") if vertical == "ride" else None
        map_handoff = self.build_map_handoff(
            destination=dest_label,
            origin=orig_label,
            lat=address["lat"] if address else None,
            lng=address["lng"] if address else None,
            label=primary["merchant_name"],
            region=address["country_code"] if address else primary["region"],
        )

        order_id = f"life-{uuid.uuid4().hex[:12]}"
        now_iso = self._clock().isoformat()
        platform_gate_status = adapter_status["auth_state"]
        fallback_channel = adapter_status["fallback"]

        # This leaf has no official transaction executor. Live orders cannot enter PAY03 sandbox.
        if clean_mode == "live":
            refund = RefundStatus(
                refund_id=f"ref-{uuid.uuid4().hex[:10]}",
                order_id=order_id,
                status="NOT_APPLICABLE",
                refund_amount_minor=0,
                currency=currency,
                payment_refund_ref=None,
                updated_at=now_iso,
            )
            pay03_handoff = {
                "handoff_protocol": "PAY03",
                "ready": False,
                "blocked_reason": platform_gate_status,
                "fallback": fallback_channel,
                "provider": payment_provider,
                "amount_minor": cart.total_minor,
                "currency": currency,
                "sandbox_mode": False,
                "user_takeover_required": True,
                "model_self_approval_blocked": True,
            }
            self._persist_new_order(
                order_id=order_id,
                principal=principal,
                profile=profile,
                vertical=vertical,
                adapter_id=adapter_id,
                execution_mode="live",
                order_status=platform_gate_status,
                fulfillment_status=platform_gate_status,
                tracking_kind=tracking_kind,
                currency=currency,
                cart=cart,
                address=address,
                payment_order_id=None,
                payment_provider=payment_provider,
                payment_status="GATED",
                platform_gate_status=platform_gate_status,
                fallback_channel=fallback_channel,
                live_executed=False,
                eta_minutes=eta_minutes,
                map_handoff=map_handoff,
                pay03_handoff=pay03_handoff,
                refund=refund,
                initial_note=f"Live execution gated: {platform_gate_status}",
                now_iso=now_iso,
            )
            return self.get_order(order_id=order_id, principal=principal, profile=profile)  # type: ignore[return-value]

        # Sandbox mode: dispatch to PaymentSandboxService & generate PAY03 takeover challenge.
        sandbox_items = self._build_sandbox_line_items(cart.items, cart.total_minor)
        sbx_order = self._payment_sandbox.create_order(
            principal,
            merchant_id=primary["merchant_id"],
            merchant_name=primary["merchant_name"],
            items=sandbox_items,
            currency=currency,
            provider=payment_provider,
            claimed_total_minor=cart.total_minor,
            sandbox_mode=True,
        )
        challenge, takeover_gate = self._payment_sandbox.request_user_takeover(
            sbx_order.order_id,
            principal=principal,
        )
        pay03_handoff = {
            "handoff_protocol": "PAY03",
            "ready": True,
            "payment_sandbox_order_id": sbx_order.order_id,
            "provider": payment_provider,
            "amount_minor": cart.total_minor,
            "currency": currency,
            "sandbox_mode": True,
            "user_takeover_required": True,
            "model_self_approval_blocked": True,
            "takeover_nonce": challenge.takeover_nonce,
            "takeover_gate": takeover_gate,
            "payment_status": "TAKEOVER_PENDING",
            "supported_providers": list(PAYMENT_PROVIDERS),
            "supported_card_brands": list(SANDBOX_CARD_BRANDS),
        }
        refund = RefundStatus(
            refund_id=f"ref-{uuid.uuid4().hex[:10]}",
            order_id=order_id,
            status="NOT_APPLICABLE",
            refund_amount_minor=0,
            currency=currency,
            payment_refund_ref=None,
            updated_at=now_iso,
        )
        self._persist_new_order(
            order_id=order_id,
            principal=principal,
            profile=profile,
            vertical=vertical,
            adapter_id=adapter_id,
            execution_mode=clean_mode,
            order_status="TAKEOVER_PENDING",
            fulfillment_status="PAYMENT_PENDING",
            tracking_kind=tracking_kind,
            currency=currency,
            cart=cart,
            address=address,
            payment_order_id=sbx_order.order_id,
            payment_provider=payment_provider,
            payment_status="TAKEOVER_PENDING",
            platform_gate_status=platform_gate_status,
            fallback_channel=fallback_channel,
            live_executed=False,
            eta_minutes=eta_minutes,
            map_handoff=map_handoff,
            pay03_handoff=pay03_handoff,
            refund=refund,
            initial_note="Order created; awaiting MGRS user payment takeover",
            now_iso=now_iso,
        )
        if clear_cart_after:
            self.clear_cart(principal=principal, profile=profile, cart_id=effective_cart_id)
        return self.get_order(order_id=order_id, principal=principal, profile=profile)  # type: ignore[return-value]

    def _persist_new_order(
        self,
        *,
        order_id: str,
        principal: str,
        profile: str,
        vertical: str,
        adapter_id: str,
        execution_mode: str,
        order_status: str,
        fulfillment_status: str,
        tracking_kind: str,
        currency: str,
        cart: Cart,
        address: dict[str, Any] | None,
        payment_order_id: str | None,
        payment_provider: str | None,
        payment_status: str,
        platform_gate_status: str,
        fallback_channel: str | None,
        live_executed: bool,
        eta_minutes: int | None,
        map_handoff: dict[str, Any],
        pay03_handoff: dict[str, Any],
        refund: RefundStatus,
        initial_note: str,
        now_iso: str,
    ) -> None:
        sql = """
        INSERT INTO life_orders (
            order_id, principal, profile, vertical, adapter_id, execution_mode,
            order_status, fulfillment_status, tracking_kind, currency,
            subtotal_minor, discount_minor, coupon_discount_minor, fees_minor, total_minor,
            items_json, address_json, payment_order_id, payment_provider, payment_status,
            platform_gate_status, fallback_channel, live_executed, eta_minutes,
            map_handoff_json, pay03_handoff_json, cancellation_json, refund_status_json,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
        """
        params = (
            order_id,
            principal,
            profile,
            vertical,
            adapter_id,
            execution_mode,
            order_status,
            fulfillment_status,
            tracking_kind,
            currency,
            cart.subtotal_minor,
            cart.discount_minor,
            cart.coupon_discount_minor,
            cart.fees_minor,
            cart.total_minor,
            json.dumps(cart.items, ensure_ascii=False),
            json.dumps(address, ensure_ascii=False) if address else None,
            payment_order_id,
            payment_provider,
            payment_status,
            platform_gate_status,
            fallback_channel,
            1 if live_executed else 0,
            eta_minutes,
            json.dumps(map_handoff, ensure_ascii=False),
            json.dumps(pay03_handoff, ensure_ascii=False),
            json.dumps(refund.to_dict(), ensure_ascii=False),
            now_iso,
            now_iso,
        )
        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(sql, params)
                self._insert_tracking_event(
                    conn,
                    order_id=order_id,
                    vertical=vertical,
                    tracking_kind=tracking_kind,
                    from_state="CREATED",
                    to_state=fulfillment_status,
                    note=initial_note,
                    location_label=map_handoff.get("destination"),
                    lat=map_handoff.get("lat"),
                    lng=map_handoff.get("lng"),
                    eta_minutes=eta_minutes,
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)

    def submit_order(
        self,
        *,
        order_id: str,
        principal: str,
        profile: str,
        takeover_nonce: str,
        idempotency_key: str,
        card_brand: str | None = None,
        card_number: str | None = None,
        expiry: str | None = None,
        cvv: str | None = None,
        cardholder: str | None = None,
        actor: str = "user",
        user_authenticated: bool = True,
        model_approved: bool = False,
        payment_adapter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Authorize MGRS user takeover and execute payment via PaymentSandboxService."""
        self._enforce_user_actor(
            actor=actor,
            user_authenticated=user_authenticated,
            model_approved=model_approved,
        )
        order = self._require_order_row(order_id=order_id, principal=principal, profile=profile)

        if order["execution_mode"] != "sandbox":
            return self.get_order(order_id=order_id, principal=principal, profile=profile)  # type: ignore[return-value]
        if not self._sandbox_enabled:
            raise MimiLifeError("sandbox_checkout_disabled", code="SANDBOX_ONLY_MODE")

        payment_order_id = order["payment_order_id"]
        if not payment_order_id:
            raise MimiLifeError("missing_payment_sandbox_order", code="PAYMENT_HANDOFF_MISSING")

        if card_number and expiry and cvv and cardholder:
            pay_res = self._payment_sandbox.submit_sandbox_takeover(
                payment_order_id,
                principal=principal,
                takeover_nonce=takeover_nonce,
                card_brand=str(card_brand or "visa"),
                card_number=card_number,
                expiry=expiry,
                cvv=cvv,
                cardholder=cardholder,
                idempotency_key=idempotency_key,
                actor="user",
                user_authenticated=True,
                adapter=payment_adapter,
            )
            # Immediately discard local card strings
            card_number = ""
            expiry = ""
            cvv = ""
            cardholder = ""
        else:
            approval = self._payment_sandbox.confirm_user_takeover(
                payment_order_id,
                principal=principal,
                takeover_nonce=takeover_nonce,
                actor="user",
                user_authenticated=True,
            )
            pay_res = self._payment_sandbox.execute_payment(
                payment_order_id,
                principal=principal,
                approval=approval,
                idempotency_key=idempotency_key,
                actor="user",
                adapter=payment_adapter,
            )

        pay_status = str(pay_res.get("status", "UNKNOWN")).upper()
        now_iso = self._clock().isoformat()
        pay03 = json.loads(order["pay03_handoff_json"])
        pay03["payment_status"] = pay_status
        pay03["receipt_id"] = pay_res.get("receipt_id")
        pay03["effect_id"] = pay_res.get("effect_id")
        pay03["provider_tx_id"] = pay_res.get("provider_tx_id")
        pay03["deduplicated"] = bool(pay_res.get("deduplicated", False))
        if pay_res.get("card_brand"):
            pay03["card_brand"] = pay_res["card_brand"]
        if pay_res.get("payment_method_last4"):
            pay03["payment_method_last4"] = pay_res["payment_method_last4"]

        new_order_status = order["order_status"]
        new_fulfillment = order["fulfillment_status"]
        if pay_status == "SUCCEEDED":
            new_order_status = "CONFIRMED"
            if order["fulfillment_status"] == "PAYMENT_PENDING":
                new_fulfillment = "CONFIRMED"
        elif pay_status in ("FAILED", "UNKNOWN"):
            new_order_status = f"PAYMENT_{pay_status}"

        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(
                    """
                    UPDATE life_orders
                    SET order_status = ?, fulfillment_status = ?, payment_status = ?,
                        pay03_handoff_json = ?, updated_at = ?
                    WHERE order_id = ? AND principal = ? AND profile = ?
                    """,
                    (
                        new_order_status,
                        new_fulfillment,
                        pay_status,
                        json.dumps(pay03, ensure_ascii=False),
                        now_iso,
                        order_id,
                        principal,
                        profile,
                    ),
                )
                if new_fulfillment == "CONFIRMED" and order["fulfillment_status"] != "CONFIRMED":
                    map_handoff = json.loads(order["map_handoff_json"])
                    self._insert_tracking_event(
                        conn,
                        order_id=order_id,
                        vertical=order["vertical"],
                        tracking_kind=order["tracking_kind"],
                        from_state=order["fulfillment_status"],
                        to_state="CONFIRMED",
                        note="Payment confirmed via PAY03 MGRS user takeover",
                        location_label=map_handoff.get("destination"),
                        lat=map_handoff.get("lat"),
                        lng=map_handoff.get("lng"),
                        eta_minutes=order["eta_minutes"],
                    )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)

        result = self.get_order(order_id=order_id, principal=principal, profile=profile)
        assert result is not None
        result["payment_result"] = pay_res
        return result

    def _require_order_row(self, *, order_id: str, principal: str, profile: str) -> sqlite3.Row:
        clean_id = str(order_id or "").strip()
        if not clean_id:
            raise MimiLifeError("order_id_required", code="INVALID_ORDER_ID")
        sql = "SELECT * FROM life_orders WHERE order_id = ? LIMIT 1"
        with self._lock:
            if self.state_db_path == ":memory:":
                row = self._connect().execute(sql, (clean_id,)).fetchone()
            else:
                with closing(self._connect()) as conn:
                    row = conn.execute(sql, (clean_id,)).fetchone()
        if row is None:
            raise MimiLifeError(f"order_not_found:{clean_id}", code="ORDER_NOT_FOUND")
        if row["principal"] != principal or row["profile"] != profile:
            raise CrossUserLifeIsolationError("cross_user_order_access_denied")
        return row

    def _order_row_to_dict(
        self,
        row: sqlite3.Row,
        events: list[sqlite3.Row],
    ) -> dict[str, Any]:
        sandbox = row["execution_mode"] == "sandbox"
        tracking_events = [
            {
                "event_id": ev["event_id"],
                "order_id": ev["order_id"],
                "vertical": ev["vertical"],
                "tracking_kind": ev["tracking_kind"],
                "from_state": ev["from_state"],
                "to_state": ev["to_state"],
                "note": ev["note"],
                "location_label": ev["location_label"],
                "lat": ev["lat"],
                "lng": ev["lng"],
                "eta_minutes": ev["eta_minutes"],
                "map_handoff": json.loads(ev["map_handoff_json"]),
                "occurred_at": ev["occurred_at"],
            }
            for ev in events if sandbox
        ]
        status = row["order_status"]
        payment_status = row["payment_status"]
        pay03 = json.loads(row["pay03_handoff_json"])
        refund = json.loads(row["refund_status_json"])
        if not sandbox:
            status = self._live_order_gate(row)
            payment_status = "UNVERIFIED" if row["payment_order_id"] else "GATED"
            # Previous builds could store sandbox transaction data on a live row.
            # Only show the local gate and never project those simulated effects.
            pay03 = {
                "handoff_protocol": "PAY03",
                "ready": False,
                "blocked_reason": status,
                "fallback": None,
                "amount_minor": int(row["total_minor"]),
                "currency": row["currency"],
                "sandbox_mode": False,
                "user_takeover_required": True,
                "model_self_approval_blocked": True,
            }
            refund = {"status": "UNVERIFIED" if row["payment_order_id"] else "NOT_APPLICABLE"}
        elif "fallback" in pay03:
            pay03["fallback"] = None
        return {
            "order_id": row["order_id"],
            "principal": row["principal"],
            "profile": row["profile"],
            "vertical": row["vertical"],
            "adapter_id": row["adapter_id"],
            "execution_mode": row["execution_mode"],
            "status": status,
            "order_status": status,
            "fulfillment_status": row["fulfillment_status"] if sandbox else "UNKNOWN",
            "readback_status": "SANDBOX" if sandbox else "UNVERIFIED",
            "automation_fallback_allowed": False,
            "tracking_kind": row["tracking_kind"],
            "currency": row["currency"],
            "subtotal_minor": int(row["subtotal_minor"]),
            "discount_minor": int(row["discount_minor"]),
            "coupon_discount_minor": int(row["coupon_discount_minor"]),
            "fees_minor": int(row["fees_minor"]),
            "total_minor": int(row["total_minor"]),
            "items": json.loads(row["items_json"]),
            "address": json.loads(row["address_json"]) if row["address_json"] else None,
            "payment_order_id": row["payment_order_id"] if sandbox else None,
            "payment_provider": row["payment_provider"],
            "payment_status": payment_status,
            "platform_gate_status": row["platform_gate_status"] if sandbox else status,
            "fallback": None,
            "live_executed": False,
            "eta_minutes": row["eta_minutes"] if sandbox else None,
            "map_handoff": json.loads(row["map_handoff_json"]) if sandbox else None,
            "pay03_handoff": pay03,
            "takeover_nonce": pay03.get("takeover_nonce"),
            "cancellation": json.loads(row["cancellation_json"]) if sandbox and row["cancellation_json"] else None,
            "refund_status": refund,
            "tracking_events": tracking_events,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_order(self, *, order_id: str, principal: str, profile: str) -> dict[str, Any] | None:
        clean_id = str(order_id or "").strip()
        if not clean_id:
            return None
        with self._lock:
            def _load(conn: sqlite3.Connection):
                row = conn.execute("SELECT * FROM life_orders WHERE order_id = ? LIMIT 1", (clean_id,)).fetchone()
                if row is None:
                    return None, []
                if row["principal"] != principal or row["profile"] != profile:
                    raise CrossUserLifeIsolationError("cross_user_order_access_denied")
                evs = conn.execute(
                    "SELECT * FROM order_tracking_events WHERE order_id = ? ORDER BY rowid ASC",
                    (clean_id,),
                ).fetchall()
                return row, evs

            if self.state_db_path == ":memory:":
                row, evs = _load(self._connect())
            else:
                with closing(self._connect()) as conn:
                    row, evs = _load(conn)
        if row is None:
            return None
        return self._order_row_to_dict(row, evs)

    def list_orders(self, *, principal: str, profile: str) -> list[dict[str, Any]]:
        with self._lock:
            def _load(conn: sqlite3.Connection):
                rows = conn.execute(
                    "SELECT * FROM life_orders WHERE principal = ? AND profile = ? ORDER BY created_at DESC",
                    (principal, profile),
                ).fetchall()
                out = []
                for r in rows:
                    evs = conn.execute(
                        "SELECT * FROM order_tracking_events WHERE order_id = ? ORDER BY rowid ASC",
                        (r["order_id"],),
                    ).fetchall()
                    out.append(self._order_row_to_dict(r, evs))
                return out

            if self.state_db_path == ":memory:":
                return _load(self._connect())
            with closing(self._connect()) as conn:
                return _load(conn)

    # ------------------------------------------------------------------
    # Unified Live Fulfillment Tracking (delivery_tracking / ride_tracking)
    # ------------------------------------------------------------------

    def _live_order_gate(self, row: sqlite3.Row) -> str:
        recorded = row["platform_gate_status"]
        if recorded in (WAIT_COMMERCIAL_AUTH, WAIT_PLATFORM_AUTH, DEFERRED_OFFICIAL_API_PENDING):
            return recorded
        if row["adapter_id"] in ADAPTER_REGISTRY:
            return self.get_adapter_status(row["adapter_id"])["auth_state"]
        return DEFERRED_OFFICIAL_API_PENDING

    def get_after_sales(self, *, order_id: str, principal: str, profile: str) -> dict[str, Any]:
        order = self.get_order(order_id=order_id, principal=principal, profile=profile)
        if order is None:
            raise MimiLifeError("order_not_found", code="ORDER_NOT_FOUND")
        return {
            "order_id": order["order_id"],
            "adapter_id": order["adapter_id"],
            "status": order["readback_status"],
            "platform_gate_status": order["platform_gate_status"],
            "cancellation": order["cancellation"],
            "refund_status": order["refund_status"],
            "official_support_url": SHOPIFY_ORDER_HELP_URL
            if order["execution_mode"] == "live" and order["adapter_id"] in ("shopify_shop", "shopify_shop_cli")
            else None,
            "fallback": None,
            "automation_fallback_allowed": False,
        }

    def get_tracking(self, *, order_id: str, principal: str, profile: str) -> dict[str, Any]:
        order = self.get_order(order_id=order_id, principal=principal, profile=profile)
        if order is None:
            raise MimiLifeError(f"order_not_found:{order_id}", code="ORDER_NOT_FOUND")
        return {
            "order_id": order["order_id"],
            "vertical": order["vertical"],
            "tracking_kind": order["tracking_kind"],
            "order_status": order["order_status"],
            "fulfillment_status": order["fulfillment_status"],
            "readback_status": order["readback_status"],
            "fallback": None,
            "eta_minutes": order["eta_minutes"],
            "map_handoff": order["map_handoff"],
            "events": order["tracking_events"],
            "cancellation": order["cancellation"],
            "refund_status": order["refund_status"],
        }

    def update_tracking(
        self,
        *,
        order_id: str,
        principal: str,
        profile: str,
        next_state: str | None = None,
        advance: bool = False,
        note: str | None = None,
        location_label: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        eta_minutes: int | None = None,
    ) -> dict[str, Any]:
        """Advance or transition unified fulfillment tracking state."""
        order = self._require_order_row(order_id=order_id, principal=principal, profile=profile)
        if order["execution_mode"] != "sandbox" or not self._sandbox_enabled:
            raise MimiLifeError("sandbox_tracking_disabled", code="SANDBOX_TRACKING_DISABLED")
        vertical = order["vertical"]
        current = order["fulfillment_status"]

        if order["payment_status"] != "SUCCEEDED":
            raise MimiLifeError(
                f"cannot_track_before_payment_succeeded:{order['payment_status']}",
                code="PAYMENT_REQUIRED_FOR_FULFILLMENT",
            )
        if current in TERMINAL_FULFILLMENT_STATES:
            raise MimiLifeError(
                f"fulfillment_already_terminal:{current}",
                code="FULFILLMENT_TERMINAL",
            )

        if advance and not next_state:
            target = DEFAULT_NEXT_STATE.get(vertical, {}).get(current)
            if not target:
                raise MimiLifeError(
                    f"no_next_tracking_state_from:{current}",
                    code="INVALID_TRACKING_TRANSITION",
                )
        else:
            target = str(next_state or "").strip().upper()
            if not target:
                raise MimiLifeError("next_state_required", code="INVALID_TRACKING_TRANSITION")

        allowed = FULFILLMENT_TRANSITIONS.get(vertical, {}).get(current, ())
        if target not in allowed or target == "CANCELLED":
            raise MimiLifeError(
                f"invalid_tracking_transition:{vertical}:{current}->{target}",
                code="INVALID_TRACKING_TRANSITION",
            )

        new_eta = int(eta_minutes) if eta_minutes is not None else order["eta_minutes"]
        if target in COMPLETED_FULFILLMENT_STATES:
            new_eta = 0

        existing_map = json.loads(order["map_handoff_json"])
        updated_map = (
            self.build_map_handoff(
                destination=location_label or existing_map.get("destination"),
                origin=existing_map.get("origin"),
                lat=lat if _is_finite_coord(lat, lng) else existing_map.get("lat"),
                lng=lng if _is_finite_coord(lat, lng) else existing_map.get("lng"),
                label=location_label or existing_map.get("destination"),
            )
            if (location_label or _is_finite_coord(lat, lng))
            else existing_map
        )
        now_iso = self._clock().isoformat()
        new_order_status = target

        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(
                    """
                    UPDATE life_orders
                    SET order_status = ?, fulfillment_status = ?, eta_minutes = ?,
                        map_handoff_json = ?, updated_at = ?
                    WHERE order_id = ? AND principal = ? AND profile = ?
                    """,
                    (
                        new_order_status,
                        target,
                        new_eta,
                        json.dumps(updated_map, ensure_ascii=False),
                        now_iso,
                        order_id,
                        principal,
                        profile,
                    ),
                )
                self._insert_tracking_event(
                    conn,
                    order_id=order_id,
                    vertical=vertical,
                    tracking_kind=order["tracking_kind"],
                    from_state=current,
                    to_state=target,
                    note=str(note or f"Transitioned {current} -> {target}"),
                    location_label=location_label or updated_map.get("destination"),
                    lat=lat if _is_finite_coord(lat, lng) else updated_map.get("lat"),
                    lng=lng if _is_finite_coord(lat, lng) else updated_map.get("lng"),
                    eta_minutes=new_eta,
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)

        return self.get_tracking(order_id=order_id, principal=principal, profile=profile)

    # ------------------------------------------------------------------
    # Cancellation & RefundStatus
    # ------------------------------------------------------------------

    def cancel_order(
        self,
        *,
        order_id: str,
        principal: str,
        profile: str,
        reason: str = "user_requested",
        cancellation_fee_minor: int = 0,
        actor: str = "user",
        user_authenticated: bool = True,
        model_approved: bool = False,
    ) -> dict[str, Any]:
        """Cancel an order with MGRS user enforcement and synchronized RefundStatus."""
        self._enforce_user_actor(
            actor=actor,
            user_authenticated=user_authenticated,
            model_approved=model_approved,
        )
        order = self._require_order_row(order_id=order_id, principal=principal, profile=profile)
        if order["execution_mode"] != "sandbox":
            gate = self._live_order_gate(order)
            raise MimiLifeError(gate, code=gate)
        if not self._sandbox_enabled:
            raise MimiLifeError("sandbox_cancellation_disabled", code="SANDBOX_ONLY_MODE")
        current_fulfillment = order["fulfillment_status"]

        if current_fulfillment == "CANCELLED":
            existing = self.get_order(order_id=order_id, principal=principal, profile=profile)
            assert existing is not None
            return {
                **existing,
                "idempotent_replay": True,
            }
        if current_fulfillment in COMPLETED_FULFILLMENT_STATES:
            raise MimiLifeError(
                f"cannot_cancel_completed_order:{current_fulfillment}",
                code="CANNOT_CANCEL_COMPLETED_ORDER",
            )
        if current_fulfillment in NON_CANCELLABLE_IN_FLIGHT_STATES:
            raise MimiLifeError(
                f"cannot_cancel_in_flight_order:{current_fulfillment}",
                code="CANNOT_CANCEL_IN_FLIGHT_ORDER",
            )

        fee = max(0, int(cancellation_fee_minor))
        total_minor = int(order["total_minor"])
        if fee > total_minor:
            raise MimiLifeError("cancellation_fee_exceeds_order_total", code="INVALID_CANCELLATION_FEE")

        now_iso = self._clock().isoformat()
        cancellation = Cancellation(
            cancellation_id=f"cxl-{uuid.uuid4().hex[:12]}",
            order_id=order_id,
            reason=str(reason or "user_requested").strip(),
            cancelled_by="user",
            cancellation_fee_minor=fee,
            previous_fulfillment_status=current_fulfillment,
            cancelled_at=now_iso,
        )

        prev_refund = json.loads(order["refund_status_json"])
        refund_id = prev_refund.get("refund_id") or f"ref-{uuid.uuid4().hex[:10]}"
        pay_status = order["payment_status"]
        payment_order_id = order["payment_order_id"]

        if pay_status == "SUCCEEDED" and payment_order_id:
            refund_amt = total_minor - fee
            if refund_amt > 0:
                sbx_order = self._payment_sandbox._require_order(payment_order_id, principal=principal)
                refund_res = self._payment_sandbox.refund_payment(
                    payment_order_id,
                    principal=principal,
                    approval=sbx_order.active_approval,
                    idempotency_key=f"refund-{order_id}",
                    amount_minor=refund_amt,
                    actor="user",
                )
                refund = RefundStatus(
                    refund_id=refund_id,
                    order_id=order_id,
                    status="REFUNDED",
                    refund_amount_minor=int(refund_res["refunded_minor"]),
                    currency=order["currency"],
                    payment_refund_ref=refund_res["order_ref"],
                    updated_at=now_iso,
                )
                new_pay_status = "REFUNDED" if refund_amt == total_minor else "PARTIALLY_REFUNDED"
            else:
                refund = RefundStatus(
                    refund_id=refund_id,
                    order_id=order_id,
                    status="NO_REFUND_DUE",
                    refund_amount_minor=0,
                    currency=order["currency"],
                    payment_refund_ref=None,
                    updated_at=now_iso,
                )
                new_pay_status = pay_status
        else:
            refund = RefundStatus(
                refund_id=refund_id,
                order_id=order_id,
                status="NOT_APPLICABLE",
                refund_amount_minor=0,
                currency=order["currency"],
                payment_refund_ref=None,
                updated_at=now_iso,
            )
            new_pay_status = "CANCELLED" if pay_status == "TAKEOVER_PENDING" else pay_status

        pay03 = json.loads(order["pay03_handoff_json"])
        pay03["payment_status"] = new_pay_status
        pay03["refund_status"] = refund.to_dict()

        with self._lock:
            def _write(conn: sqlite3.Connection) -> None:
                conn.execute(
                    """
                    UPDATE life_orders
                    SET order_status = 'CANCELLED',
                        fulfillment_status = 'CANCELLED',
                        payment_status = ?,
                        pay03_handoff_json = ?,
                        cancellation_json = ?,
                        refund_status_json = ?,
                        eta_minutes = 0,
                        updated_at = ?
                    WHERE order_id = ? AND principal = ? AND profile = ?
                    """,
                    (
                        new_pay_status,
                        json.dumps(pay03, ensure_ascii=False),
                        json.dumps(cancellation.to_dict(), ensure_ascii=False),
                        json.dumps(refund.to_dict(), ensure_ascii=False),
                        now_iso,
                        order_id,
                        principal,
                        profile,
                    ),
                )
                map_handoff = json.loads(order["map_handoff_json"])
                self._insert_tracking_event(
                    conn,
                    order_id=order_id,
                    vertical=order["vertical"],
                    tracking_kind=order["tracking_kind"],
                    from_state=current_fulfillment,
                    to_state="CANCELLED",
                    note=f"Order cancelled by user: {cancellation.reason}",
                    location_label=map_handoff.get("destination"),
                    lat=map_handoff.get("lat"),
                    lng=map_handoff.get("lng"),
                    eta_minutes=0,
                )

            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _write(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _write(conn)

        result = self.get_order(order_id=order_id, principal=principal, profile=profile)
        assert result is not None
        result["idempotent_replay"] = False
        return result


__all__ = [
    "ADAPTER_REGISTRY",
    "ADAPTER_VERTICALS",
    "AdapterSpec",
    "Cancellation",
    "Cart",
    "CrossUserLifeIsolationError",
    "FORBIDDEN_COMMISSION_SORT_MODES",
    "FULFILLMENT_TRANSITIONS",
    "LIFE_VERTICALS",
    "MimiLifeError",
    "MimiLifeService",
    "OrganicSortIntegrityError",
    "PINNED_ADAPTERS",
    "RefundStatus",
    "APPLE_MAP_ADAPTER_ID",
    "SORT_MODES",
]
