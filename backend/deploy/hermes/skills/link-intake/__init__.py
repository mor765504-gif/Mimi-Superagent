"""Hermes link-intake Skill wrapper package."""
from .intake import (
    PLATFORM_PROVIDERS,
    SKILL_META,
    SUPPORTED_PLATFORMS,
    guard_external_action,
    intake_via_mcp,
    intake_via_service,
    main,
    run_link_intake,
)

__all__ = [
    'PLATFORM_PROVIDERS',
    'SKILL_META',
    'SUPPORTED_PLATFORMS',
    'guard_external_action',
    'intake_via_mcp',
    'intake_via_service',
    'main',
    'run_link_intake',
]
