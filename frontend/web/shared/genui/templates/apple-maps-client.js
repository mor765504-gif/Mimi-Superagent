// V18 Apple Maps Chat & Right-Panel Client Helpers.
// Dependency-free browser ES module (zero Node built-ins).

export const APPLE_MAPS_PROVIDER = 'apple_maps';

export function mapRegionLabel(region, lang = 'zh') {
  if (region === 'cn_mainland') return lang === 'en' ? 'Mainland China' : '中国大陆';
  if (region === 'overseas') return lang === 'en' ? 'Outside mainland China' : '境外';
  return '';
}

const HK_MO_TW_ZH = [
  '香港', '九龙', '新界', '中环', '尖沙咀', '铜锣湾', '旺角', '赤鱲角',
  '澳门', '氹仔', '路环', '澳門',
  '台湾', '臺灣', '台北', '臺北', '新北', '桃园', '桃園', '台中', '臺中',
  '台南', '臺南', '高雄', '基隆', '新竹', '花莲', '花蓮', '台东', '臺東',
  '澎湖', '金门', '马祖',
];

const HK_MO_TW_EN_RE = /\b(hong\s*kong|hongkong|kowloon|tsim\s*sha\s*tsui|macau|macao|taipa|coloane|taiwan|taipei|new\s*taipei|kaohsiung|taichung|tainan|taoyuan|hsinchu|keelung)\b/i;

const OVERSEAS_ZH = [
  '日本', '东京', '大阪', '京都', '横滨', '名古屋', '札幌', '福冈', '冲绳', '成田', '羽田', '新宿', '涩谷',
  '韩国', '首尔', '釜山', '济州', '仁川',
  '新加坡', '樟宜', '马来西亚', '吉隆坡', '槟城', '泰国', '曼谷', '普吉', '清迈',
  '越南', '河内', '胡志明', '印尼', '印度尼西亚', '雅加达', '巴厘岛', '菲律宾', '马尼拉',
  '印度', '新德里', '孟买', '班加罗尔',
  '英国', '伦敦', '曼彻斯特', '爱丁堡', '希思罗', '盖特威克',
  '法国', '巴黎', '里昂', '马赛', '埃菲尔', '卢浮宫',
  '德国', '柏林', '慕尼黑', '法兰克福', '汉堡',
  '意大利', '罗马', '米兰', '威尼斯', '佛罗伦萨',
  '西班牙', '马德里', '巴塞罗那', '葡萄牙', '里斯本', '荷兰', '阿姆斯特丹', '瑞士', '苏黎世', '日内瓦',
  '奥地利', '维也纳', '捷克', '布拉格', '瑞典', '斯德哥尔摩', '挪威', '奥斯陆', '丹麦', '哥本哈根', '芬兰', '赫尔辛基',
  '俄罗斯', '莫斯科', '圣彼得堡',
  '美国', '纽约', '曼哈顿', '洛杉矶', '旧金山', '圣迭戈', '西雅图', '芝加哥', '波士顿', '华盛顿', '休斯顿', '迈阿密', '拉斯维加斯', '自由女神', '时代广场', '硅谷', '苹果总部',
  '加拿大', '多伦多', '温哥华', '蒙特利尔', '墨西哥', '巴西', '阿根廷',
  '澳大利亚', '澳洲', '悉尼', '墨尔本', '布里斯班', '珀斯', '新西兰', '奥克兰',
  '阿联酋', '迪拜', '阿布扎比', '沙特', '土耳其', '伊斯坦布尔', '埃及', '开罗', '南非',
  '海外', '国外', '欧洲', '北美', '南美', '东南亚',
];

