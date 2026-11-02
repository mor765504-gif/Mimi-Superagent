"""Core-owned ebook state; pending migration is intentionally not auto-registered."""
from .service import ResourceService, ResourceError

__all__ = ['ResourceService', 'ResourceError']
