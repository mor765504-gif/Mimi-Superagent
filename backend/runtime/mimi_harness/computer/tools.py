"""Mount P1-B Computer Use & Web Runtime tools onto UnifiedAgentLoop ToolRegistry."""
from __future__ import annotations

from typing import Any, Optional

from ..contracts import AuthorityContext, EffectLevel, EgressScope, ToolDescriptor
from ..effects import ToolRegistry
from .cua_desktop import CuaDesktopAdapter
from .web_runtime import WebRuntime


def mount_computer_tools(
    registry: ToolRegistry,
    *,
    web_runtime: Optional[WebRuntime] = None,
    desktop: Optional[CuaDesktopAdapter] = None,
) -> None:
    if web_runtime is not None:
        registry.mount(
            ToolDescriptor(
                name="web_browse",
                summary="Browse URL using 3-tier Web Runtime (HTTP/Scrapy -> optional Lightpanda -> lazy Chromium)",
                schema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "requires_login": {"type": "boolean"},
                        "require_interactive": {"type": "boolean"},
                    },
                    "required": ["url"],
                },
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.EXTERNAL_NETWORK,
                group="computer",
                handler=lambda args, auth: web_runtime.browse(
                    str(args["url"]),
                    requires_login=bool(args.get("requires_login", False)),
                    require_interactive=bool(args.get("require_interactive", False)),
                ).__dict__,
            )
        )

    if desktop is not None:
        registry.mount(
            ToolDescriptor(
                name="desktop_screenshot",
                summary="Capture screenshot from Linux/macOS Cua Driver desktop",
                schema={"type": "object", "properties": {}},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.LOCAL_ONLY,
                group="computer",
                handler=lambda args, auth: desktop.screenshot().__dict__,
            )
        )
        registry.mount(
            ToolDescriptor(
                name="desktop_a11y_tree",
                summary="Read AT-SPI 2 accessibility tree from desktop",
                schema={"type": "object", "properties": {"max_depth": {"type": "integer"}}},
                effect_level=EffectLevel.E0_READ_ONLY,
                egress_scope=EgressScope.LOCAL_ONLY,
                group="computer",
                handler=lambda args, auth: desktop.accessibility_tree(max_depth=int(args.get("max_depth", 5))).__dict__,
            )
        )
        registry.mount(
            ToolDescriptor(
                name="desktop_click",
                summary="Click coordinates inside VM desktop (blocked during human noVNC takeover)",
                schema={
                    "type": "object",
                    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "button": {"type": "string"}},
                    "required": ["x", "y"],
                },
                effect_level=EffectLevel.E1_BOUNDED_REVERSIBLE,
                egress_scope=EgressScope.LOCAL_ONLY,
                required_grants=frozenset({"computer_input"}),
                group="computer",
                handler=lambda args, auth: desktop.click(int(args["x"]), int(args["y"]), button=str(args.get("button", "left"))).__dict__,
            )
        )
        registry.mount(
            ToolDescriptor(
                name="desktop_type",
                summary="Type text inside VM desktop (blocked during human noVNC takeover)",
                schema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                effect_level=EffectLevel.E1_BOUNDED_REVERSIBLE,
                egress_scope=EgressScope.LOCAL_ONLY,
                required_grants=frozenset({"computer_input"}),
                group="computer",
                handler=lambda args, auth: desktop.type_text(str(args["text"])).__dict__,
            )
        )
