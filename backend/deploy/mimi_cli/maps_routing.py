"""V18 Contract C1: Destination-aware Maps Routing (Tencent LBS for CN mainland, Google Maps for overseas)."""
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
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request
import uuid


SUPPORTED_QUERY_TYPES = frozenset({"search_poi", "route_plan", "geocode", "weather_now"})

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


def _build_deep_link(
    provider: str,
    query_type: str,
    destination: str,
    origin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> str:
    dest_q = urllib.parse.quote(destination or "", safe="")
    if provider == "tencent_maps":
        if query_type == "route_plan" and origin:
            orig_q = urllib.parse.quote(origin, safe="")
            return f"https://map.qq.com/?type=route&from={orig_q}&to={dest_q}"
        if _is_finite_coord(lat, lng) and not destination:
            return f"https://map.qq.com/?type=marker&coord={lat},{lng}"
        return f"https://map.qq.com/?type=search&word={dest_q}"

    if query_type == "route_plan" and origin:
        orig_q = urllib.parse.quote(origin, safe="")
        return f"https://www.google.com/maps/dir/?api=1&origin={orig_q}&destination={dest_q}"
    if _is_finite_coord(lat, lng) and not destination:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"
    return f"https://www.google.com/maps/search/?api=1&query={dest_q}"


def _build_embed_url(
    provider: str,
    intent: str,
    destination: str,
    origin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> str:
    """Build a clean, key-free public embed/web-map URL for live card rendering."""
    clean_dest = str(destination or "").strip()
    clean_orig = str(origin or "").strip()
    if provider == "tencent_maps":
        return _build_deep_link(
            "tencent_maps",
            intent,
            clean_dest,
            origin=clean_orig or None,
            lat=lat,
            lng=lng,
        )

    if intent == "route_plan" and clean_orig:
        params = urllib.parse.urlencode(
            {"saddr": clean_orig, "daddr": clean_dest, "output": "embed"}
        )
        return f"https://maps.google.com/maps?{params}"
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
            UNIQUE (principal, profile, request_key)
        );
        CREATE INDEX IF NOT EXISTS idx_map_results_scope
            ON map_query_results (principal, profile, result_id);
        """
        def _migrate(conn: sqlite3.Connection) -> None:
            conn.executescript(ddl)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(map_query_results)").fetchall()}
            if "render_mode" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN render_mode TEXT NOT NULL DEFAULT 'api'")
            if "map_url" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN map_url TEXT")
            if "embed_url" not in cols:
                conn.execute("ALTER TABLE map_query_results ADD COLUMN embed_url TEXT")

        with self._lock:
            if self.state_db_path == ":memory:":
                conn = self._connect()
                with conn:
                    _migrate(conn)
            else:
                with closing(self._connect()) as conn, conn:
                    _migrate(conn)

    def _resolve_key(self, provider: str) -> str:
        if provider == "tencent_maps":
            raw = self._tencent_key_provider() if callable(self._tencent_key_provider) else os.environ.get("TENCENT_MAPS_KEY", "")
        elif provider == "google_maps":
            raw = self._google_key_provider() if callable(self._google_key_provider) else os.environ.get("GOOGLE_MAPS_API_KEY", "")
        else:
            raw = ""
        return raw.strip() if isinstance(raw, str) else ""

    def status(self) -> dict[str, dict[str, Any]]:
        """Return non-secret configuration/auth readiness for both map providers."""
        tc = bool(self._resolve_key("tencent_maps"))
        gg = bool(self._resolve_key("google_maps"))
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
        }

    def classify_destination(
        self,
        destination: str,
        *,
        origin: str | None = None,
        lat: float | None = None,
        lng: float | None = None,
    ) -> dict[str, str]:
        """Deterministically route CN mainland -> tencent_maps; HK/MO/TW & overseas -> google_maps."""
        dest = str(destination or "").strip()
        orig = str(origin or "").strip()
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
            params = urllib.parse.urlencode(
                {
                    "from": origin or (f"{lat},{lng}" if _is_finite_coord(lat, lng) else destination),
                    "to": destination,
                    "key": key,
                }
            )
            url = f"https://apis.map.qq.com/ws/direction/v1/driving?{params}"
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
            duration_s = int(dur_raw) * 60 if isinstance(dur_raw, (int, float)) else _parse_duration_seconds(dur_raw)
            steps = []
            for s in r0.get("steps") or []:
                s_dur = s.get("duration")
                steps.append(
                    {
                        "instruction": str(s.get("instruction") or ""),
                        "distance_m": s.get("distance"),
                        "duration_s": int(s_dur) * 60 if isinstance(s_dur, (int, float)) else _parse_duration_seconds(s_dur),
                    }
                )
            route = {
                "provider": "tencent_maps",
                "origin": origin or "",
                "destination": destination,
                "distance_m": r0.get("distance"),
                "duration_s": duration_s,
                "summary": str(r0.get("mode") or "driving"),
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
            loc = res.get("location") or {}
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

        # weather_now
        q = {"key": key}
        if _is_finite_coord(lat, lng):
            q["location"] = f"{float(lat)},{float(lng)}"
        else:
            q["address"] = destination
        url = f"https://apis.map.qq.com/ws/weather/v1/?{urllib.parse.urlencode(q)}"
        status_code, data = self._invoke_http("GET", url)
        if status_code >= 400:
            return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
        if data.get("status") != 0:
            return "ERROR", "ERROR", [], None, f"TENCENT_LBS_STATUS_{data.get('status', 'ERR')}"
        realtime = (data.get("result") or {}).get("realtime") or []
        items = []
        for entry in realtime:
            infos = entry.get("infos") or {}
            city = str(entry.get("city") or destination)
            weather = str(infos.get("weather") or "")
            temp = infos.get("temperature")
            items.append(
                {
                    "id": "",
                    "name": city,
                    "address": f"{weather} {temp}°C".strip() if temp is not None else weather,
                    "weather": weather,
                    "temperature": temp,
                    "provider": "tencent_maps",
                    "map_url": _build_deep_link("tencent_maps", "weather_now", city),
                }
            )
        return "READY", "READY", items, None, None

    def _query_google(
        self,
        *,
        key: str,
        query_type: str,
        destination: str,
        origin: str | None,
        lat: float | None,
        lng: float | None,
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
            origin_payload = (
                {"address": origin}
                if origin
                else (
                    {"location": {"latLng": {"latitude": float(lat), "longitude": float(lng)}}}
                    if _is_finite_coord(lat, lng)
                    else {"address": destination}
                )
            )
            body_obj = {
                "origin": origin_payload,
                "destination": {"address": destination},
                "travelMode": "DRIVE",
            }
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": "routes.duration,routes.distanceMeters,routes.description,routes.legs.steps.navigationInstruction,routes.legs.steps.distanceMeters,routes.legs.steps.staticDuration",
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
                    steps.append(
                        {
                            "instruction": str(nav.get("instructions") or ""),
                            "distance_m": st.get("distanceMeters"),
                            "duration_s": _parse_duration_seconds(st.get("staticDuration")),
                        }
                    )
            route = {
                "provider": "google_maps",
                "origin": origin or "",
                "destination": destination,
                "distance_m": r0.get("distanceMeters"),
                "duration_s": _parse_duration_seconds(r0.get("duration")),
                "summary": str(r0.get("description") or "DRIVE"),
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

        # weather_now
        q = {"key": key}
        if _is_finite_coord(lat, lng):
            q["location.latitude"] = float(lat)
            q["location.longitude"] = float(lng)
        else:
            q["address"] = destination
        url = f"https://weather.googleapis.com/v1/currentConditions:lookup?{urllib.parse.urlencode(q)}"
        status_code, data = self._invoke_http("GET", url)
        if status_code >= 400:
            return "ERROR", "ERROR", [], None, f"MAP_UPSTREAM_HTTP_{status_code}"
        cond = (data.get("weatherCondition") or {}).get("description") or {}
        desc = str(cond.get("text") if isinstance(cond, dict) else cond or "")
        temp = (data.get("temperature") or {}).get("degrees")
        items = [
            {
                "id": "",
                "name": destination,
                "address": f"{desc} {temp}°C".strip() if temp is not None else desc,
                "weather": desc,
                "temperature": temp,
                "provider": "google_maps",
                "map_url": _build_deep_link("google_maps", "weather_now", destination),
            }
        ]
        return "READY", "READY", items, None, None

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
            if "embed_url" in keys and row["embed_url"]
            else _build_embed_url(
                row["routed_provider"],
                row["query_type"],
                row["destination"],
                origin=row["origin"],
            )
        )
        return {
            "result_id": row["result_id"],
            "request_key": row["request_key"],
            "deduplicated": deduplicated,
            "routed_provider": row["routed_provider"],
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

        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "query_type": clean_qtype,
                    "destination": clean_dest,
                    "origin": clean_origin,
                    "lat": float(lat) if _is_finite_coord(lat, lng) else None,
                    "lng": float(lng) if _is_finite_coord(lat, lng) else None,
                    "require_api_key": bool(require_api_key),
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        # Check persisted idempotency record first (zero upstream calls on replay).
        with self._lock:
            existing_row = self._fetch_by_request_key(clean_principal, clean_profile, clean_req_key)
            if existing_row is not None:
                if existing_row["request_fingerprint"] != fingerprint:
                    raise ValueError("request_key_conflict")
                return self._row_to_dict(existing_row, deduplicated=True)

        classification = self.classify_destination(
            clean_dest,
            origin=clean_origin,
            lat=lat,
            lng=lng,
        )
        provider = classification["provider"]
        region = classification["region"]
        reason = classification["reason"]
        deep_link = _build_deep_link(provider, clean_qtype, clean_dest, origin=clean_origin, lat=lat, lng=lng)
        embed_url = _build_embed_url(provider, clean_qtype, clean_dest, origin=clean_origin, lat=lat, lng=lng)

        api_key = self._resolve_key(provider)
        if not api_key:
            if require_api_key:
                # FAIL-CLOSED: never fabricate POIs or routes when API key is explicitly required.
                auth_state = "WAIT_AUTH"
                status = "WAIT_AUTH"
                render_mode = "wait_auth"
                items: list[dict[str, Any]] = []
                route: dict[str, Any] | None = None
                error_code: str | None = "MAP_API_KEY_MISSING"
            else:
                # Direct web-map URL mode: zero upstream API calls and zero fabricated POIs/routes.
                auth_state = "READY_DIRECT_URL"
                status = "READY"
                render_mode = "direct_url"
                items = []
                route = None
                error_code = ""
        else:
            render_mode = "api"
            try:
                if provider == "tencent_maps":
                    auth_state, status, items, route, error_code = self._query_tencent(
                        key=api_key,
                        query_type=clean_qtype,
                        destination=clean_dest,
                        origin=clean_origin,
                        lat=lat,
                        lng=lng,
                    )
                else:
                    auth_state, status, items, route, error_code = self._query_google(
                        key=api_key,
                        query_type=clean_qtype,
                        destination=clean_dest,
                        origin=clean_origin,
                        lat=lat,
                        lng=lng,
                    )
            except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
                safe_type = _scrub_secret(type(exc).__name__, api_key)
                auth_state = "ERROR"
                status = "ERROR"
                items = []
                route = None
                error_code = f"MAP_UPSTREAM_FAILED:{safe_type}"

        result_id = f"map-{uuid.uuid4().hex[:16]}"
        fetched_at = _utc_now_iso()

        with self._lock:
            again = self._fetch_by_request_key(clean_principal, clean_profile, clean_req_key)
            if again is not None:
                if again["request_fingerprint"] != fingerprint:
                    raise ValueError("request_key_conflict")
                return self._row_to_dict(again, deduplicated=True)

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
            )

        return {
            "result_id": result_id,
            "request_key": clean_req_key,
            "deduplicated": False,
            "routed_provider": provider,
            "routing_reason": reason,
            "destination_region": region,
            "auth_state": auth_state,
            "status": status,
            "render_mode": render_mode,
            "items": items,
            "route": route,
            "map_url": deep_link,
            "embed_url": embed_url,
            "deep_link": deep_link,
            "error_code": error_code,
            "fetched_at": fetched_at,
            "query_type": clean_qtype,
            "destination": clean_dest,
            "origin": clean_origin,
            "session_id": clean_session,
            "message_id": clean_msg_id,
        }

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
    ) -> None:
        sql = """
        INSERT INTO map_query_results (
            result_id, principal, profile, session_id, message_id, request_key,
            query_type, destination, origin, routed_provider, routing_reason,
            destination_region, auth_state, status, render_mode, items_json, route_json,
            deep_link, map_url, embed_url, error_code, fetched_at, request_fingerprint
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
