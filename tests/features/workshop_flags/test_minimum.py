import importlib.util
import unittest
from pathlib import Path

class MinimumBehavior(unittest.TestCase):
    def test_feature_and_authoritative_writer_exist(self):
        root = Path(__file__).resolve().parents[3]
        for path in ('web/features/workshop_flags/feature.js',
                     'server/features/workshop_flags/feature.py',
                     '.local/backend/engineering/parallel_control/ui26_workshop_flags.py'):
            self.assertTrue((root / path).is_file(), path)
