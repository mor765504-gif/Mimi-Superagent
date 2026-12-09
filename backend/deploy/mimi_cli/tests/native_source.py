"""Explicit optional source dependency; bad explicit paths are failures."""
import os
from pathlib import Path
import unittest
from deploy.mimi_cli.native_prepare import source_root

def required_source():
    path=os.environ.get('HERMES_SOURCE_ROOT')
    if path is None:raise unittest.SkipTest('HERMES_SOURCE_ROOT not provided')
    return source_root(path)
