"""HTML page image & caption extraction with noise/icon/logo/avatar filtering.

Parses `<figure>/<figcaption>`, `<picture>/<source>`, `<img>` (`src`, `srcset`
highest-width public candidate, `alt`, `width`/`height`, lazy-load `data-src` /
`data-srcset`), and gallery containers while filtering OG/site logos, avatars,
1x1 tracking pixels, and decorative UI icons. Never downloads or decodes image
bytes (`visual_verified=False`).
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

from adapters.capability_contracts import CapabilityResult
from ..evidence import normalized_text
from ._common import (
    authorization_error,
    cancelled,
    failure,
    positive_budget,
    public_scope,
    retrieved_now,
    timeout_budget,
)
from .image_base import (
    canonical_public_image_url,
    clean_license,
    normalize_image_candidate,
    parse_dimensions,
)

MAX_HTML_CHARS = 2_000_000
DEFAULT_PAGE_IMAGE_LIMIT = 50

_VOID_TAGS = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
))

_NOISE_TAGS = frozenset((
    "head", "script", "style", "noscript", "template",
    "svg", "nav", "footer", "button", "form",
))

_HEADING_TAGS = frozenset(("h1", "h2", "h3", "h4"))

_SITE_CHROME_RE = re.compile(
    r"(?:^|[-_\s])(?:site-header|global-header|main-header|navbar|topbar|masthead"
    r"|cookie-banner|breadcrumb|breadcrumbs|pagination|share-bar|social-links"
    r"|comment-list|comments-area|author-bio|related-posts)(?:$|[-_\s])",
    re.IGNORECASE,
)

_GALLERY_CONTAINER_RE = re.compile(
    r"(?:^|[-_\s])(?:gallery|image-gallery|photo-gallery|wp-block-gallery"
    r"|carousel|slider|swiper|swiper-wrapper|lightbox|album|photogrid|photo-grid"
    r"|image-grid|media-grid|slideshow|figure-grid|room-gallery|campus-gallery)(?:$|[-_\s\d])",
    re.IGNORECASE,
)

_GALLERY_ITEM_RE = re.compile(
    r"(?:^|[-_\s])(?:gallery-item|blocks-gallery-item|slide|swiper-slide"
    r"|carousel-item|photo-item|media-item|album-item|grid-item)(?:$|[-_\s\d])",
    re.IGNORECASE,
)

_CAPTION_CLASS_RE = re.compile(
    r"(?:^|[-_\s])(?:figcaption|caption|gallery-caption|photo-caption"
    r"|image-caption|slide-caption|wp-element-caption|media-caption)(?:$|[-_\s])",
    re.IGNORECASE,
)

_LOGO_RE = re.compile(
    r"(?:^|[/._\s-])(?:site[-_]?logo|brand[-_]?logo|header[-_]?logo|footer[-_]?logo"
    r"|nav[-_]?logo|navbar[-_]?brand|logo(?:type|mark)?|wordmark|favicon"
    r"|apple[-_]?touch[-_]?icon|og[-_]?logo|og[-_]?default|default[-_]?og"
    r"|og[-_]?image|og[-_]?banner|og[-_]?card|social[-_]?share[-_]?image"
    r"|site[-_]?icon|brand[-_]?mark)(?:$|[/._\s\d-])",
    re.IGNORECASE,
)

_AVATAR_RE = re.compile(
    r"(?:^|[/._\s-])(?:avatar|avatars|gravatar|user[-_]?pic|userpic"
    r"|profile[-_]?pic|profile[-_]?photo|profile[-_]?image|author[-_]?photo"
    r"|author[-_]?image|author[-_]?avatar|member[-_]?avatar|comment[-_]?avatar)(?:$|[/._\s\d-])",
    re.IGNORECASE,
)

_AVATAR_HOSTS = frozenset((
    "avatars.githubusercontent.com",
    "secure.gravatar.com",
    "www.gravatar.com",
    "gravatar.com",
))

_TRACKER_PIXEL_RE = re.compile(
    r"(?:^|[/._\s-])(?:1x1|tracking[-_]?pixel|pixel[-_]?tracker|spacer"
    r"|beacon|adserver|doubleclick|statcounter|pixel\.wp\.com|bat\.bing\.com)(?:$|[/._\s\d-])"
    r"|(?:^|/)(?:pixel|blank|clear|transparent)\.(?:gif|png|webp)(?:$|[?#])",
    re.IGNORECASE,
)

_DECORATIVE_ICON_PATH_RE = re.compile(
    r"(?:^|/)(?:icons?|ui[-_]?icons?|sprites?|emojis?)(?:/|$)"
    r"|(?:^|[/._-])(?:ui[-_]?icon|btn[-_]?icon|nav[-_]?icon|menu[-_]?icon"
    r"|social[-_]?icon|share[-_]?icon|search[-_]?icon|close[-_]?icon|badge[-_]?icon"
    r"|loading[-_]?(?:spinner|icon)|spinner|chevron|caret|hamburger|star[-_]?rating)(?:$|[/._\d-])",
    re.IGNORECASE,
)

_DECORATIVE_ICON_ATTR_RE = re.compile(
    r"(?:^|[\s_-])(?:icon|icons|ui-icon|btn-icon|nav-icon|menu-icon"
    r"|social-icon|share-icon|search-icon|close-icon|badge-icon|sprite|sprites"
    r"|emoji|smiley|spinner|loading-spinner|chevron|caret|hamburger|close-btn"
    r"|star-rating|bullet)(?:$|[\s_-])",
    re.IGNORECASE,
)

_DIAGRAM_HINT_RE = re.compile(
    r"(?:\b(?:diagram|chart|architecture|schematic|floor\s*plan|floorplan"
    r"|flowchart|graph|plot|map|topology|pipeline|workflow)\b"
    r"|示意图|架构图|流程图|平面图|户型图|结构图|图表)",
    re.IGNORECASE,
)

_RASTER_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|avif)(?:$|[?#])", re.IGNORECASE)
_STYLE_DIM_RE = re.compile(r"(?:^|;)\s*(width|height)\s*:\s*(\d+(?:\.\d+)?)\s*px\b", re.IGNORECASE)
_DESCRIPTOR_RE = re.compile(r"^(\d+(?:\.\d+)?)([wx])$", re.IGNORECASE)


def _resolve_public_url(raw_url: object, base_url: str, domains: Sequence[str] = ()) -> str | None:
    if not isinstance(raw_url, str):
        return None
    val = raw_url.strip()
    if not val or len(val) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in val):
        return None
    low = val.lower()
    if low.startswith(("data:", "blob:", "javascript:", "about:", "file:", "cid:", "mailto:", "#")):
        return None
    joined = urljoin(base_url, val)
    return canonical_public_image_url(joined, domains)


def parse_srcset(
    srcset: object,
    base_url: str,
    domains: Sequence[str] = (),
) -> list[dict]:
    """Parse HTML5 `srcset`, preserving commas inside URLs (e.g. Cloudinary `w_800,c_fill`).

    Returns public candidates sorted descending by `(has_width, width, density, index)`
    so index 0 is the highest-width public HTTP(S) URL.
    """
    if not isinstance(srcset, str) or not srcset.strip():
        return []
    s = srcset
    n = len(s)
    pos = 0
    parsed_items: list[dict] = []
    seq = 0

    while pos < n:
        while pos < n and (s[pos].isspace() or s[pos] == ","):
            pos += 1
        if pos >= n:
            break
        url_start = pos
        while pos < n and not s[pos].isspace():
            pos += 1
        raw_url = s[url_start:pos]
        descriptor_str = ""
        if raw_url.endswith(","):
            raw_url = raw_url[:-1]
        else:
            while pos < n and s[pos].isspace():
                pos += 1
            desc_start = pos
            while pos < n and s[pos] != ",":
                pos += 1
            descriptor_str = s[desc_start:pos].strip()
            if pos < n and s[pos] == ",":
                pos += 1

        resolved = _resolve_public_url(raw_url, base_url, domains)
        if not resolved:
            continue

        width_val: int | None = None
        density_val: float = 1.0
        valid_desc = True
        if descriptor_str:
            tokens = descriptor_str.split()
            if len(tokens) > 1:
                valid_desc = False
            elif tokens:
                m = _DESCRIPTOR_RE.match(tokens[0])
                if not m:
                    valid_desc = False
                else:
                    num = float(m.group(1))
                    unit = m.group(2).lower()
                    if num <= 0:
                        valid_desc = False
                    elif unit == "w":
                        if not num.is_integer() or int(num) > 65535:
                            valid_desc = False
                        else:
                            width_val = int(num)
                    else:
                        density_val = num
        if not valid_desc:
            continue

        seq += 1
        parsed_items.append({
            "url": resolved,
            "width": width_val,
            "density": density_val,
            "seq": seq,
        })

    parsed_items.sort(
        key=lambda item: (
            1 if item["width"] is not None else 0,
            item["width"] or 0,
            item["density"],
            item["seq"],
        ),
        reverse=True,
    )
    return parsed_items


def _inline_style_dims(style: str) -> tuple[int | None, int | None]:
    if not style:
        return None, None
    w: int | None = None
    h: int | None = None
    for match in _STYLE_DIM_RE.finditer(style):
        prop = match.group(1).lower()
        val = int(float(match.group(2)))
        if prop == "width":
            w = val
        else:
            h = val
    return w, h


def _is_hidden_style(style: str) -> bool:
    if not style:
        return False
    compact = re.sub(r"\s+", "", style).lower()
    return (
        "display:none" in compact
        or "visibility:hidden" in compact
        or bool(re.search(r"(?:^|;)opacity:0(?:$|;)", compact))
    )


def _is_filtered_image(
    *,
    image_url: str,
    alt: str,
    title: str,
    caption: str,
    attr_tokens: str,
    role: str,
    width: int | None,
    height: int | None,
    style_w: int | None,
    style_h: int | None,
    in_figure: bool,
    in_gallery: bool,
) -> bool:
    """Return True if image is an OG/site logo, avatar, 1x1 tracker, or decorative UI icon."""
    eff_w = style_w if style_w is not None else width
    eff_h = style_h if style_h is not None else height

    # 1x1 pixels, zero-sized hidden images, tiny icons/badges (< 36px on either known side, or both < 64px).
    if eff_w is not None and eff_w <= 35:
        return True
    if eff_h is not None and eff_h <= 35:
        return True
    if eff_w is not None and eff_h is not None and eff_w < 64 and eff_h < 64:
        return True
    if eff_w is not None and eff_h is not None and (eff_w <= 2 or eff_h <= 2):
        return True

    parsed = urlsplit(image_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    path_lower = (parsed.path or "").lower()

    if host in _AVATAR_HOSTS or path_lower.endswith(".ico"):
        return True
    if "/facebook.com/tr" in image_url.lower():
        return True

    probe = " ".join(filter(None, (path_lower, attr_tokens, alt, title)))
    if _TRACKER_PIXEL_RE.search(path_lower) or _TRACKER_PIXEL_RE.search(attr_tokens):
        return True
    if _AVATAR_RE.search(probe):
        return True
    if _LOGO_RE.search(path_lower) or _LOGO_RE.search(attr_tokens):
        return True
    if _LOGO_RE.search(alt) and not in_figure and not caption:
        return True
    if _DECORATIVE_ICON_PATH_RE.search(path_lower) or _DECORATIVE_ICON_ATTR_RE.search(attr_tokens):
        return True

    # Standalone SVG without figure caption or explicit diagram/chart semantics is normally UI chrome.
    if path_lower.endswith(".svg"):
        diagram_context = " ".join(filter(None, (caption, alt, title, path_lower)))
        if not (caption or _DIAGRAM_HINT_RE.search(diagram_context)):
            return True

    # WAI-ARIA decorative image (`role="presentation"` / `role="none"` or empty alt outside figure/gallery).
    if role in ("presentation", "none") and not caption:
        return True
    if not alt and not caption and not in_figure and not in_gallery:
        if eff_w is not None and eff_w < 120:
            return True
        if eff_h is not None and eff_h < 120:
            return True

    return False


class _PageImageParser(HTMLParser):
    """Single-pass bounded DOM parser extracting content images & structural context."""

    def __init__(self, base_url: str, domains: Sequence[str]):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.domains = tuple(domains)
        self.stack: list[dict] = []
        self.in_head_title = False
        self.page_title_parts: list[str] = []
        self.current_heading_parts: list[str] | None = None
        self.current_heading_depth: int | None = None
        self.latest_heading: str = ""
        self.figures: list[dict] = []
        self.pictures: list[dict] = []
        self.galleries: list[dict] = []
        self.gallery_items: list[dict] = []
        self.raw_records: list[dict] = []

    def _is_skip(self) -> bool:
        return bool(self.stack and self.stack[-1]["skip"])

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs if isinstance(k, str)}

        if tag == "title" and any(n["tag"] == "head" for n in self.stack):
            self.in_head_title = True

        style = attr.get("style", "")
        classes = attr.get("class", "")
        elem_id = attr.get("id", "")
        role = attr.get("role", "").strip().lower()
        class_id = f"{classes} {elem_id}".strip()

        hidden = (
            "hidden" in attr
            or attr.get("aria-hidden", "").strip().lower() == "true"
            or _is_hidden_style(style)
        )
        site_header = tag == "header" and (
            role == "banner"
            or bool(_SITE_CHROME_RE.search(class_id))
            or not any(n["tag"] in ("article", "main", "section") for n in self.stack)
        )
        chrome_block = bool(class_id and _SITE_CHROME_RE.search(class_id)) and tag in (
            "div", "section", "aside", "header", "ul",
        )
        parent_skip = self._is_skip()
        skip = parent_skip or hidden or tag in _NOISE_TAGS or site_header or chrome_block

        depth = len(self.stack) + 1

        if not skip:
            if tag in _HEADING_TAGS and self.current_heading_parts is None:
                self.current_heading_parts = []
                self.current_heading_depth = depth

            if tag == "figure":
                fig = {
                    "depth": depth,
                    "caption_parts": [],
                    "in_figcaption": 0,
                    "license": clean_license(attr.get("data-license")),
                    "records": [],
                }
                self.figures.append(fig)

            if tag == "figcaption" and self.figures:
                self.figures[-1]["in_figcaption"] += 1

            if tag == "a" and self.figures:
                rel_tokens = set(attr.get("rel", "").lower().split())
                if "license" in rel_tokens or attr.get("itemprop", "").lower() == "license":
                    lic_href = attr.get("href", "").strip()
                    lic_title = attr.get("title", "").strip()
                    self.figures[-1]["license_parts"] = []
                    self.figures[-1]["license_depth"] = depth
                    if lic_title:
                        self.figures[-1]["license"] = clean_license(lic_title)
                    elif lic_href and public_url_or_none(lic_href, self.base_url):
                        self.figures[-1]["license_href"] = _resolve_public_url(lic_href, self.base_url)

            if class_id and _GALLERY_CONTAINER_RE.search(class_id) and tag not in _VOID_TAGS:
                self.galleries.append({
                    "depth": depth,
                    "heading": self.latest_heading,
                    "title": attr.get("aria-label") or attr.get("data-title") or "",
                })

            if self.galleries and tag not in _VOID_TAGS:
                is_item = (
                    (tag in ("li", "figure") and len(self.stack) >= self.galleries[-1]["depth"])
                    or bool(class_id and _GALLERY_ITEM_RE.search(class_id))
                )
                if is_item and (not self.gallery_items or self.gallery_items[-1]["depth"] < depth):
                    self.gallery_items.append({
                        "depth": depth,
                        "caption_parts": [],
                        "in_caption": 0,
                        "data_caption": attr.get("data-caption") or attr.get("data-title") or "",
                    })

            if (
                self.gallery_items
                and tag not in _VOID_TAGS
                and tag != "figcaption"
                and class_id
                and _CAPTION_CLASS_RE.search(class_id)
            ):
                self.gallery_items[-1]["in_caption"] += 1

            if tag == "picture":
                self.pictures.append({"depth": depth, "sources": []})

            if tag == "source" and self.pictures:
                src_type = attr.get("type", "").split(";")[0].strip().lower()
                if src_type != "image/svg+xml":
                    raw_srcset = attr.get("srcset") or attr.get("data-srcset") or ""
                    if raw_srcset:
                        self.pictures[-1]["sources"].extend(
                            parse_srcset(raw_srcset, self.base_url, self.domains)
                        )

            if tag == "img":
                self._handle_img(attr)

        if tag not in _VOID_TAGS:
            self.stack.append({
                "tag": tag,
                "depth": depth,
                "skip": skip,
                "attr": attr,
                "class_id": class_id,
            })

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self.in_head_title = False
        if tag in _VOID_TAGS:
            return
        idx = next(
            (i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i]["tag"] == tag),
            None,
        )
        if idx is None:
            return
        closed = self.stack[idx:]
        min_closed_depth = closed[0]["depth"]

        if self.current_heading_depth is not None and self.current_heading_depth >= min_closed_depth:
            heading_txt = normalized_text("".join(self.current_heading_parts or []))
            if heading_txt:
                self.latest_heading = heading_txt[:300]
            self.current_heading_parts = None
            self.current_heading_depth = None

        for node in reversed(closed):
            d = node["depth"]
            if self.figures and node["tag"] == "figcaption" and d > self.figures[-1]["depth"]:
                self.figures[-1]["in_figcaption"] = max(0, self.figures[-1]["in_figcaption"] - 1)
            if self.figures and self.figures[-1].get("license_depth") == d:
                lic_txt = normalized_text("".join(self.figures[-1].pop("license_parts", [])))
                self.figures[-1].pop("license_depth", None)
                explicit_lic = clean_license(lic_txt) or clean_license(self.figures[-1].pop("license_href", None))
                if explicit_lic:
                    self.figures[-1]["license"] = explicit_lic
            if (
                self.gallery_items
                and d > self.gallery_items[-1]["depth"]
                and node["class_id"]
                and _CAPTION_CLASS_RE.search(node["class_id"])
                and node["tag"] != "figcaption"
            ):
                self.gallery_items[-1]["in_caption"] = max(0, self.gallery_items[-1]["in_caption"] - 1)
            if self.pictures and self.pictures[-1]["depth"] == d:
                self.pictures.pop()
            if self.gallery_items and self.gallery_items[-1]["depth"] == d:
                g_item = self.gallery_items.pop()
                item_cap = normalized_text("".join(g_item["caption_parts"])) or normalized_text(g_item["data_caption"])
                if item_cap:
                    for rec in self.raw_records:
                        if rec.get("gallery_item_id") == id(g_item) and not rec.get("caption"):
                            rec["caption"] = item_cap[:1000]
            if self.galleries and self.galleries[-1]["depth"] == d:
                self.galleries.pop()
            if self.figures and self.figures[-1]["depth"] == d:
                fig = self.figures.pop()
                fig_cap = normalized_text("".join(fig["caption_parts"]))
                fig_lic = fig.get("license")
                for rec in fig["records"]:
                    if fig_cap:
                        rec["caption"] = fig_cap[:1000]
                    if fig_lic and not rec.get("license"):
                        rec["license"] = fig_lic

        del self.stack[idx:]

    def handle_data(self, data: str) -> None:
        if self.in_head_title and len(self.page_title_parts) < 32:
            self.page_title_parts.append(data)
        if self._is_skip():
            return
        if self.current_heading_parts is not None:
            self.current_heading_parts.append(data)
        if self.figures:
            fig = self.figures[-1]
            if fig["in_figcaption"] > 0:
                fig["caption_parts"].append(data)
            if "license_parts" in fig:
                fig["license_parts"].append(data)
        if self.gallery_items and self.gallery_items[-1]["in_caption"] > 0:
            self.gallery_items[-1]["caption_parts"].append(data)

    def _enclosing_anchor_image(self) -> str | None:
        if not (self.figures or self.galleries):
            return None
        min_depth = max(
            self.figures[-1]["depth"] if self.figures else 0,
            self.galleries[-1]["depth"] if self.galleries else 0,
        )
        for node in reversed(self.stack):
            if node["depth"] < min_depth:
                break
            if node["tag"] == "a":
                href = node["attr"].get("href", "").strip()
                if href and _RASTER_EXT_RE.search(href):
                    resolved = _resolve_public_url(href, self.base_url, self.domains)
                    if resolved:
                        return resolved
        return None

    def _handle_img(self, attr: dict[str, str]) -> None:
        if len(self.raw_records) >= 300:
            return
        srcset_candidates: list[dict] = []
        if self.pictures and self.pictures[-1]["sources"]:
            srcset_candidates.extend(self.pictures[-1]["sources"])
        raw_srcset = attr.get("srcset") or attr.get("data-srcset") or attr.get("data-lazy-srcset") or ""
        if raw_srcset:
            srcset_candidates.extend(parse_srcset(raw_srcset, self.base_url, self.domains))
        if len(srcset_candidates) > 1:
            srcset_candidates.sort(
                key=lambda item: (
                    1 if item["width"] is not None else 0,
                    item["width"] or 0,
                    item["density"],
                    item["seq"],
                ),
                reverse=True,
            )

        direct_url: str | None = None
        for key in ("data-full-url", "data-full-src", "data-original", "data-src", "data-lazy-src", "src"):
            val = attr.get(key, "")
            if val:
                resolved = _resolve_public_url(val, self.base_url, self.domains)
                if resolved:
                    direct_url = resolved
                    break

        anchor_img_url = self._enclosing_anchor_image()

        primary_url: str | None = None
        thumb_url: str | None = None
        srcset_best_w: int | None = None

        if srcset_candidates:
            primary_url = srcset_candidates[0]["url"]
            srcset_best_w = srcset_candidates[0]["width"]
            # Pick a smaller distinct preview URL as thumbnail when available.
            for cand in reversed(srcset_candidates[1:]):
                if cand["url"] != primary_url:
                    thumb_url = cand["url"]
                    break
            if thumb_url is None and direct_url and direct_url != primary_url:
                thumb_url = direct_url
        elif direct_url:
            primary_url = direct_url

        if anchor_img_url and anchor_img_url != primary_url:
            thumb_url = primary_url
            primary_url = anchor_img_url
            srcset_best_w = None

        if not primary_url:
            return

        attr_w, attr_h = parse_dimensions(attr.get("width"), attr.get("height"))
        style_w, style_h = _inline_style_dims(attr.get("style", ""))
        final_w = attr_w
        final_h = attr_h
        if srcset_best_w is not None and (final_w is None or srcset_best_w > final_w):
            if final_w and final_h and final_w > 35:
                final_h = max(1, round(final_h * (srcset_best_w / final_w)))
            final_w = srcset_best_w

        ancestor_tokens = " ".join(
            node["class_id"] for node in self.stack[-3:] if node.get("class_id")
        )
        img_tokens = " ".join(
            filter(
                None,
                (
                    attr.get("class", ""),
                    attr.get("id", ""),
                    attr.get("itemprop", ""),
                    ancestor_tokens,
                ),
            )
        )

        record = {
            "image_url": primary_url,
            "thumbnail_url": thumb_url,
            "alt": attr.get("alt", ""),
            "img_title": attr.get("title", ""),
            "caption": attr.get("data-caption", ""),
            "entity_hint": self.latest_heading or (self.galleries[-1]["title"] if self.galleries else ""),
            "width": final_w,
            "height": final_h,
            "style_w": style_w,
            "style_h": style_h,
            "attr_tokens": img_tokens,
            "role": attr.get("role", "").strip().lower(),
            "in_figure": bool(self.figures),
            "in_gallery": bool(self.galleries),
            "gallery_item_id": id(self.gallery_items[-1]) if self.gallery_items else None,
            "license": clean_license(attr.get("data-license")),
        }
        self.raw_records.append(record)
        if self.figures:
            self.figures[-1]["records"].append(record)

    def finish(self) -> None:
        """Flush any unclosed <figure> or gallery-item scopes at EOF."""
        self.close()
        while self.gallery_items:
            g_item = self.gallery_items.pop()
            item_cap = normalized_text("".join(g_item["caption_parts"])) or normalized_text(g_item["data_caption"])
            if item_cap:
                for rec in self.raw_records:
                    if rec.get("gallery_item_id") == id(g_item) and not rec.get("caption"):
                        rec["caption"] = item_cap[:1000]
        while self.figures:
            fig = self.figures.pop()
            fig_cap = normalized_text("".join(fig["caption_parts"]))
            fig_lic = fig.get("license")
            for rec in fig["records"]:
                if fig_cap and not rec.get("caption"):
                    rec["caption"] = fig_cap[:1000]
                if fig_lic and not rec.get("license"):
                    rec["license"] = fig_lic


def public_url_or_none(raw_href: str, base_url: str) -> str | None:
    return _resolve_public_url(raw_href, base_url)


def extract_page_images(
    html: str,
    page_url: str,
    *,
    query: str = "",
    domains: Sequence[str] = (),
    max_results: int = DEFAULT_PAGE_IMAGE_LIMIT,
    retrieved_at: str | None = None,
) -> list[dict]:
    """Extract normalized `ImageCandidate` dicts from a public HTML document.

    Extracts `<figure>/<figcaption>`, `<picture>/<source>`, `<img>` (`src`,
    `srcset` highest-width public URL, lazy-load `data-src`/`data-srcset`), and
    gallery containers while filtering OG/site logos, avatars, 1x1 pixels, and
    decorative UI icons.
    """
    if not isinstance(html, str) or not html.strip():
        return []
    if type(max_results) is not int or max_results <= 0:
        return []
    canon_page_url = canonical_public_image_url(page_url, domains)
    if not canon_page_url:
        return []

    bounded_html = html[:MAX_HTML_CHARS]
    parser = _PageImageParser(canon_page_url, domains)
    parser.feed(bounded_html)
    parser.finish()

    page_title = normalized_text("".join(parser.page_title_parts))[:300]
    stamp = retrieved_at or retrieved_now()

    by_url: dict[str, dict] = {}
    ordered_urls: list[str] = []

    for rec in parser.raw_records:
        if _is_filtered_image(
            image_url=rec["image_url"],
            alt=rec["alt"],
            title=rec["img_title"],
            caption=rec["caption"],
            attr_tokens=rec["attr_tokens"],
            role=rec["role"],
            width=rec["width"],
            height=rec["height"],
            style_w=rec["style_w"],
            style_h=rec["style_h"],
            in_figure=rec["in_figure"],
            in_gallery=rec["in_gallery"],
        ):
            continue

        chosen_title = (
            normalized_text(rec["img_title"])
            or normalized_text(rec["entity_hint"])
            or page_title
        )
        candidate = normalize_image_candidate(
            image_url=rec["image_url"],
            source_url=canon_page_url,
            thumbnail_url=rec["thumbnail_url"],
            title=chosen_title,
            caption=rec["caption"],
            alt=rec["alt"],
            entity_hint=rec["entity_hint"] or None,
            width=rec["width"],
            height=rec["height"],
            license=rec["license"],
            provider="page_extract",
            engine=None,
            provider_rank=len(ordered_urls) + 1,
            query=query if isinstance(query, str) else "",
            retrieved_at=stamp,
            domains=domains,
            allow_visual_verified=False,
        )
        if candidate is None:
            continue

        img_key = candidate["image_url"]
        if img_key in by_url:
            existing = by_url[img_key]
            for field in ("caption", "alt", "title", "entity_hint", "visual_category", "license", "thumbnail_url"):
                if not existing.get(field) and candidate.get(field):
                    existing[field] = candidate[field]
            for dim_field in ("width", "height"):
                if existing.get(dim_field) is None and candidate.get(dim_field) is not None:
                    existing[dim_field] = candidate[dim_field]
            continue

        by_url[img_key] = candidate
        ordered_urls.append(img_key)
        if len(ordered_urls) >= min(max_results, 100):
            break

    results: list[dict] = []
    for idx, img_key in enumerate(ordered_urls, 1):
        cand = by_url[img_key]
        cand["provider_rank"] = idx
        for occ in cand["occurrences"]:
            occ["provider_rank"] = idx
        results.append(cand)
    return results


class PageImageProvider:
    """Optional `ImageSearchProvider` extracting images from authorized page snapshots."""

    name = "page_extract"

    def __init__(self, pages: Sequence[Mapping] | None = None, *, fetch_port=None, urls: Sequence[str] = (), host_ctx: Mapping | None = None):
        self._pages = tuple(pages) if pages is not None else None
        self._fetch_port = fetch_port
        self._urls = tuple(urls)
        self._host_ctx = dict(host_ctx) if isinstance(host_ctx, Mapping) else None

    async def search_images(
        self,
        query: str,
        *,
        scope,
        budget,
        cancel=None,
    ) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, "cancelled", "partial")
        try:
            if not isinstance(query, str) or any(ord(c) < 32 or ord(c) == 127 for c in query):
                raise ValueError("invalid_query")
            domains = public_scope(scope)
            if not isinstance(budget, Mapping):
                raise ValueError("invalid_budget")
            maximum = (
                positive_budget(budget, "max_results", 100)
                if "max_results" in budget
                else DEFAULT_PAGE_IMAGE_LIMIT
            )
            timeout = timeout_budget(budget) if "timeout_s" in budget else 10.0
        except (ValueError, TypeError, KeyError):
            return failure(self.name, "invalid_request_or_budget")

        if self._pages is None and (self._fetch_port is None or not self._urls or self._host_ctx is None):
            return failure(self.name, "page_sources_unconfigured", "unavailable")

        candidates: list[dict] = []
        gaps: list[dict] = []
        stamp = retrieved_now()

        if self._pages is not None:
            for page in self._pages:
                if cancelled(cancel):
                    gaps.append({"provider": self.name, "code": "cancelled"})
                    break
                if not isinstance(page, Mapping):
                    gaps.append({"provider": self.name, "code": "invalid_page_snapshot"})
                    continue
                p_url = page.get("url") or page.get("page_url")
                p_html = page.get("html") or page.get("body")
                if isinstance(p_html, bytes):
                    try:
                        p_html = p_html.decode("utf-8-sig")
                    except UnicodeError:
                        gaps.append({"provider": self.name, "code": "decode_failed"})
                        continue
                extracted = extract_page_images(
                    p_html if isinstance(p_html, str) else "",
                    p_url if isinstance(p_url, str) else "",
                    query=query,
                    domains=domains,
                    max_results=max(1, maximum - len(candidates)),
                    retrieved_at=stamp,
                )
                candidates.extend(extracted)
                if len(candidates) >= maximum:
                    break
        else:
            for target_url in self._urls:
                if cancelled(cancel):
                    gaps.append({"provider": self.name, "code": "cancelled"})
                    break
                canon_target = canonical_public_image_url(target_url, domains)
                if not canon_target:
                    gaps.append({"provider": self.name, "code": "unsafe_url"})
                    continue
                try:
                    resp = await asyncio.wait_for(
                        self._fetch_port.fetch(canon_target, host_ctx=self._host_ctx, budget=dict(budget)),
                        timeout,
                    )
                    status = resp.get("status_code") if isinstance(resp, Mapping) else None
                    if status in (401, 403):
                        gaps.append({"provider": self.name, "code": "needs_authorization"})
                        continue
                    if type(status) is not int or not 200 <= status < 300:
                        gaps.append({"provider": self.name, "code": "fetch_failed"})
                        continue
                    final_url = resp.get("final_url", canon_target)
                    redirects = resp.get("redirect_chain", ())
                    if not isinstance(redirects, (list, tuple)) or any(
                        not canonical_public_image_url(u, domains) for u in (*redirects, final_url)
                    ):
                        gaps.append({"provider": self.name, "code": "unsafe_redirect"})
                        continue
                    body = resp.get("body")
                    if not isinstance(body, bytes):
                        gaps.append({"provider": self.name, "code": "invalid_snapshot"})
                        continue
                    mime = str(resp.get("mime", "")).split(";")[0].strip().lower()
                    if mime not in ("text/html", "application/xhtml+xml"):
                        gaps.append({"provider": self.name, "code": "unsupported_mime"})
                        continue
                    decoded = body.decode("utf-8-sig")
                    extracted = extract_page_images(
                        decoded,
                        final_url,
                        query=query,
                        domains=domains,
                        max_results=max(1, maximum - len(candidates)),
                        retrieved_at=stamp,
                    )
                    candidates.extend(extracted)
                    if len(candidates) >= maximum:
                        break
                except asyncio.CancelledError:
                    raise
                except TimeoutError:
                    gaps.append({"provider": self.name, "code": "timeout"})
                except Exception as error:
                    code = "needs_authorization" if authorization_error(error) else "fetch_or_parse_failed"
                    gaps.append({"provider": self.name, "code": code})

        for rank, cand in enumerate(candidates, 1):
            cand["provider_rank"] = rank
            for occ in cand["occurrences"]:
                occ["provider_rank"] = rank

        if not candidates and not gaps:
            return CapabilityResult("empty", None, (), (), (), None)
        if not candidates:
            status_out = "partial" if cancelled(cancel) else "unavailable"
            return CapabilityResult(status_out, None, (), tuple(gaps), (), None)
        return CapabilityResult(
            "partial" if gaps else "ok",
            {"candidates": candidates, "body_read": False, "visual_verified": False},
            (),
            tuple(gaps),
            (),
            None,
        )
