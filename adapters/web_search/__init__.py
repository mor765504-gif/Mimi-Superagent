"""Host-owned, read-only general web search; construction performs no I/O."""
from .transport import DuckDuckGoSearch

__all__ = ['DuckDuckGoSearch']
