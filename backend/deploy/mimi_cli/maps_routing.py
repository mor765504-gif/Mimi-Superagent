"""Destination-aware map, transit, and weather routing."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from typing import TYPE_CHECKING, Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import uuid

if TYPE_CHECKING:
    from .apple_services import AppleEcosystemService

SUPPORTED_QUERY_TYPES = frozenset({"search_poi", "route_plan", "geocode", "weather_now"})
APPLE_MAPS = "apple_maps"
REGIONAL_MAP_PROVIDERS = {"cn_mainland": "tencent_maps", "overseas": "google_maps"}
NATIVE_MAP_PLATFORMS = frozenset({"ios", "macos"})
CLIENT_PLATFORMS = NATIVE_MAP_PLATFORMS | {"web", "android"}
MAP_PROVIDER_PREFERENCES = frozenset({"auto", "tencent_maps", "google_maps", APPLE_MAPS, "amap"})
TRAVEL_MODES = frozenset({"transit", "subway", "driving", "walking", "bicycling"})
TRANSIT_MODES = frozenset({"transit", "subway"})
WAIT_WEATHER_CREDENTIALS = "WAIT_WEATHER_CREDENTIALS"
_UPSTREAM_EXCEPTIONS = (OSError, ValueError, RuntimeError, AttributeError, TypeError)


class _WeatherCredentialsRejected(RuntimeError):
    pass


# Overseas / HK / MO / TW keywords take precedence over generic CN text/coord heuristics.
_HK_MO_TW_ZH = (
    "香港", "九龙", "新界", "中环", "尖沙咀", "铜锣湾", "旺角", "赤鱲角",
    "澳门", "氹仔", "路环", "澳門",
    "台湾", "臺灣", "台北", "臺北", "新北", "桃园", "桃園", "台中", "臺中",
    "台南", "臺南", "高雄", "基隆", "新竹", "花莲", "花蓮", "台东", "臺東",
    "澎湖", "金门", "马祖",
)
_HK_MO_TW_EN = (
    "hong kong", "hongkong", "kowloon", "tsim sha tsui",
    "macau", "macao", "taipa", "coloane",
    "taiwan", "taipei", "new taipei", "kaohsiung", "taichung",
    "tainan", "taoyuan", "hsinchu", "keelung",
)

_OVERSEAS_ZH = (
    "日本", "东京", "大阪", "京都", "横滨", "名古屋", "札幌", "福冈", "冲绳", "成田", "羽田", "新宿", "涩谷",
    "韩国", "首尔", "釜山", "济州", "仁川",
    "新加坡", "樟宜",
    "马来西亚", "吉隆坡", "槟城",
    "泰国", "曼谷", "普吉", "清迈",
    "越南", "河内", "胡志明",
    "印尼", "印度尼西亚", "雅加达", "巴厘岛",
    "菲律宾", "马尼拉",
    "印度", "新德里", "孟买", "班加罗尔",
    "英国", "伦敦", "曼彻斯特", "爱丁堡", "希思罗", "盖特威克",
    "法国", "巴黎", "里昂", "马赛",
    "德国", "柏林", "慕尼黑", "法兰克福", "汉堡",
    "意大利", "罗马", "米兰", "威尼斯", "佛罗伦萨",
    "西班牙", "马德里", "巴塞罗那",
    "葡萄牙", "里斯本",
    "荷兰", "阿姆斯特丹",
    "瑞士", "苏黎世", "日内瓦",
    "奥地利", "维也纳",
    "捷克", "布拉格",
    "瑞典", "斯德哥尔摩", "挪威", "奥斯陆", "丹麦", "哥本哈根", "芬兰", "赫尔辛基",
    "俄罗斯", "莫斯科", "圣彼得堡",
    "美国", "纽约", "曼哈顿", "洛杉矶", "旧金山", "圣迭戈", "西雅图", "芝加哥", "波士顿", "华盛顿", "休斯顿", "迈阿密", "拉斯维加斯",
    "加拿大", "多伦多", "温哥华", "蒙特利尔",
    "墨西哥", "巴西", "阿根廷",
    "澳大利亚", "澳洲", "悉尼", "墨尔本", "布里斯班", "珀斯",
    "新西兰", "奥克兰",
    "阿联酋", "迪拜", "阿布扎比", "沙特", "土耳其", "伊斯坦布尔", "埃及", "开罗", "南非",
    "海外", "国外", "欧洲", "北美", "南美", "东南亚",
)
_OVERSEAS_EN = (
    "japan", "tokyo", "osaka", "kyoto", "yokohama", "nagoya", "sapporo", "fukuoka", "okinawa", "narita", "haneda", "shinjuku", "shibuya",
    "korea", "south korea", "seoul", "busan", "incheon", "jeju",
    "singapore", "changi",
    "malaysia", "kuala lumpur", "penang",
    "thailand", "bangkok", "phuket", "chiang mai",
    "vietnam", "hanoi", "ho chi minh",
    "indonesia", "jakarta", "bali",
    "philippines", "manila",
    "india", "delhi", "new delhi", "mumbai", "bangalore",
    "uk", "united kingdom", "england", "britain", "london", "heathrow", "gatwick", "manchester", "edinburgh",
    "france", "paris", "lyon", "marseille", "cdg",
    "germany", "berlin", "munich", "frankfurt", "hamburg",
    "italy", "rome", "milan", "venice", "florence",
    "spain", "madrid", "barcelona",
    "portugal", "lisbon",
    "netherlands", "amsterdam",
    "switzerland", "zurich", "geneva",
    "austria", "vienna",
    "prague",
    "sweden", "stockholm", "norway", "oslo", "denmark", "copenhagen", "finland", "helsinki",
    "russia", "moscow", "saint petersburg",
    "usa", "u.s.", "united states", "america", "new york", "nyc", "manhattan", "brooklyn",
    "los angeles", "san francisco", "san diego", "seattle", "chicago", "boston", "washington",
    "houston", "miami", "las vegas", "jfk", "lax", "sfo",
    "canada", "toronto", "vancouver", "montreal",
    "mexico", "brazil", "argentina",
    "australia", "sydney", "melbourne", "brisbane", "perth",
    "new zealand", "auckland",
    "dubai", "uae", "abu dhabi", "saudi", "turkey", "istanbul", "egypt", "cairo", "south africa",
    "overseas", "abroad", "international",
)

_CN_MAINLAND_ZH = (
    "中国大陆", "中国内地", "内地", "中国",
    "北京", "上海", "天津", "重庆",
    "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东",
    "河南", "湖北", "湖南", "广东", "海南",
    "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "内蒙古", "广西", "西藏", "宁夏", "新疆",
    "广州", "深圳", "珠海", "佛山", "东莞", "中山", "惠州", "汕头",
    "杭州", "宁波", "温州", "嘉兴", "绍兴", "金华", "台州",
    "南京", "苏州", "无锡", "常州", "徐州", "南通", "扬州",
    "合肥", "芜湖", "福州", "厦门", "泉州",
    "济南", "青岛", "烟台", "潍坊", "郑州", "洛阳",
    "武汉", "宜昌", "长沙", "株洲", "南昌",
    "成都", "绵阳", "昆明", "大理", "丽江", "贵阳", "南宁", "桂林",
    "西安", "咸阳", "兰州", "西宁", "银川", "乌鲁木齐", "拉萨", "呼和浩特", "包头",
    "沈阳", "大连", "长春", "哈尔滨", "石家庄", "唐山", "太原", "海口", "三亚",
    "国贸", "中关村", "望京", "三里屯", "天安门", "故宫", "首都机场", "大兴机场", "西二旗",
    "陆家嘴", "外滩", "虹桥", "浦东", "静安", "徐家汇", "南京路",
    "南山", "福田", "罗湖", "前海", "宝安", "天河", "珠江新城", "白云机场",
    "西湖", "萧山", "高新区",
)
_CN_MAINLAND_EN = (
    "china", "mainland china", "prc",
    "beijing", "peking", "shanghai", "tianjin", "chongqing",
    "hebei", "shanxi", "liaoning", "jilin", "heilongjiang",
    "jiangsu", "zhejiang", "anhui", "fujian", "jiangxi", "shandong",
    "henan", "hubei", "hunan", "guangdong", "hainan",
    "sichuan", "guizhou", "yunnan", "shaanxi", "gansu", "qinghai",
    "inner mongolia", "guangxi", "tibet", "ningxia", "xinjiang",
    "guangzhou", "canton", "shenzhen", "zhuhai", "foshan", "dongguan",
    "hangzhou", "ningbo", "wenzhou", "nanjing", "suzhou", "wuxi", "changzhou",
    "hefei", "fuzhou", "xiamen", "quanzhou", "jinan", "qingdao", "yantai",
    "zhengzhou", "wuhan", "changsha", "nanchang", "chengdu", "kunming",
    "guiyang", "nanning", "guilin", "xian", "xi'an", "lanzhou", "xining",
    "yinchuan", "urumqi", "lhasa", "hohhot", "shenyang", "dalian",
    "changchun", "harbin", "shijiazhuang", "taiyuan", "haikou", "sanya",
    "guomao", "zhongguancun", "lujiazui", "pudong", "hongqiao",
    "nanshan", "futian", "tianhe", "tiananmen", "forbidden city", "west lake",
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _compile_en_pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    ordered = sorted(terms, key=len, reverse=True)
    escaped = "|".join(re.escape(t) for t in ordered)
    return re.compile(rf"(?<![a-z0-9])(?:{escaped})(?![a-z0-9])", re.IGNORECASE)


_HK_MO_TW_EN_RE = _compile_en_pattern(_HK_MO_TW_EN)
_OVERSEAS_EN_RE = _compile_en_pattern(_OVERSEAS_EN)
_CN_MAINLAND_EN_RE = _compile_en_pattern(_CN_MAINLAND_EN)


def _contains_any_zh(text: str, terms: tuple[str, ...]) -> str | None:
    for term in terms:
        if term in text:
            return term
    return None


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


def _coordinate_pair(value: str | None) -> tuple[float, float] | None:
    parts = (value or "").split(",")
    if len(parts) != 2:
        return None
    try:
        first, second = map(float, parts)
    except ValueError:
        return None
    return (first, second)


def _option(name: str, value: str, allowed: frozenset[str]) -> str:
    clean = value.strip().lower() if isinstance(value, str) else ""
    if clean not in allowed:
        raise ValueError(f"unsupported_{name}")
    return clean


def _classify_coords(lat: float, lng: float) -> tuple[str, str, str]:
    # HK / MO / TW bounding boxes (kept distinct from Shenzhen Nanshan/Futian at ~22.53+ N)
    if (
        (22.14 <= lat <= 22.50 and 113.82 <= lng <= 114.45)
        or (22.10 <= lat <= 22.22 and 113.52 <= lng <= 113.60)
        or (21.85 <= lat <= 25.35 and 119.95 <= lng <= 122.05)
    ):
        return "overseas", "google_maps", "coords_hk_mo_tw"

    # South Korea & Japan exclusion boxes
    if (33.0 <= lat <= 38.7 and 124.5 <= lng <= 131.0) or (
        30.0 <= lat <= 45.8 and 128.5 <= lng <= 146.0
    ):
        return "overseas", "google_maps", "coords_overseas"

    # Rough China mainland bounding box
    if (18.0 <= lat <= 53.6 and 73.4 <= lng <= 124.5) or (
        38.8 <= lat <= 53.6 and 124.5 < lng <= 135.1
    ):
        return "cn_mainland", "tencent_maps", "coords_cn_mainland"

    return "overseas", "google_maps", "coords_overseas"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _default_http_client(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 10.0,
) -> tuple[int, bytes]:
    req = urllib.request.Request(
        url,
        data=body,
        headers=dict(headers or {}),
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def _scrub_secret(text: str, secret: str) -> str:
    cleaned = str(text or "")
    if secret:
        cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = re.sub(r"([?&]key=)[^&\s]+", r"\1[REDACTED]", cleaned, flags=re.IGNORECASE)
    return cleaned


def _parse_duration_seconds(raw: Any) -> int | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, str):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*s\s*$", raw)
        if m:
            return int(float(m.group(1)))
    return None


def _minutes_to_seconds(raw: Any) -> int | None:
    return int(raw * 60) if isinstance(raw, (int, float)) else _parse_duration_seconds(raw)


def _parse_number(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _current_weather(condition: Any, temperature: Any, as_of: str | None = None) -> dict[str, Any] | None:
    degrees = _parse_number(temperature)
    if not condition and degrees is None:
        return None
    return {"condition_code": condition, "temperature_c": degrees, "as_of": as_of}


def _google_current_weather(data: dict[str, Any]) -> dict[str, Any] | None:
    condition = data.get("weatherCondition") or {}
    return _current_weather(
        (condition.get("description") or {}).get("text") or condition.get("type"),
        (data.get("temperature") or {}).get("degrees"), data.get("currentTime"),
    )


def _google_waypoint(place: str) -> dict[str, Any]:
    coords = _coordinate_pair(place)
    if coords and _is_finite_coord(*coords):
        return {"location": {"latLng": {"latitude": coords[0], "longitude": coords[1]}}}
    return {"address": place}


def _build_deep_link(
    provider: str,
    query_type: str,
    destination: str,
    origin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    travel_mode: str = "driving",
) -> str:
    coordinates_only = not destination and _is_finite_coord(lat, lng)
    destination = destination or (f"{lat},{lng}" if _is_finite_coord(lat, lng) else "")
    dest_q = urllib.parse.quote(destination, safe="")
    is_route = query_type == "route_plan"
    if provider == APPLE_MAPS:
        if is_route:
            flags = {"driving": "d", "walking": "w", "bicycling": "c", "transit": "r", "subway": "r"}
            params = {"daddr": destination, "dirflg": flags[travel_mode]}
            if origin:
                params["saddr"] = origin
        else:
            params = {"q": destination}
        return f"https://maps.apple.com/?{urllib.parse.urlencode(params)}"
    if provider == "amap":
        return f"https://uri.amap.com/search?keyword={dest_q}"
    if provider == "tencent_maps":
        if is_route:
            # The public map's route share handler uses type=bus for public transit.
            params = {"type": "bus" if travel_mode in TRANSIT_MODES else "nav", "from": origin or "", "to": destination}
            for name, place in (("fromcoord", origin), ("tocoord", destination)):
                coords = _coordinate_pair(place) if place else None
                if coords and _is_finite_coord(*coords):
                    params[name] = f"{coords[1]},{coords[0]}"
            return f"https://map.qq.com/?{urllib.parse.urlencode(params, quote_via=urllib.parse.quote)}"
        if coordinates_only:
            return f"https://map.qq.com/?type=marker&pointx={lng}&pointy={lat}"
        return f"https://map.qq.com/?type=search&what={dest_q}"

    if is_route:
        if travel_mode in TRANSIT_MODES:
            params = {"dirflg": "r", "daddr": destination}
            if origin:
                params["saddr"] = origin
            return f"https://maps.google.com/?{urllib.parse.urlencode(params)}"
        params = {"api": "1", "destination": destination}
        if origin:
            params["origin"] = origin
        if travel_mode != "driving":
            params["travelmode"] = travel_mode
        return f"https://www.google.com/maps/dir/?{urllib.parse.urlencode(params)}"
    return f"https://www.google.com/maps/search/?api=1&query={dest_q}"


def _build_embed_url(
    provider: str,
    intent: str,
    destination: str,
    origin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    travel_mode: str = "driving",
) -> str:
    """Build a clean, key-free public embed/web-map URL for live card rendering."""
    clean_dest = str(destination or "").strip()
    clean_orig = str(origin or "").strip()
    if provider != "google_maps":
        return _build_deep_link(
            provider,
            intent,
            clean_dest,
            origin=clean_orig or None,
            lat=lat,
            lng=lng,
            travel_mode=travel_mode,
        )

    if intent == "route_plan" and clean_orig:
        params = {"saddr": clean_orig, "daddr": clean_dest, "output": "embed"}
        if travel_mode != "driving":
            params["dirflg"] = {"walking": "w", "bicycling": "b", "transit": "r", "subway": "r"}[travel_mode]
        return f"https://maps.google.com/maps?{urllib.parse.urlencode(params)}"
    if intent == "route_plan":
        return _build_deep_link(provider, intent, clean_dest, lat=lat, lng=lng, travel_mode=travel_mode)
    if _is_finite_coord(lat, lng) and not clean_dest:
        params = urllib.parse.urlencode(
            {"q": f"{float(lat)},{float(lng)}", "output": "embed"}
        )
        return f"https://maps.google.com/maps?{params}"
    params = urllib.parse.urlencode({"q": clean_dest, "output": "embed"})
    return f"https://maps.google.com/maps?{params}"


class MapsRoutingService:
    """Contract C1: Destination-aware maps router with WAL SQLite persistence and fail-closed auth."""

    def __init__(
        self,
        state_db_path: str | Path | None = None,
        tencent_key_provider: Callable[[], str | None] | None = None,
        google_key_provider: Callable[[], str | None] | None = None,
        http_client: Any = None,
        timeout: float = 10.0,
        *,
        credential_provider: Callable[[str], str | None] | None = None,
        apple_service: AppleEcosystemService | None = None,
    ) -> None:
        if state_db_path is None:
            base = os.environ.get("MIMI_V18_STATE_ROOT")
            root = Path(base) if base else Path(tempfile.gettempdir()) / "mimi-v18-maps"
            self.state_db_path: str | Path = root / "maps_state.sqlite3"
        elif str(state_db_path) == ":memory:":
            self.state_db_path = ":memory:"
        else:
            self.state_db_path = Path(state_db_path)

        self._tencent_key_provider = tencent_key_provider
        self._google_key_provider = google_key_provider
        self._credential_provider = credential_provider or os.environ.get
        self._apple_service = apple_service
        self._http_client = http_client or _default_http_client
        self._timeout = float(timeout)
        self._lock = threading.RLock()
        self._mem_conn: sqlite3.Connection | None = None
        if self.state_db_path != ":memory:":
            Path(self.state_db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self.state_db_path == ":memory:":
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn
        conn = sqlite3.connect(str(self.state_db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_schema(self) -> None:
        ddl = """
        CREATE TABLE IF NOT EXISTS map_query_results (
            result_id TEXT PRIMARY KEY,
            principal TEXT NOT NULL,
            profile TEXT NOT NULL,
            session_id TEXT NOT NULL,
            message_id TEXT,
            request_key TEXT NOT NULL,
            query_type TEXT NOT NULL,
            destination TEXT NOT NULL,
            origin TEXT,
            routed_provider TEXT NOT NULL,
            routing_reason TEXT NOT NULL,
            destination_region TEXT NOT NULL,
            auth_state TEXT NOT NULL,
            status TEXT NOT NULL,
            render_mode TEXT NOT NULL DEFAULT 'direct_url',
            items_json TEXT NOT NULL,
            route_json TEXT,
            deep_link TEXT NOT NULL,
            map_url TEXT,
            embed_url TEXT,
            error_code TEXT,
            fetched_at TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            routing_details_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE (principal, profile, request_key)
        );
        CREATE INDEX IF NOT EXISTS idx_map_results_scope
            ON map_query_results (principal, profile, result_id);
        """
        def _migrate(conn: sqlite3.Connection) -> None:
            conn.executescript(ddl)
            conn.execute("BEGIN IMMEDIATE")
            cols = {row[1] for row in conn.execute("PRAGMA table_info(map_query_results)").fetchall()}
            if "render_mode" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN render_mode TEXT NOT NULL DEFAULT 'api'")
            if "map_url" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN map_url TEXT")
            if "embed_url" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN embed_url TEXT")
            if "routing_details_json" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN routing_details_json TEXT NOT NULL DEFAULT '{}'")

        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _migrate(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _migrate(conn)

    def _credential(self, name: str) -> str:
        raw = self._credential_provider(name)
        return raw.strip() if isinstance(raw, str) else ""

    def _resolve_key(self, provider: str) -> str:
        if provider == "tencent_maps":
            raw = self._tencent_key_provider() if callable(self._tencent_key_provider) else self._credential("TENCENT_MAPS_KEY")
        elif provider == "google_maps":
            raw = self._google_key_provider() if callable(self._google_key_provider) else self._credential("GOOGLE_MAPS_API_KEY")
        elif provider == "amap":
            raw = self.licensed_amap_key(self._credential)
        else:
            raw = ""
        return raw.strip() if isinstance(raw, str) else ""

    @staticmethod
    def licensed_amap_key(credential: Callable[[str], str]) -> str:
        if credential("AMAP_COMMERCIAL_LICENSE").lower() in {"1", "true"}:
            return credential("AMAP_MAPS_KEY")
        return ""

    @staticmethod
    def map_provider_policy(amap_configured: bool) -> dict[str, Any]:
        return {
            "regional_providers": dict(REGIONAL_MAP_PROVIDERS),
            "native_preview_provider": APPLE_MAPS,
            "native_preview_platforms": sorted(NATIVE_MAP_PLATFORMS),
            "providers": {
                "tencent_maps": {"active": True, "status": "REGIONAL_PRIMARY", "region": "cn_mainland"},
                "google_maps": {"active": True, "status": "REGIONAL_PRIMARY", "region": "overseas"},
                APPLE_MAPS: {"active": True, "status": "NATIVE_PREVIEW_AND_EXPLICIT_PROVIDER"},
                "amap": {"active": amap_configured, "status": "READY" if amap_configured else "WAIT_COMMERCIAL"},
            },
        }

    def _apple(self) -> AppleEcosystemService:
        from .apple_services import AppleEcosystemService

        with self._lock:
            if self._apple_service is None:
                self._apple_service = AppleEcosystemService(
                    state_db_path=":memory:",
                    credential_provider=self._credential_provider,
                    http_client=self._http_client,
                    timeout=self._timeout,
                )
            return self._apple_service

    def status(self) -> dict[str, dict[str, Any]]:
        """Return non-secret map provider readiness."""
        tc = bool(self._resolve_key("tencent_maps"))
        gg = bool(self._resolve_key("google_maps"))
        amap = bool(self._resolve_key("amap"))
        return {
            "tencent_maps": {
                "configured": True,
                "key_configured": tc,
                "direct_url_enabled": True,
                "auth_state": "READY" if tc else "READY_DIRECT_URL",
            },
            "google_maps": {
                "configured": True,
                "key_configured": gg,
                "direct_url_enabled": True,
                "auth_state": "READY" if gg else "READY_DIRECT_URL",
            },
            APPLE_MAPS: {"configured": True, "direct_url_enabled": True, "auth_state": "READY_DIRECT_URL",
                         "native_preview_platforms": sorted(NATIVE_MAP_PLATFORMS)},
            "amap": {"configured": amap, "key_configured": amap, "direct_url_enabled": amap,
                     "auth_state": "READY" if amap else "WAIT_COMMERCIAL"},
        }

    @staticmethod
    def classify_destination(
        destination: str,
        *,
        origin: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        region_hint: str | None = None,
    ) -> dict[str, str]:
        """Deterministically route CN mainland -> tencent_maps; HK/MO/TW & overseas -> google_maps."""
        dest = str(destination or "").strip()
        orig = str(origin or "").strip()
        if region_hint in REGIONAL_MAP_PROVIDERS:
            return {"region": region_hint, "provider": REGIONAL_MAP_PROVIDERS[region_hint],
                    "reason": f"explicit_region_hint_{region_hint}"}
        if not dest and not _is_finite_coord(lat, lng):
            raise ValueError("destination_or_coordinates_required")

        # 1. Explicit HK/MO/TW or overseas in destination always takes precedence.
        if dest:
            if _contains_any_zh(dest, _HK_MO_TW_ZH) or _HK_MO_TW_EN_RE.search(dest):
                return {"region": "overseas", "provider": "google_maps", "reason": "hk_mo_tw_destination"}
            if _contains_any_zh(dest, _OVERSEAS_ZH) or _OVERSEAS_EN_RE.search(dest):
                return {"region": "overseas", "provider": "google_maps", "reason": "overseas_destination_match"}
            if _contains_any_zh(dest, _CN_MAINLAND_ZH) or _CN_MAINLAND_EN_RE.search(dest):
                return {"region": "cn_mainland", "provider": "tencent_maps", "reason": "cn_mainland_destination_match"}

        # 2. Explicit coordinates check.
        dest_coord = _coordinate_pair(dest)
        if dest_coord and _is_finite_coord(*dest_coord):
            lat, lng = dest_coord
        if _is_finite_coord(lat, lng):
            region, provider, reason = _classify_coords(float(lat), float(lng))
            return {"region": region, "provider": provider, "reason": reason}

        # 3. Fallback to origin geographic context if destination had no geo marker.
        if orig:
            if (
                _contains_any_zh(orig, _HK_MO_TW_ZH)
                or _HK_MO_TW_EN_RE.search(orig)
                or _contains_any_zh(orig, _OVERSEAS_ZH)
                or _OVERSEAS_EN_RE.search(orig)
            ):
                return {"region": "overseas", "provider": "google_maps", "reason": "overseas_origin_context"}
            if _contains_any_zh(orig, _CN_MAINLAND_ZH) or _CN_MAINLAND_EN_RE.search(orig):
                return {"region": "cn_mainland", "provider": "tencent_maps", "reason": "cn_mainland_origin_context"}

        # 4. Chinese script heuristic (after overseas/HK/MO/TW exclusions above).
        if dest and _CJK_RE.search(dest):
            return {"region": "cn_mainland", "provider": "tencent_maps", "reason": "cn_text_heuristic"}

        return {"region": "overseas", "provider": "google_maps", "reason": "default_overseas"}

    def _invoke_http(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, Any]:
        client = self._http_client
        if callable(client):
            raw = client(method, url, headers=headers or {}, body=body, timeout=self._timeout)
        elif hasattr(client, "request"):
            raw = client.request(method, url, headers=headers or {}, body=body, timeout=self._timeout)
        else:
            raise RuntimeError("invalid_http_client")

        if isinstance(raw, tuple) and len(raw) == 2:
            status_code, payload = int(raw[0]), raw[1]
        elif isinstance(raw, dict):
            status_code, payload = 200, raw
        else:
            raise RuntimeError("invalid_http_response")

        if isinstance(payload, (bytes, bytearray)):
            text = bytes(payload).decode("utf-8", errors="replace")
            parsed = json.loads(text) if text.strip() else {}
        elif isinstance(payload, str):
            parsed = json.loads(payload) if payload.strip() else {}
        elif isinstance(payload, dict):
            parsed = payload
        else:
            raise RuntimeError("invalid_http_payload")
        return status_code, parsed

    def _query_tencent(
        self,
        *,
        key: str,
        query_type: str,
        destination: str,
        origin: str | None,
        lat: float | None,
        lng: float | None,
        travel_mode: str = "driving",
    ) -> tuple[str, str, list[dict[str, Any]], dict[str, Any] | None, str | None]:
        if query_type == "search_poi":
            boundary = (
                f"nearby({float(lat)},{float(lng)},5000)"
                if _is_finite_coord(lat, lng)
                else "region(全国,0)"
            )
            params = urllib.parse.urlencode(
                {"keyword": destination, "boundary": boundary, "page_size": 10, "key": key}
            )
            url = f"https://apis.map.qq.com/ws/place/v1/search?{params}"
            status_code, data = self._invoke_http("GET", url)
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            if data.get("status") != 0:
                return "ERROR", "ERROR", [], None, f"TENCENT_LBS_STATUS_{data.get('status', 'ERR')}"
            items = []
            for row in data.get("data") or []:
                loc = row.get("location") or {}
                title = str(row.get("title") or "").strip()
                items.append(
                    {
                        "id": str(row.get("id") or ""),
                        "name": title,
                        "address": str(row.get("address") or ""),
                        "lat": loc.get("lat"),
                        "lng": loc.get("lng"),
                        "category": str(row.get("category") or ""),
                        "distance_m": row.get("_distance"),
                        "provider": "tencent_maps",
                        "map_url": _build_deep_link("tencent_maps", "search_poi", title or destination, lat=loc.get("lat"), lng=loc.get("lng")),
                    }
                )
            return "READY", "READY", items, None, None

        if query_type == "route_plan":
            endpoints = []
            for place in (origin, destination):
                coords = _coordinate_pair(place)
                if not coords or not _is_finite_coord(*coords):
                    coords = self._geocode_for_provider("tencent_maps", key, place)
                if coords is None:
                    return "ERROR", "ERROR", [], None, "MAP_ROUTE_LOCATION_UNRESOLVED"
                endpoints.append(f"{coords[0]},{coords[1]}")
            params = {"from": endpoints[0], "to": endpoints[1], "key": key}
            if travel_mode == "subway":
                params["policy"] = "SUBWAY_FIRST"
            endpoint = "transit" if travel_mode in TRANSIT_MODES else travel_mode
            url = f"https://apis.map.qq.com/ws/direction/v1/{endpoint}/?{urllib.parse.urlencode(params)}"
            status_code, data = self._invoke_http("GET", url)
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            if data.get("status") != 0:
                return "ERROR", "ERROR", [], None, f"TENCENT_LBS_STATUS_{data.get('status', 'ERR')}"
            routes = (data.get("result") or {}).get("routes") or []
            if not routes:
                return "READY", "READY", [], None, None
            r0 = routes[0]
            dur_raw = r0.get("duration")
            duration_s = _minutes_to_seconds(dur_raw)
            steps = []
            for s in r0.get("steps") or []:
                lines = s.get("lines") or []
                line = lines[0] if lines else {}
                steps.append(
                    {
                        "instruction": str(s.get("instruction") or line.get("title") or ""),
                        "distance_m": s.get("distance"),
                        "duration_s": _minutes_to_seconds(s.get("duration")),
                        **({"transit_line": line.get("title"), "vehicle_type": line.get("vehicle")} if line else {}),
                    }
                )
            route = {
                "provider": "tencent_maps",
                "origin": origin or "",
                "destination": destination,
                "distance_m": r0.get("distance"),
                "duration_s": duration_s,
                "summary": str(r0.get("mode") or endpoint),
                "steps": steps,
            }
            return "READY", "READY", [], route, None

        if query_type == "geocode":
            q: dict[str, Any] = {"key": key}
            if destination:
                q["address"] = destination
            elif _is_finite_coord(lat, lng):
                q["location"] = f"{float(lat)},{float(lng)}"
            url = f"https://apis.map.qq.com/ws/geocoder/v1/?{urllib.parse.urlencode(q)}"
            status_code, data = self._invoke_http("GET", url)
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            if data.get("status") != 0:
                return "ERROR", "ERROR", [], None, f"TENCENT_LBS_STATUS_{data.get('status', 'ERR')}"
            res = data.get("result") or {}
            loc = (res.get("location") or {}) if destination else {"lat": lat, "lng": lng}
            title = str(res.get("title") or (res.get("formatted_addresses") or {}).get("recommend") or destination)
            address = str(res.get("address") or title)
            items = [
                {
                    "id": "",
                    "name": title,
                    "address": address,
                    "lat": loc.get("lat"),
                    "lng": loc.get("lng"),
                    "provider": "tencent_maps",
                    "map_url": _build_deep_link("tencent_maps", "geocode", title, lat=loc.get("lat"), lng=loc.get("lng")),
                }
            ]
            return "READY", "READY", items, None, None

        raise ValueError("unsupported_tencent_query")

    def _query_google(
        self,
        *,
        key: str,
        query_type: str,
        destination: str,
        origin: str | None,
        lat: float | None,
        lng: float | None,
        travel_mode: str = "driving",
    ) -> tuple[str, str, list[dict[str, Any]], dict[str, Any] | None, str | None]:
        if query_type == "search_poi":
            body_obj: dict[str, Any] = {"textQuery": destination}
            if _is_finite_coord(lat, lng):
                body_obj["locationBias"] = {
                    "circle": {
                        "center": {"latitude": float(lat), "longitude": float(lng)},
                        "radius": 5000.0,
                    }
                }
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.location,places.rating,places.googleMapsUri",
            }
            status_code, data = self._invoke_http(
                "POST",
                "https://places.googleapis.com/v1/places:searchText",
                headers=headers,
                body=json.dumps(body_obj).encode("utf-8"),
            )
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            items = []
            for p in data.get("places") or []:
                disp = p.get("displayName") or {}
                name = str(disp.get("text") if isinstance(disp, dict) else disp or "")
                loc = p.get("location") or {}
                items.append(
                    {
                        "id": str(p.get("id") or ""),
                        "name": name,
                        "address": str(p.get("formattedAddress") or ""),
                        "lat": loc.get("latitude"),
                        "lng": loc.get("longitude"),
                        "rating": p.get("rating"),
                        "provider": "google_maps",
                        "map_url": str(p.get("googleMapsUri") or _build_deep_link("google_maps", "search_poi", name or destination)),
                    }
                )
            return "READY", "READY", items, None, None

        if query_type == "route_plan":
            modes = {"driving": "DRIVE", "walking": "WALK", "bicycling": "BICYCLE",
                     "transit": "TRANSIT", "subway": "TRANSIT"}
            body_obj = {
                "origin": _google_waypoint(origin),
                "destination": _google_waypoint(destination),
                "travelMode": modes[travel_mode],
            }
            fields = ("routes.duration,routes.distanceMeters,routes.description,routes.legs.steps.navigationInstruction,"
                      "routes.legs.steps.distanceMeters,routes.legs.steps.staticDuration")
            if travel_mode in TRANSIT_MODES:
                fields += ",routes.legs.steps.transitDetails"
            if travel_mode == "subway":
                body_obj["transitPreferences"] = {"allowedTravelModes": ["SUBWAY"]}
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": fields,
            }
            status_code, data = self._invoke_http(
                "POST",
                "https://routes.googleapis.com/directions/v2:computeRoutes",
                headers=headers,
                body=json.dumps(body_obj).encode("utf-8"),
            )
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            routes = data.get("routes") or []
            if not routes:
                return "READY", "READY", [], None, None
            r0 = routes[0]
            steps = []
            for leg in r0.get("legs") or []:
                for st in leg.get("steps") or []:
                    nav = st.get("navigationInstruction") or {}
                    line = (st.get("transitDetails") or {}).get("transitLine") or {}
                    steps.append(
                        {
                            "instruction": str(nav.get("instructions") or ""),
                            "distance_m": st.get("distanceMeters"),
                            "duration_s": _parse_duration_seconds(st.get("staticDuration")),
                            **({"transit_line": line.get("nameShort") or line.get("name"),
                                "vehicle_type": (line.get("vehicle") or {}).get("type")} if line else {}),
                        }
                    )
            route = {
                "provider": "google_maps",
                "origin": origin or "",
                "destination": destination,
                "distance_m": r0.get("distanceMeters"),
                "duration_s": _parse_duration_seconds(r0.get("duration")),
                "summary": str(r0.get("description") or modes[travel_mode]),
                "steps": steps,
            }
            return "READY", "READY", [], route, None

        if query_type == "geocode":
            q: dict[str, Any] = {"key": key}
            if destination:
                q["address"] = destination
            elif _is_finite_coord(lat, lng):
                q["latlng"] = f"{float(lat)},{float(lng)}"
            url = f"https://maps.googleapis.com/maps/api/geocode/json?{urllib.parse.urlencode(q)}"
            status_code, data = self._invoke_http("GET", url)
            if status_code >= 400:
                return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
            gstatus = data.get("status")
            if gstatus not in ("OK", "ZERO_RESULTS"):
                return "ERROR", "ERROR", [], None, f"GOOGLE_GEOCODE_{gstatus or 'ERR'}"
            items = []
            for r in data.get("results") or []:
                loc = (r.get("geometry") or {}).get("location") or {}
                addr = str(r.get("formatted_address") or "")
                items.append(
                    {
                        "id": str(r.get("place_id") or ""),
                        "name": addr or destination,
                        "address": addr,
                        "lat": loc.get("lat"),
                        "lng": loc.get("lng"),
                        "provider": "google_maps",
                        "map_url": _build_deep_link("google_maps", "geocode", addr or destination),
                    }
                )
            return "READY", "READY", items, None, None

        raise ValueError("unsupported_google_query")

    def _geocode_for_provider(self, provider: str, key: str, destination: str) -> tuple[float, float] | None:
        lookup = self._query_tencent if provider == "tencent_maps" else self._query_google
        _, status, items, _, _ = lookup(
            key=key, query_type="geocode", destination=destination, origin=None, lat=None, lng=None,
        )
        if status == "READY" and items:
            lat, lng = items[0].get("lat"), items[0].get("lng")
            if _is_finite_coord(lat, lng):
                return float(lat), float(lng)
        return None

    def _amap_get(self, endpoint: str, key: str, **params: Any) -> dict[str, Any]:
        query = urllib.parse.urlencode({**params, "key": key})
        status, data = self._invoke_http("GET", f"https://restapi.amap.com/{endpoint}?{query}")
        ok = data.get("errcode") == 0 if endpoint.startswith("v4/") else str(data.get("status")) == "1"
        if status >= 400 or not ok:
            raise RuntimeError("amap_upstream_error")
        return data

    def _amap_location(self, key: str, place: str) -> dict[str, Any]:
        pair = _coordinate_pair(place)
        if pair and _is_finite_coord(*pair):
            lat, lng = pair
            location = f"{lng:.6f},{lat:.6f}"
            data = self._amap_get("v3/geocode/regeo", key, location=location).get("regeocode") or {}
            return {**(data.get("addressComponent") or {}), "location": location,
                    "formatted_address": data.get("formatted_address")}
        data = self._amap_get("v3/geocode/geo", key, address=place)
        return next(iter(data.get("geocodes") or []), {})

    def _query_amap(
        self, *, key: str, query_type: str, destination: str, origin: str | None,
        lat: float | None, lng: float | None, travel_mode: str,
    ) -> tuple[str, str, list[dict[str, Any]], dict[str, Any] | None, str | None]:
        if query_type == "route_plan":
            start = self._amap_location(key, origin)
            end = self._amap_location(key, destination)
            if not start.get("location") or not end.get("location"):
                return "ERROR", "ERROR", [], None, "MAP_ROUTE_LOCATION_UNRESOLVED"
            params = {"origin": start["location"], "destination": end["location"]}
            if travel_mode in TRANSIT_MODES:
                city = start.get("citycode") or start.get("city") or start.get("province")
                cityd = end.get("citycode") or end.get("city") or end.get("province")
                if not city or not cityd:
                    return "ERROR", "ERROR", [], None, "AMAP_TRANSIT_CITY_UNRESOLVED"
                data = self._amap_get("v3/direction/transit/integrated", key, city=city, cityd=cityd, **params)
                paths = (data.get("route") or {}).get("transits") or []
                if travel_mode == "subway":
                    paths = [path for path in paths if any(
                        "地铁" in str(line.get("type") or "")
                        for segment in path.get("segments") or []
                        for line in (segment.get("bus") or {}).get("buslines") or []
                    )]
            elif travel_mode == "bicycling":
                data = self._amap_get("v4/direction/bicycling", key, **params)
                paths = (data.get("data") or {}).get("paths") or []
            else:
                data = self._amap_get(f"v3/direction/{travel_mode}", key, **params)
                paths = (data.get("route") or {}).get("paths") or []
            if not paths:
                return "READY", "READY", [], None, None
            path = paths[0]
            steps = [
                {"instruction": step.get("instruction") or "", "distance_m": _parse_number(step.get("distance")),
                 "duration_s": _parse_number(step.get("duration"))}
                for step in path.get("steps") or []
            ]
            for segment in path.get("segments") or []:
                steps.extend(
                    {"instruction": line.get("name") or "", "transit_line": line.get("name"),
                     "vehicle_type": line.get("type"), "distance_m": _parse_number(line.get("distance")),
                     "duration_s": _parse_number(line.get("duration"))}
                    for line in (segment.get("bus") or {}).get("buslines") or []
                )
            link_modes = {"subway": "bus", "transit": "bus", "driving": "car", "walking": "walk",
                          "bicycling": "ride"}
            link_params = urllib.parse.urlencode({
                "from": f"{params['origin']},{origin}", "to": f"{params['destination']},{destination}",
                "mode": link_modes[travel_mode], "src": "Mimi",
            })
            return "READY", "READY", [], {
                "provider": "amap", "origin": origin, "destination": destination,
                "distance_m": _parse_number(path.get("distance")), "duration_s": _parse_number(path.get("duration")),
                "summary": travel_mode, "steps": steps, "map_url": f"https://uri.amap.com/navigation?{link_params}",
            }, None

        if query_type == "geocode":
            place = destination or f"{lat},{lng}"
            row = self._amap_location(key, place)
            rows = [row] if row else []
        else:
            if _is_finite_coord(lat, lng):
                data = self._amap_get("v3/place/around", key, keywords=destination, location=f"{lng},{lat}")
            else:
                data = self._amap_get("v3/place/text", key, keywords=destination)
            rows = data.get("pois") or []
        items = []
        for row in rows:
            pair = _coordinate_pair(str(row.get("location") or ""))
            if pair and _is_finite_coord(pair[1], pair[0]):
                name = row.get("name") or row.get("formatted_address") or destination
                items.append({
                    "provider": "amap", "id": row.get("id") or "", "name": name,
                    "address": row.get("formatted_address") or row.get("address") or "",
                    "lat": pair[1], "lng": pair[0],
                    "map_url": _build_deep_link("amap", query_type, name, lat=pair[1], lng=pair[0]),
                })
        return "READY", "READY", items, None, None

    def _query_apple(
        self, *, query_type: str, destination: str, origin: str | None, lat: float | None, lng: float | None,
        travel_mode: str, apple_service: AppleEcosystemService | None,
    ) -> dict[str, Any]:
        apple = apple_service or self._apple()
        if query_type == "route_plan":
            modes = {"driving": "Automobile", "walking": "Walking", "bicycling": "Cycling"}
            return apple.plan_route(origin=origin, destination=destination, transport_type=modes[travel_mode])
        if query_type == "geocode":
            return apple.geocode_place(query=destination, lat=lat, lng=lng)
        return apple.search_places(query=destination or f"{lat},{lng}", lat=lat, lng=lng)

    def _weather_json(self, url: str) -> dict[str, Any]:
        code, data = self._invoke_http("GET", url)
        if code in (401, 403):
            raise _WeatherCredentialsRejected()
        if code >= 400:
            raise RuntimeError("weather_http_error")
        return data

    def _fallback_weather_data(
        self, provider: str, key: str, coords: tuple[float, float], data_set: str, language: str,
    ) -> Any:
        lat, lng = coords
        if provider == "tencent_maps":
            mode, collection = {
                "currentWeather": ("now", "realtime"),
                "forecastHourly": ("hours", "forecast_hours"),
                "forecastDaily": ("future", "forecast"),
            }[data_set]
            params = urllib.parse.urlencode({"key": key, "location": f"{lat},{lng}", "type": mode})
            data = self._weather_json(f"https://apis.map.qq.com/ws/weather/v1/?{params}")
            if data.get("status") != 0:
                return None
            entry = next(iter((data.get("result") or {}).get(collection) or []), {})
            infos = entry.get("infos") or {}
            if data_set == "currentWeather":
                return _current_weather(infos.get("weather"), infos.get("temperature"), entry.get("update_time"))
            if data_set == "forecastHourly":
                return [
                    {**weather, "forecast_start": row["hour"]}
                    for row in infos if row.get("hour") and (info := row.get("info"))
                    and (weather := _current_weather(info.get("weather"), info.get("temperature")))
                ]
            return [
                {"forecast_start": row["date"], "condition_code": row["day"].get("weather"),
                 "temperature_day_c": _parse_number(row["day"].get("temperature")),
                 "temperature_night_c": _parse_number((row.get("night") or {}).get("temperature"))}
                for row in infos if row.get("date") and row.get("day")
            ]
        if provider == "google_maps":
            endpoint = {"currentWeather": "currentConditions", "forecastHourly": "forecast/hours",
                        "forecastDaily": "forecast/days"}[data_set]
            params = {"key": key, "location.latitude": lat, "location.longitude": lng,
                      "unitsSystem": "METRIC", "languageCode": language}
            if data_set == "forecastHourly":
                params["hours"] = 24
            if data_set == "forecastDaily":
                params["days"] = 5
            data = self._weather_json(f"https://weather.googleapis.com/v1/{endpoint}:lookup?{urllib.parse.urlencode(params)}")
            if data_set == "currentWeather":
                return _google_current_weather(data)
            if data_set == "forecastHourly":
                return [
                    {**weather, "forecast_start": (row.get("interval") or {}).get("startTime")}
                    for row in data.get("forecastHours") or []
                    if (weather := _google_current_weather(row)) is not None
                ]
            return [
                {"forecast_start": (row.get("interval") or {}).get("startTime"),
                 "condition_code": ((row.get("daytimeForecast") or {}).get("weatherCondition") or {}).get("type"),
                 "temperature_max_c": _parse_number((row.get("maxTemperature") or {}).get("degrees")),
                 "temperature_min_c": _parse_number((row.get("minTemperature") or {}).get("degrees"))}
                for row in data.get("forecastDays") or []
                if row.get("maxTemperature") or row.get("minTemperature")
            ]
        token = urllib.parse.quote(key, safe="")
        data = self._weather_json(f"https://api.caiyunapp.com/v2.6/{token}/{lng},{lat}/realtime")
        if data.get("status") == "ok":
            real = (data.get("result") or {}).get("realtime") or {}
            return _current_weather(real.get("skycon"), real.get("temperature"))
        return None

    def get_weather(
        self, *, lat: float | None = None, lng: float | None = None, destination: str = "",
        data_sets: tuple[str, ...] | list[str] | None = None, language: str = "en",
        country_code: str | None = None, use_case: str = "general",
        apple_service: AppleEcosystemService | None = None,
    ) -> dict[str, Any]:
        """Query WeatherKit first, then the regional weather source and Caiyun."""
        from .apple_services import (
            WEATHERKIT_DEFAULT_DATA_SETS, WEATHERKIT_SUPPORTED_DATA_SETS, _validate_use_case,
        )

        use_case = _validate_use_case(use_case)
        requested = list(dict.fromkeys(str(ds).strip() for ds in (data_sets or WEATHERKIT_DEFAULT_DATA_SETS)))
        if not requested or any(ds not in WEATHERKIT_SUPPORTED_DATA_SETS for ds in requested):
            raise ValueError("unsupported_weatherkit_data_sets")
        if (lat is not None or lng is not None) and not _is_finite_coord(lat, lng):
            raise ValueError("invalid_coordinates")
        region_hint = "overseas" if str(country_code or "").upper() in {"HK", "MO", "TW"} else None
        classification = self.classify_destination(destination, lat=lat, lng=lng, region_hint=region_hint)
        regional = classification["provider"]
        map_key = self._resolve_key(regional)
        coords = (float(lat), float(lng)) if _is_finite_coord(lat, lng) else _coordinate_pair(destination)
        if coords and not _is_finite_coord(*coords):
            coords = None
        geocode_failed = False
        if coords is None and map_key:
            try:
                coords = self._geocode_for_provider(regional, map_key, destination)
            except _UPSTREAM_EXCEPTIONS:
                pass
            geocode_failed = coords is None
        result = {
            "ok": False, "status": WAIT_WEATHER_CREDENTIALS, "capability": "weather", "provider": None,
            "use_case": use_case, "lat": coords[0] if coords else None, "lng": coords[1] if coords else None,
            "current": None, "hourly": [], "daily": [],
            "available_data_sets": [], "missing_data_sets": requested,
        }
        if coords is None:
            if geocode_failed:
                result.update(status="UPSTREAM_ERROR", error_code="WEATHER_LOCATION_UNRESOLVED")
            else:
                result["error_code"] = "WEATHER_GEOCODER_REQUIRED"
            return result

        apple = apple_service or self._apple()
        try:
            apple_result = apple.fetch_weatherkit(
                lat=coords[0], lng=coords[1], data_sets=requested, language=language,
                country_code=country_code, use_case=use_case,
            )
        except _UPSTREAM_EXCEPTIONS:
            apple_result = {"ok": False, "status": "UPSTREAM_ERROR", "error_code": "WEATHERKIT_INVALID_RESPONSE"}
        if apple_result["ok"]:
            return {**result, **apple_result}
        if apple_result.get("missing_credentials"):
            result["missing_credentials"] = apple_result["missing_credentials"]
        apple_error = apple_result.get("error_code")
        if apple_error:
            result["error_code"] = apple_error

        regional_key = self._credential("TENCENT_WEATHER_API_KEY" if regional == "tencent_maps"
                                        else "GOOGLE_WEATHER_API_KEY") or map_key
        targets = (("currentWeather", "current"), ("forecastHourly", "hourly"), ("forecastDaily", "daily"))
        upstream_failed = apple_result["status"] == "UPSTREAM_ERROR" and apple_error not in {
            "WEATHERKIT_HTTP_401", "WEATHERKIT_HTTP_403",
        }
        for provider, key in ((regional, regional_key), ("caiyun", self._credential("CAIYUN_WEATHER_TOKEN"))):
            if not key:
                continue
            available, values = [], {}
            for data_set, field in targets:
                if data_set not in requested or (provider == "caiyun" and data_set != "currentWeather"):
                    continue
                try:
                    value = self._fallback_weather_data(provider, key, coords, data_set, language)
                except _WeatherCredentialsRejected:
                    break
                except _UPSTREAM_EXCEPTIONS:
                    upstream_failed = True
                    continue
                if value:
                    available.append(data_set)
                    values[field] = value
                else:
                    upstream_failed = True
            if available:
                result.pop("error_code", None)
                result.pop("missing_credentials", None)
                return {
                    **result, **values, "ok": True, "status": "READY", "provider": provider,
                    "available_data_sets": available,
                    "missing_data_sets": [ds for ds in requested if ds not in available],
                }
        if upstream_failed:
            result.update(status="UPSTREAM_ERROR", error_code="WEATHER_UPSTREAM_UNAVAILABLE")
        return result

    @staticmethod
    def _row_to_dict(row: sqlite3.Row, *, deduplicated: bool) -> dict[str, Any]:
        keys = set(row.keys())
        auth_state = row["auth_state"]
        render_mode = row["render_mode"] if "render_mode" in keys and row["render_mode"] else (
            "direct_url" if auth_state == "READY_DIRECT_URL" else ("wait_auth" if auth_state == "WAIT_AUTH" else "api")
        )
        map_url = (row["map_url"] if "map_url" in keys and row["map_url"] else None) or row["deep_link"]
        embed_url = (
            row["embed_url"]
            if "embed_url" in keys and row["embed_url"] is not None
            else _build_embed_url(
                row["routed_provider"],
                row["query_type"],
                row["destination"],
                origin=row["origin"],
            )
        )
        details = json.loads(row["routing_details_json"])
        routed_provider = details["weather"]["provider"] if "weather" in details else row["routed_provider"]
        return {
            "client_platform": "web",
            "preferred_provider": "auto",
            "travel_mode": "driving",
            **details,
            "result_id": row["result_id"],
            "request_key": row["request_key"],
            "deduplicated": deduplicated,
            "routed_provider": routed_provider,
            "routing_reason": row["routing_reason"],
            "destination_region": row["destination_region"],
            "auth_state": auth_state,
            "status": row["status"],
            "render_mode": render_mode,
            "items": json.loads(row["items_json"]),
            "route": json.loads(row["route_json"]) if row["route_json"] is not None else None,
            "map_url": map_url,
            "embed_url": embed_url,
            "deep_link": row["deep_link"],
            "error_code": row["error_code"],
            "fetched_at": row["fetched_at"],
            "query_type": row["query_type"],
            "destination": row["destination"],
            "origin": row["origin"],
            "session_id": row["session_id"],
            "message_id": row["message_id"],
        }

    def query(
        self,
        *,
        principal: str,
        profile: str,
        session_id: str,
        message_id: str | None,
        request_key: str,
        query_type: str,
        destination: str,
        origin: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
        require_api_key: bool = False,
        client_platform: str = "web",
        preferred_provider: str = "auto",
        travel_mode: str = "driving",
        apple_service: AppleEcosystemService | None = None,
    ) -> dict[str, Any]:
        """Route by destination, support direct-URL mode or API mode, and persist in SQLite."""
        clean_principal = str(principal or "").strip()
        clean_profile = str(profile or "").strip()
        clean_session = str(session_id or "").strip()
        clean_req_key = str(request_key or "").strip()
        clean_qtype = str(query_type or "").strip()
        clean_dest = str(destination or "").strip()
        clean_origin = str(origin).strip() if isinstance(origin, str) and origin.strip() else None
        clean_msg_id = str(message_id).strip() if isinstance(message_id, str) and message_id.strip() else None

        if not clean_principal or not clean_profile:
            raise ValueError("principal_and_profile_required")
        if not clean_session:
            raise ValueError("session_id_required")
        if not clean_req_key:
            raise ValueError("request_key_required")
        if clean_qtype not in SUPPORTED_QUERY_TYPES:
            raise ValueError(f"unsupported_query_type:{clean_qtype}")
        if not clean_dest and not _is_finite_coord(lat, lng):
            raise ValueError("destination_or_coordinates_required")

        if (lat is not None or lng is not None) and not _is_finite_coord(lat, lng):
            raise ValueError("invalid_coordinates")
        client_platform = _option("client_platform", client_platform, CLIENT_PLATFORMS)
        preferred_provider = _option("preferred_provider", preferred_provider, MAP_PROVIDER_PREFERENCES)
        travel_mode = _option("travel_mode", travel_mode, TRAVEL_MODES)
        options = {
            "client_platform": client_platform, "preferred_provider": preferred_provider, "travel_mode": travel_mode,
        }
        fingerprint_fields = {
            "query_type": clean_qtype, "destination": clean_dest, "origin": clean_origin,
            "lat": float(lat) if lat is not None else None, "lng": float(lng) if lng is not None else None,
            "require_api_key": bool(require_api_key),
        }
        # Default options retain the fingerprint of requests persisted before this upgrade.
        defaults = {"client_platform": "web", "preferred_provider": "auto", "travel_mode": "driving"}
        fingerprint_fields.update({name: value for name, value in options.items() if value != defaults[name]})
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_fields, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()

        with self._lock:
            existing_row = self._fetch_by_request_key(clean_principal, clean_profile, clean_req_key)
            if existing_row is not None:
                if existing_row["request_fingerprint"] != fingerprint:
                    raise ValueError("request_key_conflict")
                return self._row_to_dict(existing_row, deduplicated=True)

        classification = self.classify_destination(clean_dest, origin=clean_origin, lat=lat, lng=lng)
        regional = classification["provider"]
        provider = regional if preferred_provider == "auto" else preferred_provider
        region = classification["region"]
        reason = classification["reason"]
        native = client_platform in NATIVE_MAP_PLATFORMS
        details: dict[str, Any] = {**options, "regional_map_provider": regional}
        if lat is not None:
            details.update(lat=lat, lng=lng)
        if native and clean_qtype != "weather_now":
            details["native_preview_provider"] = APPLE_MAPS

        is_route = clean_qtype == "route_plan"
        if is_route and travel_mode in TRANSIT_MODES and provider == APPLE_MAPS:
            # Apple Maps Server API directions supports driving, walking and cycling.
            provider = regional
            reason = "regional_transit_for_apple_preference"
        elif preferred_provider != "auto":
            reason = "explicit_provider_preference"

        coord_text = f"{lat},{lng}" if lat is not None else ""
        route_origin = clean_origin or (coord_text if clean_dest else "")
        route_dest = clean_dest or coord_text
        link_provider = regional if clean_qtype == "weather_now" else provider
        link_args = {
            "origin": route_origin if is_route else clean_origin,
            "lat": lat, "lng": lng, "travel_mode": travel_mode,
        }
        deep_link = _build_deep_link(link_provider, clean_qtype, route_dest if is_route else clean_dest, **link_args)
        embed_url = _build_embed_url(link_provider, clean_qtype, route_dest if is_route else clean_dest, **link_args)
        if provider == APPLE_MAPS:
            details["regional_map_url"] = _build_deep_link(
                regional, clean_qtype, route_dest if is_route else clean_dest, **link_args,
            )
        items: list[dict[str, Any]] = []
        route: dict[str, Any] | None = None
        error_code: str | None = None
        render_mode = "api"
        api_key = self._resolve_key(provider) if clean_qtype != "weather_now" else ""

        if clean_qtype == "weather_now":
            weather = self.get_weather(lat=lat, lng=lng, destination=clean_dest, data_sets=("currentWeather",),
                                       apple_service=apple_service)
            details["weather"] = weather
            provider = weather["provider"] or regional
            reason = "weather_provider_priority"
            status = auth_state = weather["status"]
            render_mode = "api" if weather["ok"] else "wait_auth" if status == WAIT_WEATHER_CREDENTIALS else "api"
            error_code = weather.get("error_code") or (status if not weather["ok"] else None)
            if current := weather["current"]:
                condition, temperature = current.get("condition_code") or "", current.get("temperature_c")
                items = [{
                    "id": "", "name": clean_dest, "address": f"{condition} {temperature}°C".strip()
                    if temperature is not None else condition,
                    "weather": condition, "temperature": temperature, "provider": provider, "map_url": deep_link,
                }]
        elif provider == "amap" and (region != "cn_mainland" or not api_key):
            status = auth_state = "WAIT_COMMERCIAL" if region == "cn_mainland" else "UNSUPPORTED_REGION"
            error_code = "AMAP_LICENSE_OR_KEY_MISSING" if region == "cn_mainland" else "AMAP_MAINLAND_ONLY"
            deep_link = embed_url = ""
            render_mode = "wait_auth"
        elif is_route and not route_origin:
            status = auth_state = "WAIT_ORIGIN" if require_api_key or provider == "amap" else "READY_DIRECT_URL"
            if status == "READY_DIRECT_URL":
                status = "READY"
            else:
                error_code = "MAP_ROUTE_ORIGIN_REQUIRED"
            render_mode = "direct_url"
        elif provider == APPLE_MAPS:
            try:
                apple = self._query_apple(
                    query_type=clean_qtype, destination=route_dest if is_route else clean_dest,
                    origin=route_origin, lat=lat, lng=lng, travel_mode=travel_mode, apple_service=apple_service,
                )
            except _UPSTREAM_EXCEPTIONS as exc:
                apple = {"status": "UPSTREAM_ERROR", "error_code": f"MAP_UPSTREAM_FAILED:{type(exc).__name__}"}
            status = auth_state = apple["status"]
            error_code = apple.get("error_code")
            if apple.get("ok"):
                items, route = apple.get("items", []), apple.get("route")
            elif status == "WAIT_APPLE_DEVELOPER_PROGRAM" and not require_api_key:
                status, auth_state = "READY", "READY_DIRECT_URL"
                render_mode = "native_mapkit" if native else "direct_url"
            elif status == "WAIT_APPLE_DEVELOPER_PROGRAM":
                render_mode = "wait_auth"
                error_code = "MAP_API_KEY_MISSING"
        elif not api_key:
            status = "WAIT_AUTH" if require_api_key else "READY"
            auth_state = "WAIT_AUTH" if require_api_key else "READY_DIRECT_URL"
            render_mode = "wait_auth" if require_api_key else "direct_url"
            error_code = "MAP_API_KEY_MISSING" if require_api_key else ""
        else:
            lookup = {"tencent_maps": self._query_tencent, "google_maps": self._query_google, "amap": self._query_amap}
            try:
                auth_state, status, items, route, error_code = lookup[provider](
                    key=api_key, query_type=clean_qtype, destination=route_dest if is_route else clean_dest,
                    origin=route_origin, lat=lat, lng=lng, travel_mode=travel_mode,
                )
            except _UPSTREAM_EXCEPTIONS as exc:
                safe_type = _scrub_secret(type(exc).__name__, api_key)
                auth_state = status = "ERROR"
                error_code = f"MAP_UPSTREAM_FAILED:{safe_type}"

        if route is not None:
            route["travel_mode"] = travel_mode
            if provider == "amap":
                deep_link = embed_url = route["map_url"]

        result_id = f"map-{uuid.uuid4().hex[:16]}"
        fetched_at = _utc_now_iso()

        with self._lock:
            self._insert_result(
                result_id=result_id,
                principal=clean_principal,
                profile=clean_profile,
                session_id=clean_session,
                message_id=clean_msg_id,
                request_key=clean_req_key,
                query_type=clean_qtype,
                destination=clean_dest,
                origin=clean_origin,
                routed_provider=provider,
                routing_reason=reason,
                destination_region=region,
                auth_state=auth_state,
                status=status,
                render_mode=render_mode,
                items=items,
                route=route,
                deep_link=deep_link,
                map_url=deep_link,
                embed_url=embed_url,
                error_code=error_code,
                fetched_at=fetched_at,
                request_fingerprint=fingerprint,
                routing_details=details,
            )
            saved = self._fetch_by_request_key(clean_principal, clean_profile, clean_req_key)
            if saved["request_fingerprint"] != fingerprint:
                raise ValueError("request_key_conflict")
            return self._row_to_dict(saved, deduplicated=saved["result_id"] != result_id)

    def _fetch_by_request_key(
        self, principal: str, profile: str, request_key: str
    ) -> sqlite3.Row | None:
        sql = """
        SELECT * FROM map_query_results
        WHERE principal = ? AND profile = ? AND request_key = ?
        LIMIT 1
        """
        if self.state_db_path == ":memory:":
            return self._connect().execute(sql, (principal, profile, request_key)).fetchone()
        with closing(self._connect()) as conn:
            return conn.execute(sql, (principal, profile, request_key)).fetchone()

    def _insert_result(
        self,
        *,
        result_id: str,
        principal: str,
        profile: str,
        session_id: str,
        message_id: str | None,
        request_key: str,
        query_type: str,
        destination: str,
        origin: str | None,
        routed_provider: str,
        routing_reason: str,
        destination_region: str,
        auth_state: str,
        status: str,
        render_mode: str,
        items: list[dict[str, Any]],
        route: dict[str, Any] | None,
        deep_link: str,
        map_url: str,
        embed_url: str,
        error_code: str | None,
        fetched_at: str,
        request_fingerprint: str,
        routing_details: dict[str, Any],
    ) -> None:
        sql = """
        INSERT INTO map_query_results (
            result_id, principal, profile, session_id, message_id, request_key,
            query_type, destination, origin, routed_provider, routing_reason,
            destination_region, auth_state, status, render_mode, items_json, route_json,
            deep_link, map_url, embed_url, error_code, fetched_at, request_fingerprint, routing_details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (principal, profile, request_key) DO NOTHING
        """
        params = (
            result_id,
            principal,
            profile,
            session_id,
            message_id,
            request_key,
            query_type,
            destination,
            origin,
            routed_provider,
            routing_reason,
            destination_region,
            auth_state,
            status,
            render_mode,
            json.dumps(items, ensure_ascii=False),
            json.dumps(route, ensure_ascii=False) if route is not None else None,
            deep_link,
            map_url,
            embed_url,
            error_code,
            fetched_at,
            request_fingerprint,
            json.dumps(routing_details, ensure_ascii=False),
        )
        if self.state_db_path == ":memory:":
            conn = self._connect()
            with conn:
                conn.execute(sql, params)
            return
        with closing(self._connect()) as conn, conn:
            conn.execute(sql, params)

    def get_result(
        self, principal: str, profile: str, result_id: str
    ) -> dict[str, Any] | None:
        """Read back persisted map result scoped strictly by (principal, profile, result_id)."""
        clean_principal = str(principal or "").strip()
        clean_profile = str(profile or "").strip()
        clean_id = str(result_id or "").strip()
        if not clean_principal or not clean_profile or not clean_id:
            return None
        sql = """
        SELECT * FROM map_query_results
        WHERE principal = ? AND profile = ? AND result_id = ?
        LIMIT 1
        """
        with self._lock:
            if self.state_db_path == ":memory:":
                row = self._connect().execute(sql, (clean_principal, clean_profile, clean_id)).fetchone()
            else:
                with closing(self._connect()) as conn:
                    row = conn.execute(sql, (clean_principal, clean_profile, clean_id)).fetchone()
        if row is None:
            return None
        return self._row_to_dict(row, deduplicated=False)