const OVERSEAS_EN_RE = /\b(japan|tokyo|osaka|kyoto|yokohama|nagoya|sapporo|fukuoka|okinawa|narita|haneda|shinjuku|shibuya|korea|seoul|busan|incheon|jeju|singapore|changi|malaysia|kuala\s*lumpur|penang|thailand|bangkok|phuket|chiang\s*mai|vietnam|hanoi|ho\s*chi\s*minh|indonesia|jakarta|bali|philippines|manila|india|delhi|mumbai|bangalore|uk|united\s*kingdom|england|britain|london|heathrow|gatwick|manchester|edinburgh|france|paris|lyon|marseille|eiffel|louvre|germany|berlin|munich|frankfurt|hamburg|italy|rome|milan|venice|florence|spain|madrid|barcelona|portugal|lisbon|netherlands|amsterdam|switzerland|zurich|geneva|austria|vienna|prague|sweden|stockholm|norway|oslo|denmark|copenhagen|finland|helsinki|russia|moscow|usa|united\s*states|america|new\s*york|nyc|manhattan|brooklyn|los\s*angeles|san\s*francisco|san\s*diego|seattle|chicago|boston|washington|houston|miami|las\s*vegas|cupertino|apple\s*park|canada|toronto|vancouver|montreal|mexico|brazil|argentina|australia|sydney|melbourne|brisbane|perth|new\s*zealand|auckland|dubai|uae|abu\s*dhabi|turkey|istanbul|egypt|cairo|south\s*africa|overseas|abroad|international)\b/i;

const CN_MAINLAND_ZH = [
  '中国大陆', '中国内地', '内地', '中国',
  '北京', '上海', '天津', '重庆',
  '河北', '山西', '辽宁', '吉林', '黑龙江',
  '江苏', '浙江', '安徽', '福建', '江西', '山东',
  '河南', '湖北', '湖南', '广东', '海南',
  '四川', '贵州', '云南', '陕西', '甘肃', '青海',
  '内蒙古', '广西', '西藏', '宁夏', '新疆',
  '广州', '深圳', '珠海', '佛山', '东莞', '中山', '惠州', '汕头',
  '杭州', '宁波', '温州', '嘉兴', '绍兴', '金华', '台州',
  '南京', '苏州', '无锡', '常州', '徐州', '南通', '扬州',
  '合肥', '芜湖', '福州', '厦门', '泉州',
  '济南', '青岛', '烟台', '潍坊', '郑州', '洛阳',
  '武汉', '宜昌', '长沙', '株洲', '南昌',
  '成都', '绵阳', '昆明', '大理', '丽江', '贵阳', '南宁', '桂林',
  '西安', '咸阳', '兰州', '西宁', '银川', '乌鲁木齐', '拉萨', '呼和浩特', '包头',
  '沈阳', '大连', '长春', '哈尔滨', '石家庄', '唐山', '太原', '海口', '三亚',
  '国贸', '中关村', '望京', '三里屯', '天安门', '故宫', '首都机场', '大兴机场', '西二旗',
  '陆家嘴', '外滩', '虹桥', '浦东', '静安', '徐家汇', '南京路',
  '南山', '福田', '罗湖', '前海', '宝安', '天河', '珠江新城', '白云机场',
  '西湖', '萧山', '高新区', '东方明珠', '鸟巢',
];

const CN_MAINLAND_EN_RE = /\b(china|mainland\s*china|prc|beijing|peking|shanghai|tianjin|chongqing|guangzhou|canton|shenzhen|zhuhai|foshan|dongguan|hangzhou|ningbo|wenzhou|nanjing|suzhou|wuxi|changzhou|hefei|fuzhou|xiamen|quanzhou|jinan|qingdao|yantai|zhengzhou|wuhan|changsha|nanchang|chengdu|kunming|guiyang|nanning|guilin|xian|xi'an|lanzhou|xining|yinchuan|urumqi|lhasa|hohhot|shenyang|dalian|changchun|harbin|shijiazhuang|taiyuan|haikou|sanya|guomao|zhongguancun|lujiazui|pudong|hongqiao|nanshan|futian|tianhe|tiananmen|forbidden\s*city|west\s*lake)\b/i;

const CJK_RE = /[\u4e00-\u9fff]/;

const NEGATIVE_CODE_OR_NONPLACE_RE = /\b(bug|error|exception|stack\s*trace|function|variable|module|import|package|config|script|repo|branch|commit|pull\s*request|issue|css|html|json|sql|api\s*key|password|token|secret|algorithm|leetcode|pytest|vitest|webpack|vite|react|vue|swift|python|javascript|typescript)\b/i;
const NEGATIVE_ZH_NONPLACE_RE = /(代码|脚本|函数|变量|报错|异常|配置文件|密钥|密码|订单|快递|价格|多少钱|怎么写|为什么|如何实现|翻译|总结|算法|代码库|仓库|分支|测试|报错信息|组件|页面|接口|文档|作业|课程)/;
const WEATHER_RE = /(天气|气温|温度|预报|下雨|降雪|台风|weather|forecast|temperature)/i;
const SHOPPING_RE = /(买一|下单|比价|优惠券|购物车|多少钱|折扣|buy|purchase|price|coupon|cart|shopping)/i;
const MAP_WORD_RE = /(地图|\bmaps?\b)/i;

const PLACE_KEYWORD_EN_RE = /\b(tower|bridge|station|airport|park|square|museum|street|road|avenue|plaza|mall|hotel|university|college|temple|palace|harbor|harbour|bay|island|mountain|lake|river|city|center|centre|building|hall|gate|garden|zoo|aquarium|beach|cathedral|church|shrine|castle|market|port|pier|stadium|arena|theater|theatre|library|hospital)\b/i;

function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

function hashSlug(value) {
  let h = 2166136261;
  const s = String(value || '');
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16).padStart(8, '0');
}

