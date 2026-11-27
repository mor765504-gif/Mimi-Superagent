from typing import Protocol, runtime_checkable
from adapters.capability_contracts import CapabilityResult

from .image_base import (
    IMAGE_CANDIDATE_FIELDS,
    OCCURRENCE_FIELDS,
    VISUAL_CATEGORIES,
    ImageSearchProvider,
    ImageSearchService,
    canonical_public_image_url,
    canonicalize_engine,
    clean_license,
    discover_images,
    infer_visual_category,
    normalize_image_candidate,
    parse_dimensions,
    project_image_candidates,
)
from .page_images import PageImageProvider, extract_page_images, parse_srcset
from .searxng_images import (
    SUPPORTED_IMAGE_ENGINES,
    SearXNGImageProvider,
    SearXNGNativeHTTP,
    normalize_searxng_endpoint,
    select_searxng_engines,
)


@runtime_checkable
class SearchProvider(Protocol):
    name: str

    async def search(self, query, scope, freshness, budget, *, cancel) -> CapabilityResult: ...


__all__ = [
    "SearchProvider",
    "ImageSearchProvider",
    "ImageSearchService",
    "SearXNGImageProvider",
    "SearXNGNativeHTTP",
    "PageImageProvider",
    "IMAGE_CANDIDATE_FIELDS",
    "OCCURRENCE_FIELDS",
    "VISUAL_CATEGORIES",
    "SUPPORTED_IMAGE_ENGINES",
    "canonical_public_image_url",
    "canonicalize_engine",
    "clean_license",
    "discover_images",
    "extract_page_images",
    "infer_visual_category",
    "normalize_image_candidate",
    "normalize_searxng_endpoint",
    "parse_dimensions",
    "parse_srcset",
    "project_image_candidates",
    "select_searxng_engines",
]
