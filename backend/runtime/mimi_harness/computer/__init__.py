"""P1-B Computer Use & On-Demand Web Runtime for Mimi Unified Harness.

Components:
- Three-tier Web Runtime: Tier 1 Scrapy/HTTP -> optional Tier 2 Lightpanda -> on-demand Tier 3 Chromium/Playwright.
- MIT Cua Driver Desktop Adapter (Linux X11/XWayland + AT-SPI 2) & XFCE/TigerVNC/noVNC takeover lock.
- Lightweight One-Shot Profile Importer (per-site authorized Cookie/LocalStorage/IndexedDB transfer).
"""
from __future__ import annotations

from .cua_desktop import (
    CuaDesktopAdapter,
    DesktopActionResult,
    VncTakeoverSession,
    render_linux_desktop_dockerfile,
)
from .profile_importer import (
    BrowserStateBundle,
    EncryptedTransferEnvelope,
    ProfileImporter,
)
from .tools import mount_computer_tools
from .web_runtime import (
    LightpandaAdapter,
    PlaywrightChromiumManager,
    WebBrowseResult,
    WebRuntime,
)

__all__ = [
    "BrowserStateBundle",
    "CuaDesktopAdapter",
    "DesktopActionResult",
    "EncryptedTransferEnvelope",
    "LightpandaAdapter",
    "PlaywrightChromiumManager",
    "ProfileImporter",
    "VncTakeoverSession",
    "WebBrowseResult",
    "WebRuntime",
    "mount_computer_tools",
    "render_linux_desktop_dockerfile",
]