function sanitizeHttpsAppleUrl(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed) return '';
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:') return '';
    if (parsed.hostname.toLowerCase() !== 'maps.apple.com') return '';
    return parsed.toString();
  } catch {
    return '';
  }
}

function sanitizeImageDataUrl(raw) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  return /^data:image\/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/i.test(trimmed) ? trimmed : '';
}

function cleanPlaceCandidate(raw) {
  let out = String(raw ?? '').trim();
  out = out.replace(/^[，,。.!！?？:："'“”‘’\s]+|[，,。.!！?？:："'“”‘’\s]+$/g, '');
  out = out.replace(/^(?:请问|帮我|麻烦|请|查一下|看一下|找一下|搜一下|查查)\s*/i, '');
  out = out.replace(/(?:的位置|的具体位置|在哪里|在哪儿|的地图)$/i, '').trim();
  out = out.replace(/^[，,。.!！?？:："'“”‘’\s]+|[，,。.!！?？:："'“”‘’\s]+$/g, '');
  return out;
}

function looksLikeEnglishPlace(candidate, hasExplicitMapIntent) {
  if (!candidate || candidate.length < 2 || candidate.length > 80) return false;
  if (NEGATIVE_CODE_OR_NONPLACE_RE.test(candidate)) return false;
  if (hasExplicitMapIntent) {
    return !/^(?:it|this|that|they|them|something|anything|everything)$/i.test(candidate);
  }
  if (/^(?:my|your|his|her|our|their|this|that|these|those)\s+/i.test(candidate)) return false;
  if (/^(?:the|a|an)\s+[a-z]/.test(candidate) && !PLACE_KEYWORD_EN_RE.test(candidate)) return false;
  if (OVERSEAS_EN_RE.test(candidate) || HK_MO_TW_EN_RE.test(candidate) || CN_MAINLAND_EN_RE.test(candidate)) return true;
  if (PLACE_KEYWORD_EN_RE.test(candidate)) return true;
  // Require at least one capitalized token for implicit "Where is <ProperPlace>"
  const stripped = candidate.replace(/^(?:the|a|an)\s+/i, '');
  return /^[A-Z][A-Za-z0-9'’.-]*(?:\s+(?:of|the|and|at|in|on|[A-Z0-9][A-Za-z0-9'’.-]*))*$/.test(stripped);
}

/**
 * Deterministically classify a place or query into 'cn_mainland' or 'overseas'.
 * HK / MO / TW and international terms take precedence over generic CJK text.
 */
export function classifyRegionFromText(text) {
  const s = String(text ?? '').trim();
  if (!s) return 'overseas';
  for (const term of HK_MO_TW_ZH) {
    if (s.includes(term)) return 'overseas';
  }
  if (HK_MO_TW_EN_RE.test(s)) return 'overseas';
  for (const term of OVERSEAS_ZH) {
    if (s.includes(term)) return 'overseas';
  }
  if (OVERSEAS_EN_RE.test(s)) return 'overseas';
  for (const term of CN_MAINLAND_ZH) {
    if (s.includes(term)) return 'cn_mainland';
  }
  if (CN_MAINLAND_EN_RE.test(s)) return 'cn_mainland';
  if (CJK_RE.test(s)) return 'cn_mainland';
  return 'overseas';
}

/**
 * Extract a clean place query and region hint from a natural-language user prompt.
 * Returns null for non-location prompts (coding, weather, shopping without map intent, greetings).
 */
export function extractAppleMapPlaceQuery(text) {
  if (typeof text !== 'string') return null;
  const trimmed = text.trim();
  if (!trimmed || trimmed.length > 260 || trimmed.includes('```')) return null;
  if (NEGATIVE_CODE_OR_NONPLACE_RE.test(trimmed) || NEGATIVE_ZH_NONPLACE_RE.test(trimmed)) return null;

  const hasMapWord = MAP_WORD_RE.test(trimmed);
  if (WEATHER_RE.test(trimmed) && !hasMapWord) return null;
  if (SHOPPING_RE.test(trimmed) && !hasMapWord) return null;

  const zhMapPatterns = [
    /^(.+?)(?:在)?(?:哪里|哪儿|什么地方|什么位置)[，,。!！?？\s]*(?:请|帮我|麻烦)?(?:在)?(?:苹果|Apple\s*)?地图上?(?:标出来|标出|标注|显示|查看|看看|找一下|定位|展示)?[。.!！?？\s]*$/i,
    /^(?:请|帮我|麻烦)?(?:在)?(?:苹果|Apple\s*)?地图上?(?:标出来|标出|标注|显示|查看|看看|找一下|定位|搜索|搜一下|找)\s*(.+?)[。.!！?？\s]*$/i,
    /^(?:请|帮我|麻烦)?(?:查看|打开|看下|看一下|查一下|显示|搜一下|搜索)\s*(.+?)(?:的)?(?:苹果|Apple\s*)?地图[。.!！?？\s]*$/i,
  ];

  for (const re of zhMapPatterns) {
    const m = trimmed.match(re);
    if (m && m[1]) {
      const q = cleanPlaceCandidate(m[1]);
      if (q.length >= 2 && q.length <= 80 && !NEGATIVE_ZH_NONPLACE_RE.test(q) && !NEGATIVE_CODE_OR_NONPLACE_RE.test(q)) {
        return { query: q, regionHint: classifyRegionFromText(q) };
      }
    }
  }

  if (hasMapWord) {
    const zhSuffix = trimmed.match(/^(.+?)(?:在)?(?:苹果|Apple\s*)?地图(?:上的位置|位置)?[？?。.!！\s]*$/i);
    if (zhSuffix && zhSuffix[1] && !/^(?:怎么|如何|为什么|打开|查看|使用)/.test(zhSuffix[1])) {
      const q = cleanPlaceCandidate(zhSuffix[1]);
      if (q.length >= 2 && q.length <= 80 && CJK_RE.test(q)) {
        return { query: q, regionHint: classifyRegionFromText(q) };
      }
    }

    const enShow = trimmed.match(/^(?:please\s+)?(?:show|find|locate|display|pin|mark|open|view|search)\s+(.+?)\s+(?:on|in)\s+(?:the\s+)?(?:apple\s+)?maps?\b[?.!\s]*$/i);
    if (enShow && enShow[1]) {
      const q = cleanPlaceCandidate(enShow[1]);
      if (looksLikeEnglishPlace(q, true) || CJK_RE.test(q)) {
        return { query: q, regionHint: classifyRegionFromText(q) };
      }
    }

    const enMapOf = trimmed.match(/^(?:please\s+)?(?:show\s+(?:me\s+)?|open\s+)?(?:the\s+)?(?:apple\s+)?maps?\s+(?:of|for)\s+(.+?)[?.!\s]*$/i);
    if (enMapOf && enMapOf[1]) {
      const q = cleanPlaceCandidate(enMapOf[1]);
      if (looksLikeEnglishPlace(q, true) || CJK_RE.test(q)) {
        return { query: q, regionHint: classifyRegionFromText(q) };
      }
    }
  }

  const enWhere = trimmed.match(/^(?:where\s+is|where's)\s+(.+?)(?:\s+(?:on|in)\s+(?:the\s+)?(?:apple\s+)?maps?)?[?.!\s]*$/i);
  if (enWhere && enWhere[1]) {
    const q = cleanPlaceCandidate(enWhere[1]);
    if (looksLikeEnglishPlace(q, hasMapWord) || (CJK_RE.test(q) && q.length >= 2 && q.length <= 80)) {
      return { query: q, regionHint: classifyRegionFromText(q) };
    }
  }

  return null;
}

/**
 * Build canonical `map_route` card data for native Apple Maps rendering.
 */
export function buildAppleMapCardData(query, opts = {}) {
  const cleanQuery = typeof query === 'string'
    ? query.trim()
    : (query && typeof query.query === 'string' ? query.query.trim() : '');
  const region = opts.regionHint === 'cn_mainland' || opts.regionHint === 'overseas'
    ? opts.regionHint
    : classifyRegionFromText(cleanQuery);
  const hasCoords = typeof opts.lat === 'number' && Number.isFinite(opts.lat)
    && typeof opts.lng === 'number' && Number.isFinite(opts.lng);

  let mapUrl = 'https://maps.apple.com/';
  if (cleanQuery) {
    const params = new URLSearchParams({ q: cleanQuery });
    if (hasCoords) params.set('sll', `${opts.lat},${opts.lng}`);
    mapUrl = `https://maps.apple.com/?${params.toString()}`;
  } else if (hasCoords) {
    mapUrl = `https://maps.apple.com/?ll=${opts.lat},${opts.lng}`;
  }

  const resultId = typeof opts.result_id === 'string' && opts.result_id.trim()
    ? opts.result_id.trim()
    : `apple-map-${hashSlug(cleanQuery || 'place')}`;
  const routingReason = typeof opts.routing_reason === 'string' && opts.routing_reason.trim()
    ? opts.routing_reason.trim()
    : (region === 'cn_mainland' ? 'apple_maps_native_cn_mainland' : 'apple_maps_native_overseas');

  return {
    result_id: resultId,
    routed_provider: APPLE_MAPS_PROVIDER,
    provider: APPLE_MAPS_PROVIDER,
    routing_reason: routingReason,
    destination_region: region,
    auth_state: 'READY_DIRECT_URL',
    status: 'READY',
    render_mode: 'native_mapkit',
    destination: cleanQuery,
    query: cleanQuery,
    map_url: mapUrl,
    deep_link: mapUrl,
    items: [],
    route: null,
    ...(opts.country_code ? { country_code: String(opts.country_code).trim() } : {}),
    ...(opts.name ? { name: String(opts.name).trim() } : {}),
    ...(opts.address ? { address: String(opts.address).trim() } : {}),
    ...(hasCoords ? { lat: opts.lat, lng: opts.lng } : {}),
    ...(opts.session_id ? { session_id: String(opts.session_id).trim() } : {}),
  };
}

/**
 * Render the interactive Apple Maps right-panel HTML (`[data-apple-map-panel="true"]`).
 */
export function renderAppleMapRightPanelHTML(state, opts = {}) {
  const s = state && typeof state === 'object' ? state : {};
  const en = typeof opts?.lang === 'string' && opts.lang.trim().toLowerCase().startsWith('en');
  const e = escapeHTML;

  const titlePlace = String(s.name || s.query || s.destination || '').trim();
  const headerTitle = titlePlace || (en ? 'Apple Maps' : 'Apple 地图');

  const region = String(s.region || s.destination_region || '').trim();
  const regionLabel = mapRegionLabel(region, en ? 'en' : 'zh');
  const countryCode = String(s.country_code || '').trim();

  const imgDataUrl = sanitizeImageDataUrl(s.image_data_url);
  const loading = Boolean(s.loading);
  const errorMsg = String(s.error || '').trim();

  const hasCoords = typeof s.lat === 'number' && Number.isFinite(s.lat)
    && typeof s.lng === 'number' && Number.isFinite(s.lng);
  const coordsText = hasCoords ? `${s.lat.toFixed(5)}, ${s.lng.toFixed(5)}` : '';
  const spanMeters = typeof s.spanMeters === 'number' && Number.isFinite(s.spanMeters) ? s.spanMeters : 1400;
  const spanText = spanMeters >= 1000
    ? `${(spanMeters / 1000).toFixed(1)} km`
    : `${Math.round(spanMeters)} m`;
  const address = String(s.address || '').trim();

  const mapType = ['standard', 'hybrid', 'satellite'].includes(s.mapType) ? s.mapType : 'standard';
  const fallbackUrl = titlePlace
    ? `https://maps.apple.com/?${new URLSearchParams({ q: titlePlace }).toString()}`
    : 'https://maps.apple.com/';
  const externalUrl = sanitizeHttpsAppleUrl(s.map_url) || fallbackUrl;

  const statusText = loading
    ? (en ? 'Updating Apple Maps snapshot...' : '正在更新 Apple 地图视图...')
    : (errorMsg
        ? (en ? 'Apple Maps preview is unavailable.' : 'Apple 地图预览暂不可用。')
        : (!imgDataUrl ? (en ? 'Waiting for Apple Maps snapshot...' : '等待加载 Apple 地图预览...') : ''));

  const typeOptions = [
    { id: 'standard', zh: '标准', en: 'Standard' },
    { id: 'hybrid', zh: '混合', en: 'Hybrid' },
    { id: 'satellite', zh: '卫星', en: 'Satellite' },
  ];

  return (
    `<section class="gu-map-panel" data-apple-map-panel="true" data-map-panel-id="${e(s.id || '')}" data-map-type="${e(mapType)}"` +
    (titlePlace ? ` data-map-name="${e(titlePlace)}"` : '') +
    (countryCode ? ` data-map-country-code="${e(countryCode)}"` : '') +
    (region ? ` data-map-region="${e(region)}"` : '') +
    (hasCoords ? ` data-map-lat="${e(String(s.lat))}" data-map-lng="${e(String(s.lng))}"` : '') +
    ` data-span-meters="${e(String(Math.round(spanMeters)))}">` +
      `<header class="gu-map-panel-head">` +
        `<strong class="gu-map-panel-title">${e(headerTitle)}</strong>` +
        `<span class="gu-tpl-pill" data-apple-map-region-pill="true">${e([en ? 'Native Apple Maps view' : 'Apple 地图原生视图', regionLabel].filter(Boolean).join(' · '))}</span>` +
      `</header>` +
      `<div class="gu-map-panel-stage" data-apple-map-stage="true">` +
        `<img class="gu-map-panel-img" alt="${e(titlePlace || (en ? 'Apple Maps' : 'Apple 地图'))}"${imgDataUrl ? ` src="${e(imgDataUrl)}"` : ' hidden'}>` +
        `<div class="gu-map-panel-status" data-apple-map-status="true" role="status"${statusText ? '' : ' hidden'}>${e(statusText)}</div>` +
      `</div>` +
      `<div class="gu-map-panel-controls" role="group" aria-label="${e(en ? 'Map controls' : '地图交互控制')}">` +
        `<div class="gu-map-panel-ctrl-row">` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-zoom="in" aria-label="${e(en ? 'Zoom in' : '放大')}">+</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-zoom="out" aria-label="${e(en ? 'Zoom out' : '缩小')}">−</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-pan="n" aria-label="${e(en ? 'Pan north' : '向北平移')}">↑</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-pan="s" aria-label="${e(en ? 'Pan south' : '向南平移')}">↓</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-pan="w" aria-label="${e(en ? 'Pan west' : '向西平移')}">←</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-pan="e" aria-label="${e(en ? 'Pan east' : '向东平移')}">→</button>` +
          `<button type="button" class="gu-tpl-btn" data-apple-map-pan="reset">${e(en ? 'Center' : '居中')}</button>` +
        `</div>` +
        `<div class="gu-map-panel-ctrl-row" role="group" aria-label="${e(en ? 'Map style' : '地图图层')}">` +
          typeOptions.map(opt =>
            `<button type="button" class="gu-tpl-btn" data-apple-map-type="${opt.id}" aria-pressed="${mapType === opt.id ? 'true' : 'false'}">${e(en ? opt.en : opt.zh)}</button>`
          ).join('') +
        `</div>` +
      `</div>` +
      `<div class="gu-map-panel-meta" data-apple-map-meta="true">` +
        (address ? `<div class="gu-map-panel-meta-row"><span>${e(en ? 'Address' : '地址')}</span><span>${e(address)}</span></div>` : '') +
        (coordsText ? `<div class="gu-map-panel-meta-row"><span>${e(en ? 'Coordinates' : '经纬度')}</span><code>${e(coordsText)}</code></div>` : '') +
        `<div class="gu-map-panel-meta-row"><span>${e(en ? 'Span' : '视野跨度')}</span><code>${e(spanText)}</code></div>` +
      `</div>` +
      `<footer class="gu-map-panel-foot">` +
        `<a class="gu-tpl-btn" href="${e(externalUrl)}" target="_blank" rel="noopener noreferrer" data-apple-map-external="true">${e(en ? 'Open in Apple Maps' : '在 Apple 地图中打开')}</a>` +
      `</footer>` +
    `</section>`
  );
}
