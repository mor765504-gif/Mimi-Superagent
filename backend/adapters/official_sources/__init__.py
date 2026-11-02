"""Declarative official-source catalog and injected offline change detector."""
from .catalog import Catalog, load_catalog
from .changes import FetchError, check_updates

__all__ = ['Catalog', 'load_catalog', 'FetchError', 'check_updates']
