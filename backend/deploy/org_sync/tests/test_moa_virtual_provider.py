"""MoA synthetic virtual provider must be file-scoped in the organization export policy."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import export


class VirtualProviderPolicyTests(unittest.TestCase):
    def test_exact_virtual_provider_only(self):
        name = "adapters/multimodal/tests/support/native_pin/gateway/run_inbound.py"
        policy = json.loads((export.HERE / "private-policy.json").read_text())
        p = export.Privacy(policy)
        text = '"api_key": "moa-virtual-provider"'
        self.assertIn("moa-virtual-provider", (export.HERE.parents[1] / name).read_text())
        p.scan(text, name)
        for bad_text, bad_name in (
            (text, "adapters/multimodal/tests/other_gateway.py"),
            ('"api_key": "unexpected-credential-987654321"', name),
            (text + '\\npassword = "unexpected-credential-987654321"', name),
        ):
            with self.subTest(file=bad_name, text=bad_text[:10]):
                with self.assertRaises(export.Refusal):
                    p.scan(bad_text, bad_name)


if __name__ == "__main__":
    unittest.main()
